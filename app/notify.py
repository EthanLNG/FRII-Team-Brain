"""The bell: what is about you, not every change in the brain.

Notes, newest first, from things that happened:
- someone @mentions you, or @everyone, in a comment, a reply, a reply to a page or a task
- someone replies in a conversation you started or took part in
- someone comments on a page you started
- someone accepts or declines your suggestion
- someone gives you a task, or comments on a task that's yours or that you added

And what is waiting on you, for as long as it waits:
- a suggestion waiting for your approval
- your suggestion has its 3 approvals and is ready to go into the page
- a task of yours is due within two days, or overdue

Nothing here is stored except when you last looked (in the per-person state); the rest is worked out
from the brain each time, so it never drifts from what the pages say.
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone, tzinfo
from typing import TYPE_CHECKING, Any

from .comments import APPROVALS_NEEDED, approvals, votes_of

if TYPE_CHECKING:
    from .brain import Brain
    from .config import Member

GROUP = {"everyone", "all", "team"}
MENTION = re.compile(r"(?<![\w@])@([A-Za-z֐-׿][\w֐-׿-]*)")


def when(iso: str | None, tz: tzinfo = timezone.utc) -> datetime:
    """An ISO time as an aware datetime. A bare date counts as the start of that day in tz, the brain's
    time zone (for example, UTC+2 begins at 22:00 UTC the evening before)."""
    if not iso:
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def handles(member: Member) -> set[str]:
    """The @names that mean this teammate."""
    first = member.name.split()[0].lower()
    return {first, member.slug.lower(), member.name.lower().replace(" ", "")}


def mentions(text: str | None, member: Member) -> bool:
    """True when the text @mentions this person. @everyone means the team, so not a restricted mentor."""
    names = {m.lower() for m in MENTION.findall(text or "")}
    restricted = getattr(member, "restricted_mentor", member.mentor)
    return bool(names & (handles(member) if restricted else handles(member) | GROUP))


def signer_name(signer: str) -> str:
    return signer.split(" (")[0].strip()


class Bell:
    def __init__(self, brain: Brain) -> None:
        self.brain = brain
        self._cache: dict[tuple[str, str, str, bool], dict[str, Any]] = {}
        self._lock = threading.Lock()

    def page_url(self, page: str, anchor: str = "") -> str:
        return f"/page/{page}{anchor}"

    def title(self, page: str, titles: dict[str, str]) -> str:
        if page not in titles:
            from .search import title_of

            titles[page] = title_of(page, self.brain.repo.read(page) or "")
        return titles[page]

    def gather(self, member: Member) -> dict[str, Any]:
        """Every note for a teammate, and what waits on them. Cached until the brain changes, or the day
        does: what's due soon depends on the date."""
        restricted = bool(getattr(member, "restricted_mentor", member.mentor))
        key = (self.brain.repo.head(), member.slug, self.brain.today(), restricted)
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        result = self._gather(member)
        with self._lock:
            if len(self._cache) > 64:
                self._cache.clear()
            self._cache[key] = result
        return result

    def _gather_mentor(self, member: Member) -> dict[str, Any]:
        """A restricted mentor hears when someone @mentions them by name, or replies to their comment
        or in a conversation they joined, on pages they can read. Nothing waits on a restricted mentor."""
        notes: list[dict[str, Any]] = []
        titles: dict[str, str] = {}
        me = member.slug
        mentor_can_read = getattr(self.brain, "mentor_can_read", lambda p: True)

        def note(at: str, who: str, text: str, url: str, quote: str | None = None, kind: str = "mention") -> None:
            notes.append({"kind": kind, "at": at, "who": who, "text": text, "url": url, "quote": quote})

        for page, t in self.brain.comments.all_threads():
            if t["kind"] != "comment" or not mentor_can_read(page):
                continue
            if page.startswith("meetings/"):
                filter_meeting = getattr(self.brain, "filter_meeting_comments_for_mentor", None)
                if filter_meeting is not None and not filter_meeting(page, [t]):
                    continue
            name = self.title(page, titles)
            if t.get("slug") != me and mentions(t.get("text"), member):
                note(t["at"], t["by"], f"mentioned you in a comment on {name}", self.page_url(page, f"#t-{t['id']}"), t.get("text"))
            took_part = t.get("slug") == me
            for e in t.get("events", []):
                if e.get("slug") == me:
                    took_part = True
                    continue
                if e["type"] != "reply":
                    continue
                url = f"{self.page_url(page)}#r-{t['id']}"
                if mentions(e.get("text"), member):
                    note(e["at"], e["by"], f"mentioned you in a reply on {name}", url, e.get("text"))
                elif t.get("slug") == me:
                    note(e["at"], e["by"], f"replied to your comment on {name}", url, e.get("text"), kind="reply")
                elif took_part:
                    note(e["at"], e["by"], f"replied in a conversation you're in on {name}", url, e.get("text"), kind="reply")
        for path in self.brain.repo.tracked_files():
            if not path.startswith("discussion/") or not path.endswith(".md") or path == "discussion/README.md":
                continue
            page = path[len("discussion/") :]
            if not mentor_can_read(page):
                continue
            for r in self.brain.replies_thread(page):
                if signer_name(r["signer"]) != member.name and mentions(r["body"], member):
                    note(r["date"], signer_name(r["signer"]), f"mentioned you in a reply to {self.title(page, titles)}", f"{self.page_url(page)}#replies", r["body"])
        notes.sort(key=lambda n: when(n["at"], self.brain.tz), reverse=True)
        return {"notes": notes[:60], "waiting": []}

    def _gather(self, member: Member) -> dict[str, Any]:
        if getattr(member, "restricted_mentor", member.mentor):
            return self._gather_mentor(member)
        me = member.slug
        notes: list[dict[str, Any]] = []
        waiting: list[dict[str, Any]] = []
        owners: dict[str, str | None] = {}
        titles: dict[str, str] = {}

        def owner_of(page: str) -> str | None:
            if page not in owners:
                owner = self.brain.page_owner(page)
                owners[page] = owner.slug if owner else None
            return owners[page]

        def note(kind: str, at: str, who: str, text: str, url: str, **extra: Any) -> None:
            notes.append({"kind": kind, "at": at, "who": who, "text": text, "url": url, **extra})

        # -- comments and suggestions on passages ---------------------------------------------
        for page, t in self.brain.comments.all_threads():
            name = self.title(page, titles)
            url = self.page_url(page, f"#t-{t['id']}")
            kind_word = "suggested edit" if t["kind"] == "suggestion" else "comment"
            if t.get("slug") != me:
                if mentions(t.get("text"), member):
                    note("mention", t["at"], t["by"], f"mentioned you in a {kind_word} on {name}", url, quote=t.get("text"))
                elif owner_of(page) == me:
                    note("page-comment", t["at"], t["by"], f"added a {kind_word} on your page {name}", url, quote=t.get("text"))
            took_part = t.get("slug") == me
            for e in t.get("events", []):
                if e.get("slug") == me:
                    took_part = True
                    continue
                if e["type"] == "reply":
                    if mentions(e.get("text"), member):
                        note("mention", e["at"], e["by"], f"mentioned you in a reply on {name}", f"{self.page_url(page)}#r-{t['id']}", quote=e.get("text"))
                    elif took_part:
                        whose = "your" if t.get("slug") == me else "a"
                        note("reply", e["at"], e["by"], f"replied in {whose} conversation on {name}", f"{self.page_url(page)}#r-{t['id']}", quote=e.get("text"))
                elif e["type"] in ("accept", "decline") and t.get("slug") == me:
                    done = "accepted" if e["type"] == "accept" else "declined"
                    forced = " as admin" if e.get("forced") else ""
                    note("decided", e["at"], e["by"], f"{done}{forced} your suggested edit on {name}", url, quote=e.get("text"))
            if t["kind"] == "suggestion" and t.get("status") == "open":
                votes = votes_of(t)
                agreed = approvals(t)
                since = max([e["at"] for e in t.get("events", []) if e["type"] == "revise"] or [t["at"]])
                if me not in votes:
                    by = "Your AI's" if t.get("slug") == me else f"{t['by']}'s"
                    waiting.append({"kind": "vote", "at": since, "who": "", "text": f"{by} suggested edit on {name} is waiting for your approval", "url": url, "quote": t.get("text")})
                elif t.get("slug") == me and len(agreed) >= self.brain.comments.approvals_needed():
                    last = max(v.get("at") or since for v in votes.values())
                    waiting.append({"kind": "ready", "at": last, "who": "", "text": f"Your suggested edit on {name} has {len(agreed)} approvals and can go into the page", "url": url})

        # -- replies to whole pages -------------------------------------------------------------
        for path in self.brain.repo.tracked_files():
            if not path.startswith("discussion/") or not path.endswith(".md") or path == "discussion/README.md":
                continue
            page = path[len("discussion/") :]
            replies = self.brain.replies_thread(page)
            if not replies:
                continue
            commits = list(reversed(self.brain.repo.log(path=path, limit=200)))
            # Replies only ever get added, one per change, so the n-th reply came with the n-th change.
            times = [c.date for c in commits][-len(replies) :] if len(commits) >= len(replies) else []
            name = self.title(page, titles)
            for i, r in enumerate(replies):
                who = signer_name(r["signer"])
                author = self.brain.team.by_slug(next((m.slug for m in self.brain.team.members if m.name == who), None))
                if author is not None and author.slug == me:
                    continue
                at = times[i] if times else r["date"]
                if mentions(r["body"], member):
                    note("mention", at, who, f"mentioned you in a reply to {name}", f"{self.page_url(page)}#replies", quote=r["body"])
                elif owner_of(page) == me:
                    note("page-reply", at, who, f"replied to your page {name}", f"{self.page_url(page)}#replies", quote=r["body"])

        # -- tasks ----------------------------------------------------------------------------
        board = self.brain.tasks
        today = datetime.now(self.brain.tz).date()
        for t in board.tasks():
            url = f"/tasks/{t['id']}"
            mine = board.is_for(t, me)
            if t.get("slug") != me:
                # A task for you says so, mention or not. A mention in someone else's task says that.
                if mine and t.get("status") != "canceled":
                    whom = "everyone" if "everyone" in t.get("for", []) else "you"
                    note("task", t["at"], t["by"], f"added a task for {whom}: “{t['title']}”", url)
                elif mentions(t.get("notes"), member):
                    note("mention", t["at"], t["by"], f"mentioned you in the task “{t['title']}”", url)
            for a in t.get("activity", []):
                if a.get("type") == "assigned" and a.get("slug") != me and me in a.get("added", []):
                    note("task", a["at"], a["by"], f"gave you the task “{t['title']}”", url)
            took_part = t.get("slug") == me or mine
            for c in t.get("comments", []):
                if c.get("slug") == me:
                    took_part = True
                    continue
                if mentions(c.get("text"), member):
                    note("mention", c["at"], c["by"], f"mentioned you on the task “{t['title']}”", url, quote=c.get("text"))
                elif took_part:
                    note("task-comment", c["at"], c["by"], f"commented on the task “{t['title']}”", url, quote=c.get("text"))
            if mine and t.get("status") in ("todo", "doing") and me not in t.get("done_by", []) and t.get("due"):
                due = datetime.fromisoformat(t["due"]).date()
                days = (due - today).days
                if days <= 2:
                    label = "overdue" if days < 0 else ("due today" if days == 0 else ("due tomorrow" if days == 1 else "due in 2 days"))
                    start = (due - timedelta(days=2)).isoformat()
                    waiting.append({"kind": "due", "at": start, "who": "", "text": f"“{t['title']}” is {label}", "url": url, "late": days < 0})

        notes.sort(key=lambda n: when(n["at"], self.brain.tz), reverse=True)
        waiting.sort(key=lambda n: when(n["at"], self.brain.tz), reverse=True)
        return {"notes": notes[:60], "waiting": waiting}

    def for_member(self, member: Member, seen: str | None) -> dict[str, Any]:
        """The bell for a teammate: notes and waiting items, each marked new or not, and the count."""
        data = self.gather(member)
        tz = self.brain.tz
        line = when(seen, tz)
        notes = [{**n, "new": when(n["at"], tz) > line} for n in data["notes"]]
        waiting = [{**n, "new": when(n["at"], tz) > line} for n in data["waiting"]]
        return {"notes": notes, "waiting": waiting, "unread": sum(n["new"] for n in notes + waiting)}

    def reasons(self, member: Member, page: str, t: dict[str, Any]) -> list[str]:
        """Why a comment concerns a teammate, for the Comments page. A restricted mentor: only being mentioned or replied to."""
        me = member.slug
        out = []
        if getattr(member, "restricted_mentor", member.mentor):
            texts = [t.get("text") if t.get("slug") != me else None] + [e.get("text") for e in t.get("events", []) if e.get("slug") != me]
            out = ["Mentions you"] if any(mentions(x, member) for x in texts) else []
            took_part = t.get("slug") == me or any(e.get("slug") == me for e in t.get("events", []))
            if took_part and any(e["type"] == "reply" and e.get("slug") != me for e in t.get("events", [])):
                out.append("Replies to you" if t.get("slug") == me else "In your conversation")
            return out
        texts = [t.get("text")] + [e.get("text") for e in t.get("events", []) if e.get("slug") != me]
        if t.get("slug") != me and mentions(t.get("text"), member) or any(mentions(x, member) for x in texts[1:]):
            out.append("Mentions you")
        took_part = t.get("slug") == me or any(e.get("slug") == me for e in t.get("events", []))
        if took_part and any(e["type"] == "reply" and e.get("slug") != me for e in t.get("events", [])):
            out.append("Replies to you" if t.get("slug") == me else "In your conversation")
        if t["kind"] == "suggestion" and t.get("status") == "open":
            if me not in votes_of(t):
                out.append("Waiting for your approval")
            elif t.get("slug") == me and len(approvals(t)) >= self.brain.comments.approvals_needed():
                out.append("Ready to go in")
        return out
