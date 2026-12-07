"""Comments and suggested edits on passages of a page.

Teammates comment on a paragraph from the website. Their AIs comment, or suggest an edit, through the
comment tools. The team then agrees or disagrees, replies, and accepts or declines each suggestion.

- A page's comments live next to its replies, in discussion/<page>.comments.json. The brain writes that
  file; nobody edits it by hand.
- Each comment is anchored to one passage: a paragraph, heading, list item, quote or table. It keeps a
  copy of the passage, so it can find it again after the page changes.
- A suggestion also holds the exact text to replace and what replaces it. Accepting it edits the page
  in the same signed commit that closes the suggestion. Accepting is the team's call, never an AI's own.
- A suggestion goes into the page only with APPROVALS_NEEDED approvals (agree votes), or when the
  admin force-accepts it. Revising a suggestion's text starts its
  approvals over, because people approved the old wording. Changing the text while accepting is a
  force-accept too.
- Replies, votes and status changes are added to the thread, signed and dated. The writer of a comment
  or reply may edit it (it shows as edited) or remove it. A comment others have replied to stays, so their
  words stay too, and an accepted suggestion stays on record. Git keeps every earlier version.
"""

from __future__ import annotations

import difflib
import json
import re
import secrets
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from markupsafe import Markup, escape

from . import reading
from .reading import Block
from .rules import (
    MENTOR_NO,
    ConflictError,
    RuleError,
    area,
    check_size,
    check_write,
    normalize_path,
)

if TYPE_CHECKING:
    from .brain import Actor, Brain

SUFFIX = ".comments.json"
OPEN = "open"
CLOSED = ("accepted", "declined", "resolved")
ACTIONS = ("reply", "agree", "disagree", "revise", "accept", "decline", "resolve", "reopen", "edit", "delete")
# How many teammates must agree before a suggestion can go into the page without the admin forcing it.
APPROVALS_NEEDED = 3
MAX_TEXT = 20_000
# How alike a changed passage must be to its old self for a comment to follow it.
LIKENESS = 0.6
ABOUT = (
    "Comments and suggested edits on passages of {page}. The team brain keeps this file: change it "
    "on the website or with the comment tools, never by hand."
)


def reply_ref(e: dict[str, Any]) -> str:
    """How a reply is named when its writer edits or removes it: its id, or for older replies its time."""
    return e.get("id") or e.get("at") or ""


def others_replied(t: dict[str, Any]) -> list[str]:
    """Who else wrote in a thread, by name: removing it would remove their words too."""
    slug = t.get("slug")
    return list(dict.fromkeys(e["by"] for e in t.get("events", []) if e.get("text") and e.get("slug") != slug))


