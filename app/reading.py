"""How the website lays a page out for reading.

Only the website uses this. Agents read the raw markdown through `fetch`, unchanged.

- The page's H1 becomes its title, shown above the text.
- A dated status note at the top, such as "*4 Nov 2026. First structured draft…*" or
  "**First sketch, v0.4, 4 Nov 2026.** …", moves to the end of the page, next to its history.
  Notices that change how to read the page ("**Parked.**", "**Status: replaced by…**") stay on top.
- A meeting's Date / Added by / Kind list becomes the page header.
- HTML comments are hidden. futures.md uses them as markers for its web page
  (`<!-- .dek -->`, `<!-- .status -->`, `<!-- meta: … -->`), and the memory pages use `<!-- timeline -->`.
- H2 and H3 headings get ids, so in-page links work and long pages get a table of contents.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import re
from dataclasses import dataclass, field

from markdown_it import MarkdownIt
from markdown_it.token import Token
from markupsafe import Markup, escape

MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
DATE = re.compile(rf"\b\d{{1,2}} (?:{MONTHS})[a-z]* \d{{4}}\b|\b\d{{4}}-\d{{2}}-\d{{2}}\b", re.IGNORECASE)
VERSION = re.compile(r"\bv\d+(?:\.\d+)*\b")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
COMMENT_LINE = re.compile(r"\s*<!--(.*?)-->\s*")
FENCE = re.compile(r"^\s{0,3}(```|~~~)")
SUBHEADING = re.compile(r"^#{2,6}\s")
TITLE = re.compile(r"^#\s+(.+?)\s*#*\s*$")
MEETING_FACT = re.compile(r"^- (Date|Added by|Kind): (.+)$")
MEETING_MENTORS = re.compile(r"^- Mentors: .+$")
SPEAKERS = "> No speaker labels"
# Only the first few paragraphs under the title can be a status note.
NOTE_REACH = 3


@dataclass
class Layout:
    """A page split for the reader. Every part is markdown."""

    title: str = ""
    lead: str = ""
    body: str = ""
    notes: list[str] = field(default_factory=list)
    facts: dict[str, str] = field(default_factory=dict)
    caution: str = ""


def _dated(text: str) -> bool:
    return bool(DATE.search(text) or VERSION.search(text))


def status_note(paragraph: str) -> str | None:
    """The note to show at the end if this opening paragraph is a dated status note, else None."""
    s = paragraph.strip()
    if not s or s[0] in "-+|>#<" or re.match(r"\d+[.)]\s", s):
        return None
    # A wholly italic paragraph with a date: "*4 Nov 2026. First structured draft…*"
    whole = re.fullmatch(r"([*_])(?![*_\s])(.+?)(?<![*_\s])\1", s, flags=re.DOTALL)
    if whole and _dated(whole.group(2)):
        return whole.group(2).strip()
    # A bold label with a date or version: "**Discussion draft, updated 4 Nov 2026.** Twelve problems…"
    label = re.match(r"\*\*(.+?)\*\*", s)
    if label and _dated(label.group(1)):
        return s
    # A short plain label with a date: "Research note, 5 Nov 2026. Every fact here…"
    first = re.split(r"(?<=\.)\s", s, maxsplit=1)[0]
    if len(first) <= 60 and DATE.search(first) and not re.search(r"[*_\[`]", first):
        return s
    return None


def strip_comments(text: str) -> str:
    """Remove HTML comments, except inside code blocks."""
    out: list[str] = []
    prose: list[str] = []
    fenced = False

    def flush() -> None:
        if prose:
            out.append(COMMENT.sub("", "\n".join(prose)))
            prose.clear()

    for line in text.split("\n"):
        if fenced:
            out.append(line)
            fenced = not FENCE.match(line)
        elif FENCE.match(line):
            flush()
            out.append(line)
            fenced = True
        else:
            prose.append(line)
    flush()
    return "\n".join(out)


def split_page(text: str) -> Layout:
    """Split a markdown page into title, lead, body, status notes and meeting facts."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    # The opening is everything before the first subheading, outside code blocks.
    end, fenced = len(lines), False
    for i, line in enumerate(lines):
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced and SUBHEADING.match(line):
            end = i
            break
    opening, rest = lines[:end], lines[end:]

    page = Layout()
    for i, line in enumerate(opening):
        if line.strip():
            title = TITLE.match(line)
            if title:
                page.title = title.group(1)
                opening = opening[:i] + opening[i + 1 :]
            break

    kept: list[str] = []
    pending = None
    seen = 0
    for block in re.split(r"\n[ \t]*\n", "\n".join(opening)):
        own: list[str] = []
        for line in block.strip().split("\n"):
            marker = COMMENT_LINE.fullmatch(line)
            if marker and not own:
                name = marker.group(1).strip()
                if name == ".status":
                    pending = "note"
                elif name == ".dek":
                    pending = "lead"
                elif name.startswith("meta:"):
                    page.notes.append(name[len("meta:") :].strip())
                continue
            own.append(line)
        part = "\n".join(own).strip()
        if not part:
            continue
        seen += 1
        if pending == "note":
            page.notes.append(part)
        elif pending == "lead":
            page.lead = part
        elif all(MEETING_FACT.match(line) or MEETING_MENTORS.match(line) for line in part.split("\n")):
            for line in part.split("\n"):
                match = MEETING_FACT.match(line)
                if match:
                    page.facts[match.group(1)] = match.group(2)
        elif part.startswith(SPEAKERS):
            page.caution = " ".join(line.lstrip("> ").strip() for line in part.split("\n"))
        elif seen <= NOTE_REACH and (note := status_note(part)) is not None:
            page.notes.append(note)
        else:
            kept.append(part)
        pending = None

    page.body = strip_comments("\n\n".join(kept) + "\n\n" + "\n".join(rest)).strip() + "\n"
    page.notes = [strip_comments(n).strip() for n in page.notes if strip_comments(n).strip()]
    page.lead = strip_comments(page.lead).strip()
    return page