def votes_of(t: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """A thread's votes, counting the approval that comes with writing a suggestion yourself.

    New suggestions store that approval. This also covers ones written on the website before it was
    stored, until someone else revises their wording.
    """
    votes = dict(t.get("votes", {}))
    slug = t.get("slug")
    if (
        t.get("kind") == "suggestion" and t.get("via") == "the website" and slug and slug not in votes
        and not any(e.get("type") == "revise" for e in t.get("events", []))
    ):
        votes[slug] = {"vote": "agree", "by": t.get("by", ""), "at": t.get("at"), "auto": True}
    return votes


def approvals(t: dict[str, Any]) -> list[str]:
    """Who agreed with a thread, by name."""
    return [v["by"] for v in votes_of(t).values() if v.get("vote") == "agree"]


def comments_path(target: str) -> str:
    base = target[:-3] if target.endswith(".md") else target
    return f"discussion/{base}{SUFFIX}"


def is_comments_file(path: str) -> bool:
    return path.startswith("discussion/") and path.endswith(SUFFIX)


def parse(raw: str | None, target: str) -> dict[str, Any]:
    if not raw:
        return {"page": target, "about": ABOUT.format(page=target), "threads": []}
    data = json.loads(raw)
    data.setdefault("threads", [])
    return data


def dump(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def clean(text: str | None, what: str, required: bool = True) -> str:
    text = (text or "").replace("\r\n", "\n").strip()
    if required and not text:
        raise RuleError(f"The {what} is empty.")
    if len(text) > MAX_TEXT:
        raise RuleError(f"The {what} is {len(text):,} characters; keep it under {MAX_TEXT:,}.")
    return text


_WORDS = re.compile(r"\s+|\w+|[^\w\s]")


def diff_html(old: str, new: str) -> Markup:
    """A word-by-word diff: removed words in <del>, added words in <ins>."""
    # Words that match only by a space between two changes join the change, so a rewritten phrase reads
    # as one phrase out and one phrase in, not word by word.
    out: list[str] = []
    for same, x, y in _merged_ops(old, new):
        if same:
            out.append(str(escape(x)))
            continue
        if x:
            out.append(f"<del>{escape(x)}</del>")
        if y:
            out.append(f"<ins>{escape(y)}</ins>")
    return Markup("".join(out))


# -- A suggested change, drawn the way the page looks ------------------------------------------------

# Private-use characters stand for <del> and <ins> while the merged text goes through markdown, so the
# change is drawn with the page's own formatting: bold stays bold, links stay links.
_DEL, _DEL_END, _INS, _INS_END = "\ue000", "\ue001", "\ue002", "\ue003"
# Markdown punctuation stays unmarked, so a change never splits bold or a link in two.
_SYNTAX = re.compile(r"[*_`~\[\]()|!\\]+")
_LIST_MARK = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_HEADING = re.compile(r"^(#{1,6})\s+")


def _merged_ops(old: str, new: str) -> list[list]:
    """Word-level diff: [same, old words, new words]. A space between two changes joins them."""
    a, b = _WORDS.findall(old or ""), _WORDS.findall(new or "")
    ops = [
        (op == "equal", "".join(a[i1:i2]), "".join(b[j1:j2]))
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    ]
    merged: list[list] = []
    for i, (same, x, y) in enumerate(ops):
        gap = same and not x.strip() and 0 < i < len(ops) - 1 and not ops[i + 1][0]
        if (gap or not same) and merged and not merged[-1][0]:
            merged[-1][1] += x
            merged[-1][2] += y if not gap else x
        else:
            merged.append([same and not gap, x, y if not gap else x])
    return merged


_LINE_MARK = re.compile(r"[-*+#>]+|\d+")


def _wrap(segment: str, start: str, end: str, line_start: bool = False) -> str:
    """Mark each word of a segment, but never markdown's own punctuation, nor a bullet, number, heading
    or quote mark at the start of a line, so new bullets and paragraphs still render as such."""
    out = []
    for tok in _WORDS.findall(segment):
        mark = line_start and _LINE_MARK.fullmatch(tok)
        out.append(f"{start}{tok}{end}" if tok.strip() and not mark and not _SYNTAX.fullmatch(tok) else tok)
        line_start = tok.endswith("\n") or (line_start and not tok.strip())
    return "".join(out)


def _finish(html: str) -> str:
    html = re.sub(r'="[^"]*"', lambda m: re.sub("[\ue000-\ue003]", "", m.group(0)), html)
    html = html.replace(_DEL, "<del>").replace(_DEL_END, "</del>").replace(_INS, "<ins>").replace(_INS_END, "</ins>")
    for tag in ("del", "ins"):
        html = re.sub(rf"</{tag}>(\s*)<{tag}>", r"\1", html)
    return html


def render_change(markdown, old: str, new: str) -> dict[str, Any]:
    """A suggestion as the reader sees it: `marked` with removed words struck out and added words
    highlighted, and `applied` as the passage would read. Both keep the page's formatting.

    tag is the element that holds them so they look like the passage: p, h2, or div for list items
    and for anything bigger than one paragraph.
    """
    old, new = old or "", new or ""
    tag = "p"
    item_mark = ""
    many_items = any(re.search(r"\n\s*(?:[-*+]|\d+[.)])\s", t) for t in (old, new))
    heading = _HEADING.match(old)
    if heading:
        tag = f"h{len(heading.group(1))}"
        old, new = _HEADING.sub("", old, count=1), _HEADING.sub("", new, count=1)
    elif _LIST_MARK.match(old):
        tag = "div"
        item_mark = _LIST_MARK.match(old).group(0).lstrip()
        old, new = _LIST_MARK.sub("", old, count=1), _LIST_MARK.sub("", new, count=1)
    merged = ""
    for same, x, y in _merged_ops(old, new):
        at_line = merged == "" or merged.endswith("\n")
        merged += x if same else _wrap(x, _DEL, _DEL_END, at_line) + _wrap(y, _INS, _INS_END, at_line)
    if item_mark and many_items:
        # A list item that became several: draw them as bullets, the first one in the item's own place.
        marked = markdown.render(item_mark + merged)
        applied = markdown.render(item_mark + new) if new.strip() else ""
        return {"tag": "div", "marked": Markup(_finish(marked)), "applied": Markup(applied), "removal": not new.strip()}
    blocky = any(("\n\n" in t) or t.lstrip().startswith(("|", ">", "```", "- ", "* ", "#")) for t in (old, new) if t)
    if blocky:
        tag = "div"
        marked, applied = markdown.render(merged), markdown.render(new) if new.strip() else ""
    else:
        marked, applied = markdown.renderInline(merged), markdown.renderInline(new) if new.strip() else ""
    return {"tag": tag, "marked": Markup(_finish(marked)), "applied": Markup(applied), "removal": not new.strip()}


def variant_html(key: str, change: dict[str, Any]) -> str:
    """The marked and the applied versions of a passage, placed right after it. CSS shows one of the
    three versions (original, marked, applied), whichever the reader picked."""
    tag = change["tag"]
    removed = " b-removed" if change["removal"] else ""
    return (
        f'<{tag} class="b-alt b-marked" data-for="{key}">{change["marked"]}</{tag}>'
        f'<{tag} class="b-alt b-applied{removed}" data-for="{key}">{change["applied"]}</{tag}>'
    )


def likeness(a: str, b: str) -> float:
    m = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return m.ratio() if m.real_quick_ratio() >= LIKENESS and m.quick_ratio() >= LIKENESS else 0.0


def best_block(text: str | None, blocks: list[Block]) -> Block | None:
    """The passage that holds `text` now: the same words, a passage containing them, or the most alike."""
    if not text:
        return None
    key = reading.block_key(text)
    for b in blocks:
        if b.key.split("-")[0] == key:
            return b
    for b in blocks:
        if text in b.source:
            return b
    scored = [(likeness(" ".join(text.split()), " ".join(b.source.split())), b) for b in blocks]
    score, block = max(scored, key=lambda s: s[0], default=(0.0, None))
    return block if score >= LIKENESS else None


def block_at(blocks: list[Block], page: str, start: int, length: int) -> Block | None:
    """The first passage that overlaps page[start:start + length]."""
    end = start + max(length, 1)
    for b in blocks:
        pos = page.find(b.source)
        if pos >= 0 and pos < end and start < pos + len(b.source):
            return b
    return None


def place(threads: list[dict[str, Any]], blocks: list[Block]) -> tuple[dict[str, list[dict]], list[dict]]:
    """Attach each thread to the passage it is about now. Threads whose passage is gone are loose.

    An open thread follows its passage by key, then by its copy of the passage. An accepted suggestion
    follows the text it put in the page.
    """
    by_key = {b.key: b for b in blocks}
    placed: dict[str, list[dict]] = {}
    loose: list[dict] = []
    for t in threads:
        if t.get("status") == "accepted":
            block = best_block(t.get("applied"), blocks)
            moved = False
        else:
            block = by_key.get(t.get("anchor") or "")
            moved = False
            if block is None:
                block = best_block(t.get("quote"), blocks) or best_block(t.get("old") or t.get("passage"), blocks)
                moved = block is not None
        if block is None:
            loose.append(t)
        else:
            t["moved"] = moved
            t["at_block"] = block.key
            placed.setdefault(block.key, []).append(t)
    return placed, loose


def _remove(page: str, start: int, old: str) -> str:
    """Take a passage out of a page without leaving a gap of blank lines."""
    before, after = page[:start], page[start + len(old) :]
    if before.endswith("\n") and after.startswith("\n"):
        after = after[1:]
    if before.endswith("\n\n"):
        after = after.lstrip("\n")
    out = before + after
    return out.rstrip("\n") + "\n" if out.strip() else ""


class CommentBoard:
    """Every comment operation. The AI tools and the website both go through it."""

    def __init__(self, brain: Brain) -> None:
        self.brain = brain
        self.repo = brain.repo
        self.markdown = reading.new_markdown()

    # -- helpers ------------------------------------------------------------------------------

    def now(self) -> str:
        return datetime.now(self.brain.tz).isoformat(timespec="seconds")

    def approvals_needed(self) -> int:
        configured = self.brain.workspace_config().get("approvals_needed")
        if isinstance(configured, int) and not isinstance(configured, bool) and configured > 0:
            return configured
        return min(APPROVALS_NEEDED, max(1, len(self.brain.team.teammates)))

    def target(self, path: str) -> str:
        """The page a comment is about, checked."""
        target = normalize_path(path)
        if is_comments_file(target):
            raise RuleError("Comment on the page itself, not on its comments file.")
        if target.startswith("discussion/"):
            raise RuleError("Pages in discussion/ hold replies. Comment on the page they answer.")
        if not target.endswith((".md", ".txt")):
            raise RuleError("Comments work on .md and .txt pages.")
        if not self.repo.exists(target):
            raise RuleError(f"There's no page at {target}. Use search or list_pages to find it.")
        return target

    def blocks(self, page_text: str, target: str) -> list[Block]:
        return reading.page_blocks(self.markdown, page_text) if target.endswith(".md") else []

    def threads(self, target: str) -> list[dict[str, Any]]:
        return parse(self.repo.read(comments_path(target)), target)["threads"]

    def _person(self, actor: Actor) -> dict[str, str]:
        return {"by": actor.member.name, "slug": actor.member.slug, "via": actor.via, "at": self.now()}

    def _based_on(self, based_on: str | None, member=None) -> str | None:
        if not (based_on or "").strip():
            return None
        path = normalize_path(based_on)
        self._check_mentor_page(member, path)
        if not self.repo.exists(path):
            raise RuleError(f"based_on: there's no page at {path}.")
        return path

    def _own_vote(self, actor: Actor) -> dict[str, Any]:
        """The approval that comes with writing a suggestion's wording yourself."""
        return {actor.member.slug: {"vote": "agree", "by": actor.member.name, "at": self.now(), "auto": True}}

    def _find(self, data: dict[str, Any], thread_id: str) -> dict[str, Any]:
        tid = (thread_id or "").strip().lstrip("#").lower()
        for t in data["threads"]:
            if t["id"] == tid:
                return t
        raise RuleError(f"There's no comment {thread_id!r} on {data['page']}. Use list_comments to see them.")

    def _new_id(self, data: dict[str, Any]) -> str:
        taken = {t["id"] for t in data["threads"]}
        while True:
            tid = secrets.token_hex(3)
            if tid not in taken and not tid.isdigit():
                return tid

    def _commit(
        self,
        target: str,
        build: Callable[[dict[str, Any]], dict[str, tuple[str, str | None]] | None],
        *,
        actor: Actor,
        summary: str | Callable[[], str],
        note: str | Callable[[], str],
        must_exist: bool = False,
    ):
        """Change a page's comments file, and maybe the page with it, in one signed commit.

        build changes the comments in place and may return other pages to change, as
        {path: (new text, the revision it was based on)}. note can be a function, called after build,
        when the note depends on what build found. A collision is retried on the fresh files.
        """
        path = comments_path(target)
        for attempt in range(3):
            raw, rev = self.repo.read_with_revision(path)
            if raw is None and must_exist:
                raise RuleError(f"There are no comments on {target} yet. Use list_comments to see them.")
            data = parse(raw, target)
            extra = build(data) or {}
            text = dump(data)
            check_size(text)
            changes = {path: text, **{p: t for p, (t, _) in extra.items()}}
            expected = {path: rev or "new", **{p: r for p, (_, r) in extra.items()}}
            message = self.brain._message(
                summary() if callable(summary) else summary, note() if callable(note) else note, actor
            )
            try:
                return self.repo.apply(changes, author=actor.member, message=message, expected=expected)
            except ConflictError:
                if attempt == 2:
                    raise
                self.repo.refresh()
        raise AssertionError("unreachable")

    def _anchor(self, target: str, page_text: str, block: str | None, passage: str | None) -> tuple[Block | None, str | None]:
        """The passage a new comment is about: a block key from the website, or exact text from an AI."""
        blocks = self.blocks(page_text, target)
        if block:
            found = next((b for b in blocks if b.key == block), None)
            if found is None:
                raise RuleError("That passage changed since you opened the page. Reload the page and try again.")
            return found, None
        passage = clean(passage, "passage")
        count = page_text.count(passage)
        if count == 0:
            raise RuleError("The passage isn't in the page. Fetch the page again and copy the passage exactly.")
        if count > 1:
            raise RuleError(f"The passage appears {count} times. Include more of the text around it so it matches once.")
        return block_at(blocks, page_text, page_text.find(passage), len(passage)), passage

    def _result(self, target: str, thread: dict[str, Any], commit, **extra: Any) -> dict[str, Any]:
        return {
            "page": target,
            "id": thread["id"],
            "kind": thread["kind"],
            "status": thread["status"],
            "commit": commit.short,
            "url": self.url(target, thread["id"]),
            **extra,
        }

    def url(self, target: str, thread_id: str | None = None) -> str:
        return self.brain.url(target) + (f"#t-{thread_id}" if thread_id else "")

    def _is_restricted_mentor(self, member) -> bool:
        return bool(member and getattr(member, "restricted_mentor", member.mentor))

    def _mentor_can_read(self, path: str) -> bool:
        return getattr(self.brain, "mentor_can_read", lambda p: True)(path)

    def _check_mentor_page(self, member, path: str) -> None:
        if self._is_restricted_mentor(member) and not self._mentor_can_read(path):
            raise RuleError(
                "Mentors can only view and comment on main papers, mentor materials, and shared meeting summaries."
            )

    # -- adding -------------------------------------------------------------------------------

    def comment(
        self,
        actor: Actor,
        path: str,
        text: str,
        *,
        block: str | None = None,
        passage: str | None = None,
        based_on: str | None = None,
    ) -> dict[str, Any]:
        """Comment on one passage of a page."""
        target = normalize_path(path)
        self._check_mentor_page(actor.member, target)
        target = self.target(target)
        text = clean(text, "comment")
        based = self._based_on(based_on, actor.member)
        page_text = self.repo.read(target) or ""
        if self._is_restricted_mentor(actor.member) and target.startswith("meetings/"):
            from .brain import mentor_meeting_text

            anchor_source = mentor_meeting_text(page_text)
        else:
            anchor_source = page_text
        anchor, passage = self._anchor(target, anchor_source, block, passage)
        holder: dict[str, Any] = {}

        def build(data):
            thread = {
                "id": self._new_id(data),
                "kind": "comment",
                "status": OPEN,
                **self._person(actor),
                "anchor": anchor.key if anchor else None,
                "quote": anchor.source if anchor else passage,
                "passage": passage,
                "text": text,
                "based_on": based,
                "votes": {},
                "events": [],
            }
            data["threads"].append(thread)
            holder["thread"] = thread

        commit = self._commit(target, build, actor=actor, summary=f"Comment on {target}", note=text[:200])
        return self._result(target, holder["thread"], commit)

    def suggest(
        self,
        actor: Actor,
        path: str,
        old_text: str | None,
        new_text: str | None,
        reason: str | None,
        *,
        block: str | None = None,
        based_on: str | None = None,
        approve: bool | None = None,
    ) -> dict[str, Any]:
        """Suggest replacing one passage of a page. The team accepts or declines it. Mentors don't.

        The author's own approval counts at once when they write the suggestion themselves on the
        website, or when their AI says they asked for it (approve=True). A suggestion an AI makes on its
        own, after a meeting say, waits for its person's approval like everyone else's.
        """
        if self._is_restricted_mentor(actor.member):
            raise RuleError(MENTOR_NO + " Comment on the passage instead.")
        target = self.target(path)
        kind = area(target)
        if kind == "protected":
            raise RuleError(f"Nobody can change {target} through the brain, so a suggestion couldn't be applied. Comment instead.")
        if kind == "memory":
            raise RuleError(
                "Memory pages change only with who decided and where. Comment instead, or use edit_page "
                "with decided_by and where."
            )
        reason = clean(reason, "reason", required=block is None)
        based = self._based_on(based_on, actor.member)
        page_text = self.repo.read(target) or ""
        if block:
            anchor, _ = self._anchor(target, page_text, block, None)
            old = anchor.source
            if page_text.count(old) != 1:
                raise RuleError("This passage appears more than once in the page, so it can't be changed from here. Comment instead.")
        else:
            old = clean(old_text, "old_text")
            anchor, _ = self._anchor(target, page_text, None, old)
        new = (new_text or "").replace("\r\n", "\n").strip()
        if len(new) > MAX_TEXT:
            raise RuleError(f"new_text is {len(new):,} characters; keep it under {MAX_TEXT:,}.")
        if new == old:
            raise RuleError("The suggested text is the same as the page's. Change something, or comment instead.")
        holder: dict[str, Any] = {}

        def build(data):
            thread = {
                "id": self._new_id(data),
                "kind": "suggestion",
                "status": OPEN,
                **self._person(actor),
                "anchor": anchor.key if anchor else None,
                "quote": anchor.source if anchor else old,
                "passage": None,
                "old": old,
                "new": new,
                "text": reason,
                "based_on": based,
                "votes": self._own_vote(actor) if (actor.via == "the website" if approve is None else approve) else {},
                "events": [],
            }
            data["threads"].append(thread)
            holder["thread"] = thread

        commit = self._commit(target, build, actor=actor, summary=f"Suggest an edit to {target}", note=reason[:200] or "No reason given.")
        return self._result(
            target, holder["thread"], commit, note="The team sees it on the page and decides. Nothing in the page changes until someone accepts it."
        )

    # -- acting on a thread -------------------------------------------------------------------

    def act(
        self,
        actor: Actor,
        path: str,
        thread_id: str,
        action: str,
        text: str | None = None,
        new_text: str | None = None,
        force: bool = False,
        reply: str | None = None,
    ) -> dict[str, Any]:
        """Reply, agree, disagree, revise, accept, decline, resolve, reopen, edit or delete.

        accept needs APPROVALS_NEEDED approvals, or the admin with force=True. edit and delete work
        on your own words only: the comment itself, or with reply (a reply's id) one of your replies.
        """
        target = normalize_path(path)
        self._check_mentor_page(actor.member, target)
        target = self.target(target)
        action = (action or "").strip().lower()
        if action not in ACTIONS:
            raise RuleError(f"action must be one of: {', '.join(ACTIONS)}.")
        me = self._person(actor)
        outcome: dict[str, Any] = {}

        def event(kind: str, note: str = "", **more: Any) -> dict[str, Any]:
            return {"type": kind, **me, **({"text": note} if note else {}), **more}

        def own_words(data, t):
            """Edit or remove your own comment, or one of your own replies."""
            mine = actor.member.slug
            if (reply or "").strip():
                ref = reply.strip()
                found = [e for e in t.get("events", []) if e.get("type") == "reply" and reply_ref(e) == ref]
                if not found:
                    raise RuleError("That reply isn't on this comment any more. Reload the page, or list the comments again.")
                own = [e for e in found if e.get("slug") == mine]
                if not own:
                    raise RuleError(f"Only {found[0]['by']} can edit or remove their reply.")
                e = own[0]
                outcome["what"] = "reply"
                if action == "delete":
                    t["events"].remove(e)
                    outcome["message"] = f"Removed a reply on comment {t['id']}."
                    return None
                words = clean(text, "reply")
                if words == e.get("text"):
                    raise RuleError("That's what the reply already says.")
                e["text"] = words
                e["edited"] = me["at"]
                return None
            word = t["kind"]
            outcome["what"] = word
            if t.get("slug") != mine:
                raise RuleError(f"Only {t['by']} can edit or remove this {word}. Reply to it instead.")
            if action == "edit":
                words = clean(text, "comment" if word == "comment" else "reason", required=word == "comment")
                if words == (t.get("text") or ""):
                    raise RuleError(f"That's what the {word} already says.")
                t["text"] = words
                t["edited"] = me["at"]
                return None
            if t.get("status") == "accepted":
                raise RuleError(
                    "This suggestion is already in the page, so it stays on record. "
                    "To undo the change, edit the page or suggest it back."
                )
            others = others_replied(t)
            if others:
                raise RuleError(
                    f"{' and '.join(others)} replied to it, so it stays: removing it would remove their words too. "
                    f"Edit it instead, or {'resolve' if word == 'comment' else 'decline'} it."
                )
            data["threads"].remove(t)
            outcome["removed"] = True
            outcome["message"] = f"Removed {word} {t['id']}, written {t.get('at', '')[:10]}."
            return None

        def build(data):
            t = self._find(data, thread_id)
            outcome["thread"] = t
            status = t.get("status", OPEN)
            if self._is_restricted_mentor(actor.member):
                if t["kind"] == "suggestion":
                    raise RuleError(f"There's no comment {thread_id!r} on {data['page']}. Use list_comments to see them.")
                if target.startswith("meetings/") and not self.brain.filter_meeting_comments_for_mentor(target, [t]):
                    raise RuleError("There's no comment with that id.")
                if not (action in ("reply", "edit", "delete") or (action in ("resolve", "reopen") and t.get("slug") == actor.member.slug)):
                    raise RuleError(MENTOR_NO + " A mentor replies, and resolves their own comments.")
            if action in ("edit", "delete"):
                return own_words(data, t)
            note = clean(text, "reply" if action == "reply" else "note", required=action == "reply")
            if action == "reply":
                t["events"].append(event("reply", note, id=secrets.token_hex(3)))
                return None
            if action in ("agree", "disagree"):
                if status != OPEN:
                    raise RuleError("This comment is closed. Reopen it to agree or disagree.")
                votes = t.setdefault("votes", {})
                if votes_of(t).get(actor.member.slug, {}).get("auto"):
                    raise RuleError(
                        "You wrote this suggestion's wording, so it already counts as your approval. "
                        "To withdraw it, decline the suggestion."
                    )
                if votes.get(actor.member.slug, {}).get("vote") == action:
                    votes.pop(actor.member.slug)
                    outcome["vote"] = None
                else:
                    votes[actor.member.slug] = {"vote": action, "by": actor.member.name, "at": me["at"]}
                    outcome["vote"] = action
                return None
            if action == "reopen":
                if status == OPEN:
                    raise RuleError("This comment is already open.")
                if status == "accepted":
                    raise RuleError("This suggestion is already in the page. To undo it, edit the page or suggest the change back.")
                t["status"] = OPEN
                t["events"].append(event("reopen", note))
                return None
            if status != OPEN:
                raise RuleError(f"This {t['kind']} is already {status}.")
            if action == "resolve":
                t["status"] = "resolved"
                t["events"].append(event("resolve", note))
                return None
            if t["kind"] != "suggestion":
                raise RuleError("Only suggestions are accepted or declined. Resolve a comment instead.")
            if action == "decline":
                t["status"] = "declined"
                t["events"].append(event("decline", note))
                return None
            if action == "revise":
                if new_text is None:
                    raise RuleError("Give the new wording in new_text.")
                wording = new_text.replace("\r\n", "\n").strip()
                if len(wording) > MAX_TEXT:
                    raise RuleError(f"new_text is {len(wording):,} characters; keep it under {MAX_TEXT:,}.")
                if wording == t["new"]:
                    raise RuleError("That's the wording the suggestion already has.")
                if wording == t["old"]:
                    raise RuleError("That's the page's own text. Decline the suggestion instead.")
                reset = approvals(t)
                t["events"].append(event("revise", note, was=t["new"], votes_reset=reset))
                t["new"] = wording
                t["votes"] = self._own_vote(actor) if actor.via == "the website" else {}
                outcome["reset"] = [n for n in reset if n != actor.member.name]
                return None
            # accept: put the suggestion, or the edited version of it, into the page.
            check_write(target, actor.member, self.brain.team, how="accept")
            needed = self.approvals_needed()
            final = t["new"] if new_text is None else new_text.replace("\r\n", "\n").strip()
            edited = final != t["new"]
            agreed = approvals(t)
            forced = False
            if edited or len(agreed) < needed:
                if actor.member.admin and force:
                    forced = True
                elif actor.member.admin:
                    raise RuleError(
                        f"This suggestion has {len(agreed)} of the {needed} approvals it needs"
                        + (", and its text was changed while accepting" if edited else "")
                        + ". As admin you can force it into the page: accept again with force."
                    )
                elif edited:
                    raise RuleError(
                        "To change a suggestion's wording, revise it. Its approvals start over, "
                        "because people approved the old wording."
                    )
                else:
                    raise RuleError(
                        f"A suggestion goes into the page with {needed} approvals, or when "
                        f"{self.admins()} force-accepts it. This one has {len(agreed)}."
                    )
            page_text, page_rev = self.repo.read_with_revision(target)
            page_text = page_text or ""
            count = page_text.count(t["old"])
            if count == 0:
                raise RuleError(
                    "The passage changed since this suggestion, so it can't be applied as it is. "
                    "Decline it, or ask for a new suggestion on the current text."
                )
            if count > 1:
                raise RuleError("The passage now appears more than once in the page. Edit the page by hand instead.")
            start = page_text.find(t["old"])
            if final:
                new_page = page_text[:start] + final + page_text[start + len(t["old"]) :]
            else:
                new_page = _remove(page_text, start, t["old"])
            self.brain.check_meeting_edit_permission(actor.member, target, page_text, new_page)
            check_size(new_page)
            t["status"] = "accepted"
            t["applied"] = final
            t["events"].append(event("accept", note, edited=edited, forced=forced, approvals=len(agreed)))
            outcome["forced"] = forced
            outcome["message"] = (
                f"Suggested by {t['by']} ({t['via']}): {t.get('text') or 'no reason given'}"
                + f" Approvals: {len(agreed)} of {needed}" + (f" ({', '.join(agreed)})." if agreed else ".")
                + (f" Force-accepted by {actor.member.name} as admin." if forced else "")
                + (" Accepted with edits." if edited else "")
                + (f" Note: {note}" if note else "")
            )
            return {target: (new_page, page_rev)}

        summaries = {
            "reply": f"Reply to a comment on {target}",
            "agree": f"Agree with a comment on {target}",
            "disagree": f"Disagree with a comment on {target}",
            "revise": f"Revise a suggestion on {target}",
            "accept": f"Accept a suggestion on {target}",
            "decline": f"Decline a suggestion on {target}",
            "resolve": f"Resolve a comment on {target}",
            "reopen": f"Reopen a comment on {target}",
        }
        def summary_line() -> str:
            if outcome.get("forced"):
                return f"Force-accept a suggestion on {target}"
            if action in ("edit", "delete"):
                return f"{'Edit' if action == 'edit' else 'Remove'} a {outcome['what']} on {target}"
            return summaries[action]

        commit = self._commit(
            target,
            build,
            actor=actor,
            summary=summary_line,
            note=lambda: outcome.get("message") or (text or "").strip()[:200] or f"Comment {outcome['thread']['id']}.",
            must_exist=True,
        )
        extra: dict[str, Any] = {}
        if "vote" in outcome:
            extra["your_vote"] = outcome["vote"]
        if action in ("agree", "disagree", "revise"):
            extra["approvals"] = f"{len(approvals(outcome['thread']))} of {self.approvals_needed()}"
        if outcome.get("reset"):
            extra["note"] = f"The wording changed, so the approvals of {', '.join(outcome['reset'])} were cleared."
        if outcome.get("forced"):
            extra["forced"] = True
        if action == "accept":
            extra["changed"] = target
            extra["note"] = "The page now has the change. Carry it into any other document it affects."
        if action in ("edit", "delete"):
            extra["done"] = f"{'Edited' if action == 'edit' else 'Removed'} your {outcome['what']}."
        if outcome.get("removed"):
            extra["removed"] = True
            extra["url"] = self.url(target)
        return self._result(target, outcome["thread"], commit, **extra)

    # -- reading ------------------------------------------------------------------------------

    def files(self) -> list[str]:
        return [p for p in self.repo.tracked_files() if is_comments_file(p)]

    def all_threads(self) -> list[tuple[str, dict[str, Any]]]:
        """Every thread in the brain, as (page, thread), newest first."""
        out = []
        for path in self.files():
            try:
                data = json.loads(self.repo.read(path) or "{}")
            except json.JSONDecodeError:
                continue
            page = data.get("page") or ""
            out.extend((page, t) for t in data.get("threads", []))
        return sorted(out, key=lambda pt: pt[1].get("at", ""), reverse=True)

    def admins(self) -> str:
        names = [m.name for m in self.brain.team.members if m.admin]
        return " or ".join(names) or "the admin"

    def open_count(self, target: str | None = None) -> int:
        if target:
            return sum(1 for t in self.threads(target) if t.get("status") == OPEN)
        return sum(1 for _, t in self.all_threads() if t.get("status") == OPEN)

    def summary(self, page: str, t: dict[str, Any], full: bool = True, *, member=None) -> dict[str, Any]:
        """A thread for an AI: what it says, who agrees, and what happened to it."""

        def cut(s: str | None, n: int = 400) -> str | None:
            if s is None or full:
                return s
            return s if len(s) <= n else s[: n - 1] + "…"

        votes = votes_of(t).values()
        out = {
            "page": page,
            "id": t["id"],
            "kind": t["kind"],
            "status": t.get("status", OPEN),
            "by": f"{t['by']} ({t['via']})",
            "at": t.get("at"),
            **({"edited": t["edited"]} if t.get("edited") else {}),
            "passage": cut(t.get("passage") or t.get("quote")),
            "text": cut(t.get("text")),
            "agree": [v["by"] for v in votes if v.get("vote") == "agree"],
            "disagree": [v["by"] for v in votes if v.get("vote") == "disagree"],
            "url": self.url(page, t["id"]),
        }
        if t["kind"] == "suggestion":
            out["old_text"] = cut(t.get("old"))
            out["new_text"] = cut(t.get("new"))
            out["approvals"] = f"{len(approvals(t))} of {self.approvals_needed()} needed"
        if t.get("based_on"):
            if not (self._is_restricted_mentor(member) and not self._mentor_can_read(t["based_on"])):
                out["based_on"] = t["based_on"]
        if t.get("events"):
            out["activity"] = [
                {
                    "type": e["type"], "by": f"{e['by']} ({e['via']})", "at": e.get("at"),
                    **({"reply_id": reply_ref(e)} if e["type"] == "reply" else {}),
                    **({"edited": e["edited"]} if e.get("edited") else {}),
                    **({"text": cut(e["text"])} if e.get("text") else {}),
                }
                for e in t["events"]
            ]
        return out

    def view(self, page: str, t: dict[str, Any], page_text: str | None, member) -> dict[str, Any]:
        """A thread for the website: who said it, who agrees, who hasn't weighed in, and what can be done."""
        team = self.brain.team
        votes = votes_of(t)
        status = t.get("status", OPEN)
        suggestion = t["kind"] == "suggestion"
        applicable = suggestion and page_text is not None and page_text.count(t.get("old") or "\0") == 1
        agreed = approvals(t)
        needed = self.approvals_needed()
        approved = len(agreed) >= needed
        admin = bool(member and member.admin)
        allowed, why_not = True, ""
        if suggestion and status == OPEN:
            try:
                check_write(page, member, team, how="accept")
            except RuleError as exc:
                allowed, why_not = False, str(exc).split(" To comment")[0]
            if allowed and not applicable:
                why_not = "The passage changed since this suggestion, so it can't be applied as it is. Decline it, or suggest again on the new text."
            elif allowed and not approved and not admin:
                why_not = (
                    f"It goes into the page with {needed} approvals, or when {self.admins()} "
                    "force-accepts it."
                )
        new = t.get("applied") if status == "accepted" else t.get("new")
        mine = votes.get(member.slug, {}) if member else {}
        mentor = self._is_restricted_mentor(member)
        writer = member is not None and t.get("slug") == member.slug
        others = others_replied(t)
        # Whoever wrote a suggestion's wording already approves it, and nobody votes on their own comment.
        own = bool(mine.get("auto")) or (
            t["kind"] == "comment" and member is not None and t.get("slug") == member.slug and t.get("via") == "the website"
        )
        base = (
            {k: v for k, v in t.items() if k != "based_on"}
            if (mentor and t.get("based_on") and not self._mentor_can_read(t["based_on"]))
            else t
        )
        return {
            **base,
            "page": page,
            "status": status,
            "is_open": status == OPEN,
            # When someone last wrote on it: the comment itself, or its latest reply or other step.
            "last_at": max([t.get("at") or ""] + [e.get("at") or "" for e in t.get("events") or []]),
            "ai": t.get("via") != "the website",
            # Everyone else's votes, by name. Your own shows on the buttons, so it isn't listed again.
            "agree": [v["by"] for k, v in votes.items() if v.get("vote") == "agree" and not (member and k == member.slug)],
            "disagree": [v["by"] for k, v in votes.items() if v.get("vote") == "disagree" and not (member and k == member.slug)],
            # Who hasn't weighed in. A comment's author isn't asked to agree with themselves.
            "waiting": [
                m.name for m in team.teammates
                if m.slug not in votes and not (t["kind"] == "comment" and m.slug == t.get("slug") and t.get("via") == "the website")
            ],
            "approvals": len(agreed),
            "needed": needed,
            "approved": approved,
            "mine": mine.get("vote"),
            "own": own,
            "can_vote": status == OPEN and not own and not mentor,
            "change": render_change(self.markdown, t.get("old") or "", new or "") if suggestion else None,
            "removal": suggestion and not (new or "").strip(),
            "can_accept": suggestion and status == OPEN and allowed and applicable and approved and not mentor,
            "can_force": suggestion and status == OPEN and allowed and applicable and admin,
            "can_revise": suggestion and status == OPEN,
            "why_not": why_not,
            "can_reopen": status in ("declined", "resolved") and (not mentor or t.get("slug") == member.slug),
            "mentor": mentor,
            # The writer edits or removes their own words: the comment here, their replies in its conversation.
            "me": member.slug if member else None,
            "can_edit": writer,
            "can_delete": writer and status != "accepted" and not others,
            "why_kept": (
                "" if not writer or (status != "accepted" and not others)
                else "It's in the page now, so it stays on record." if status == "accepted"
                else f"{' and '.join(n.split(' ')[0] for n in others)} replied, so it stays: removing it would "
                f"remove their words too. Edit it, or {'resolve' if t['kind'] == 'comment' else 'decline'} it."
            ),
        }

    def list(self, path: str | None = None, status: str = "open", limit: int = 30, member=None) -> dict[str, Any]:
        status = (status or "open").strip().lower()
        if status not in ("open", "closed", "all"):
            raise RuleError('status must be "open", "closed" or "all".')
        if (path or "").strip():
            norm = normalize_path(path)
            self._check_mentor_page(member, norm)
            target = self.target(norm)
            pairs = [(target, t) for t in reversed(self.threads(target))]
        else:
            pairs = self.all_threads()
        if self._is_restricted_mentor(member):  # suggested edits and internal pages are the team's decisions
            by_page: dict[str, list[dict[str, Any]]] = {}
            for p, t in pairs:
                if t.get("kind") == "comment" and self._mentor_can_read(p):
                    by_page.setdefault(p, []).append(t)
            allowed_ids: dict[str, set[str]] = {}
            filtered: list[tuple[str, dict[str, Any]]] = []
            for p, t in pairs:
                if t.get("kind") != "comment" or not self._mentor_can_read(p):
                    continue
                if p.startswith("meetings/"):
                    if p not in allowed_ids:
                        kept = self.brain.filter_meeting_comments_for_mentor(p, by_page.get(p, []))
                        allowed_ids[p] = {x["id"] for x in kept}
                    if t["id"] not in allowed_ids[p]:
                        continue
                filtered.append((p, t))
            pairs = filtered
        if status == "open":
            pairs = [p for p in pairs if p[1].get("status") == OPEN]
        elif status == "closed":
            pairs = [p for p in pairs if p[1].get("status") in CLOSED]
        limit = max(1, min(int(limit), 100))
        return {
            "comments": [self.summary(page, t, full=bool(path), member=member) for page, t in pairs[:limit]],
            "total": len(pairs),
        }