def slugify(text: str, used: set[str]) -> str:
    """A GitHub-style heading id, so links like (#where-this-stands) work."""
    base = re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-") or "section"
    slug, n = base, 1
    while slug in used:
        slug, n = f"{base}-{n}", n + 1
    used.add(slug)
    return slug


def new_markdown() -> MarkdownIt:
    """The website's markdown: CommonMark with tables and strikethrough, and no raw HTML."""
    return MarkdownIt("commonmark", {"html": False}).enable("table").enable("strikethrough")


def _heading_ids(tokens: list[Token]) -> list[dict[str, str]]:
    used: set[str] = set()
    toc: list[dict[str, str]] = []
    for i, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag in ("h2", "h3"):
            children = tokens[i + 1].children or []
            text = "".join(c.content for c in children if c.type in ("text", "code_inline")).strip()
            hid = slugify(text, used)
            token.attrSet("id", hid)
            if token.tag == "h2":
                toc.append({"id": hid, "text": text})
    return toc


def _numbered(toc: list[dict[str, str]]) -> bool:
    return len(toc) >= 3 and not any(t["text"][:1].isdigit() for t in toc)


TABLE_OPEN = re.compile(r'<table((?: [a-z-]+="[^"]*")*)>')


def _table_frame(m: re.Match) -> str:
    attrs = dict(re.findall(r' ([a-z-]+)="([^"]*)"', m.group(1)))
    classes = " ".join(["table-wrap", *([attrs.pop("class")] if "class" in attrs else [])])
    rest = "".join(f' {k}="{v}"' for k, v in attrs.items())
    return f'<div class="{classes}"{rest}><table>'


def _wrap_tables(html: str) -> str:
    """Wide tables scroll inside a frame. A table's comment key and classes move to the frame."""
    return TABLE_OPEN.sub(_table_frame, html).replace("</table>", "</table></div>")


def render(markdown: MarkdownIt, body: str) -> tuple[Markup, list[dict[str, str]], bool]:
    """HTML for the body, its table of contents (the H2s), and whether to number the sections."""
    tokens = markdown.parse(body)
    toc = _heading_ids(tokens)
    html = markdown.renderer.render(tokens, markdown.options, {})
    return Markup(_wrap_tables(html)), toc, _numbered(toc)


# -- Blocks: the passages a teammate can comment on ------------------------------------------------

# Top-level paragraphs, headings, quotes and tables, and each item of a top-level list.
BLOCK_KINDS = {"paragraph_open": "paragraph", "heading_open": "heading", "blockquote_open": "quote", "table_open": "table"}
THREAD_MARK = "<!--frii-thread:{key}-->"
THREAD_MARK_RE = re.compile(r"<!--frii-thread:([0-9a-f]+(?:-\d+)?)-->\n?")


@dataclass
class Block:
    """One passage of a page: its key, its markdown as written, and what kind of block it is."""

    key: str
    source: str
    kind: str


def block_key(source: str) -> str:
    """A short key that stays the same while the passage's words do, however they are spaced."""
    return hashlib.sha1(" ".join(source.split()).encode("utf-8")).hexdigest()[:8]


def render_blocks(
    markdown: MarkdownIt,
    text: str,
    used: dict[str, int] | None = None,
    with_toc: bool = True,
    variants: dict[str, str] | None = None,
) -> tuple[Markup, list[dict[str, str]], bool, list[Block]]:
    """Like render, but every passage a teammate can comment on gets data-block="<key>", followed by
    a marker (THREAD_MARK) where the website puts that passage's comments.

    `used` counts keys across the calls for one page (its lead and its body), so two identical
    passages get different keys. `variants` maps a key to other versions of that passage (a suggested
    change, marked and applied): they go right after it, and the passage gets class="has-alt" and
    data-show="marked", which picks the version CSS shows. A list item's own text is wrapped in
    <div class="b-orig">, so CSS can swap it for a variant.
    """
    variants = variants or {}
    used = {} if used is None else used
    tokens = markdown.parse(text)
    toc = _heading_ids(tokens) if with_toc else []
    lines = text.split("\n")
    blocks: list[Block] = []
    before: dict[int, list[Token]] = {}
    after: dict[int, list[Token]] = {}
    for i, token in enumerate(tokens):
        if token.level == 0 and token.type in BLOCK_KINDS:
            kind = BLOCK_KINDS[token.type]
        elif token.type == "list_item_open" and token.level == 1:
            kind = "item"
        else:
            continue
        if not token.map:
            continue
        source = "\n".join(lines[token.map[0] : token.map[1]]).strip()
        if not source:
            continue
        key = block_key(source)
        used[key] = used.get(key, 0) + 1
        if used[key] > 1:
            key = f"{key}-{used[key]}"
        token.attrSet("data-block", key)
        closing = token.type.replace("_open", "_close")
        end = next(j for j in range(i + 1, len(tokens)) if tokens[j].type == closing and tokens[j].level == token.level)

        def raw(html: str) -> Token:
            t = Token("html_block", "", 0)
            t.content = html + "\n"
            return t

        variant = variants.get(key)
        if variant:
            token.attrJoin("class", "has-alt")
            token.attrSet("data-show", "marked")
        # A list item's comments go inside the item, so the list stays a list.
        if kind == "item":
            if variant:
                after.setdefault(i, []).append(raw('<div class="b-orig">'))
                before.setdefault(end, []).append(raw("</div>" + variant))
            before.setdefault(end, []).append(raw(THREAD_MARK.format(key=key)))
        else:
            if variant:
                after.setdefault(end, []).append(raw(variant))
            after.setdefault(end, []).append(raw(THREAD_MARK.format(key=key)))
        blocks.append(Block(key, source, kind))
    out: list[Token] = []
    for i, token in enumerate(tokens):
        out.extend(before.get(i, []))
        out.append(token)
        out.extend(after.get(i, []))
    html = markdown.renderer.render(out, markdown.options, {})
    return Markup(_wrap_tables(html)), toc, _numbered(toc), blocks


def passage_words(markdown: MarkdownIt, source: str) -> str:
    """A passage's words as a reader sees them, with no spaces at all, so a paragraph on a reading page
    built from the same markdown can be matched to it however either one is spaced."""
    shown = html.unescape(re.sub(r"<[^>]*>", "", markdown.render(source)))
    return re.sub(r"\s+", "", shown)


def page_blocks(markdown: MarkdownIt, text: str) -> list[Block]:
    """Every passage of a markdown page a teammate can comment on, as the website shows it."""
    page = split_page(text)
    used: dict[str, int] = {}
    blocks = render_blocks(markdown, page.lead, used, with_toc=False)[3] if page.lead.strip() else []
    return blocks + render_blocks(markdown, page.body, used)[3]


def csv_table(text: str, limit: int = 1000) -> Markup:
    """A CSV file as a readable table."""
    rows = list(csv.reader(io.StringIO(text or "")))[:limit]
    if not rows:
        return Markup("")
    head, *body = rows
    cells = "".join(f"<th>{escape(c)}</th>" for c in head)
    lines = "".join("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in row) + "</tr>" for row in body)
    return Markup(f'<div class="table-wrap"><table><thead><tr>{cells}</tr></thead><tbody>{lines}</tbody></table></div>')


# -- Transcripts: folded away under the summary ---------------------------------------------------

TRANSCRIPT_HEADING = re.compile(r'<h2 [^>]*\bid="transcript(?:-\d+)?"[^>]*>.*?</h2>\n?', re.S)


def fold_transcript(html: str, words: int) -> Markup:
    """A meeting's or interview's "## Transcript" section, folded into a closed box: the page opens on
    the summary, and the transcript is a click away. Says so when there is no summary above it."""
    html = str(html)
    m = TRANSCRIPT_HEADING.search(html)
    if not m:
        return Markup(html)
    marker = THREAD_MARK_RE.match(html, m.end())  # the heading's own comments stay with it
    start = marker.end() if marker else m.end()
    nxt = html.find("<h2", start)
    end = nxt if nxt >= 0 else len(html)
    before = html[: m.start()]
    lead = "" if re.search(r"<(p|ul|ol|h[2-4]|blockquote|div)\b", before) else (
        '<p class="no-summary">No summary yet. Ask your AI to read the transcript and add one above it.</p>\n'
    )
    box = (
        f'<details class="transcript-fold" id="transcript"><summary>Transcript'
        f' <span class="muted small">· {words:,} words<span class="fold-hint"> · click to open</span></span></summary>\n'
        f"{html[m.end():start]}{html[start:end]}</details>\n"
    )
    return Markup(lead + before + box + html[end:])


def transcript_words(text: str) -> int:
    """How many words the "## Transcript" section of a page has."""
    parts = re.split(r"^## Transcript\s*$", text or "", maxsplit=1, flags=re.M)
    if len(parts) < 2:
        return 0
    return len(re.split(r"^## ", parts[1], maxsplit=1, flags=re.M)[0].split())
