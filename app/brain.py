"""What the brain can do. The AI tools and the website both go through this class."""

from __future__ import annotations

import json
import posixpath
import re
import threading
import unicodedata
from dataclasses import dataclass
from datetime import date as Date
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from . import memory, reading
from .comments import CommentBoard, comments_path, is_comments_file
from .config import Member, Settings, Team
from .notify import Bell
from .outreach import Connections, Interviews
from .reading import split_page
from .repo import Commit, GitRepo
from .rules import (
    BRAIN_CONFIG_FILE,
    MENTOR_NO,
    SETTINGS_FILE,
    ConflictError,
    RuleError,
    area,
    check_size,
    check_write,
    folder_owner,
    normalize_path,
)
from .search import Index, _snippet, normalize, parse_query, title_of, variants
from .state import MentorStore, PersonState
from .tasks import MD_PATH as TASKS_PAGE
from .tasks import TaskBoard

SEARCHABLE = (".md", ".txt", ".csv")
FETCH_CHARS = 40_000
MEMORY_PAGES = ("decisions", "open-questions", "action-items", "team")
SUMMARY_MODES = ("single", "dual")
DEFAULT_PAPERS: tuple[dict[str, Any], ...] = (
    {
        "path": "thesis.md",
        "nav": "Thesis",
        "icon": "book",
        "kicker": "Core plan",
        "about": "The team's central thesis, direction, and main plan.",
        "colour": "blue",
        "art": "summit",
    },
    {
        "path": "strategy.md",
        "nav": "Strategy",
        "icon": "compass",
        "kicker": "How we get there",
        "about": "The strategy, milestones, and key trade-offs.",
        "colour": "cyan",
        "art": "kite",
    },
    {
        "path": "hypotheses.md",
        "nav": "Hypotheses",
        "icon": "bulb",
        "kicker": "What we are testing",
        "about": "Core assumptions we test through interviews and evidence.",
        "colour": "indigo",
        "art": "lightbulb",
        "draft": True,
    },
    {
        "path": "evidence-log.md",
        "nav": "Evidence log",
        "icon": "check-circle",
        "kicker": "Research receipts",
        "about": "Sources, data, and facts behind the team's claims.",
        "colour": "slate",
        "art": "clipboard",
        "optional": True,
    },
)
DEFAULT_INTERVIEW_GROUPS: tuple[str, ...] = (
    "Users",
    "Customers",
    "Experts",
    "Partners",
    "Decision makers",
    "Researchers",
    "Other",
)
DEFAULT_INTERVIEW_PURPOSE = (
    "Hearing honest, unbiased perspectives first, building a warm network, "
    "and testing our core assumptions with real evidence."
)
DEFAULT_INTERVIEW_GUIDES: tuple[dict[str, Any], ...] = (
    {
        "path": "hypotheses.md",
        "kicker": "What we are testing",
        "about": "Core assumptions we test through interviews and evidence.",
        "colour": "indigo",
        "art": "lightbulb",
    },
    {
        "path": "interview-methods.md",
        "kicker": "How we run interviews",
        "about": "Warm contacts first, open discovery before pitching, and recording concrete evidence.",
        "colour": "slate",
        "art": "clipboard",
    },
)
_PAPER_COLOURS = ("blue", "cyan", "indigo", "slate")
_PAPER_ARTS = ("summit", "kite", "lightbulb", "clipboard")
_FENCE_RE = re.compile(r"^\s{0,3}(```|~~~)")
_H2_RE = re.compile(r"^## (.+?)\s*$")


@dataclass(frozen=True)
class Actor:
    """A teammate acting through one of their AIs, or through the website."""

    member: Member
    via: str

    @property
    def signer(self) -> str:
        return f"{self.member.name} ({self.via})"


def discussion_path(target: str) -> str:
    return f"discussion/{target}" if target.endswith(".md") else f"discussion/{target}.md"


def one_line(text: str) -> str:
    return " ".join((text or "").split())


def slugify(title: str, fallback: str = "meeting") -> str:
    text = unicodedata.normalize("NFKC", title).lower()
    text = re.sub(r"[^a-z0-9א-ת]+", "-", text).strip("-")
    return text[:60].strip("-") or fallback


def commit_summary(c: Commit, team: Team | None = None) -> dict[str, Any]:
    member = team.who(c.author_email) if team else None
    return {
        "commit": c.short,
        "date": c.date[:16].replace("T", " "),
        "when": c.date,
        "by": member.name if member else c.author_name,
        "summary": c.subject,
        "pages": c.files[:20],
    }


def plain(text: str) -> str:
    """Markdown to plain text, roughly: enough for summaries and excerpts."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`>#]+", "", text)
    return " ".join(text.split())


def nest_headings(text: str) -> str:
    """Headings inside a meeting summary sit under its "## Summary": a "# x" or "## x" becomes "### x"."""
    return re.sub(r"^#{1,2}(?=\s)", "###", text.strip(), flags=re.M)


def summary_of(text: str, limit: int = 180) -> str:
    """The first real paragraph of a page, cut to `limit` characters."""
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block or block.startswith(("#", "<!--", "|", "---", "```")):
            continue
        if re.fullmatch(r"(- (Date|Added by|Kind|Mentors): .+\n?)+", block):
            continue
        line = plain(block)
        if line:
            return line if len(line) <= limit else line[: limit - 1].rsplit(" ", 1)[0] + "…"
    return ""


_ENTRY = re.compile(r"^- (\d{4}-\d{2}-\d{2}) · (.+?): (.*)$")


def log_entries(text: str) -> list[dict[str, str]]:
    """A memory page's log entries, newest first."""
    _, _, log = text.partition(memory.TIMELINE)
    entries: list[dict[str, str]] = []
    for line in log.splitlines():
        m = _ENTRY.match(line)
        if m:
            entries.append({"date": m.group(1), "signer": m.group(2), "text": m.group(3)})
        elif line.startswith("  ") and entries:
            entries[-1]["text"] += " " + line.strip()
    return list(reversed(entries))


def markdown_sections(text: str, titles: list[str]) -> str:
    """Pull whole '## Title' sections out of a markdown page."""
    out = []
    for title in titles:
        m = re.search(rf"^## {re.escape(title)}\n.*?(?=^## |\Z)", text, flags=re.M | re.S)
        if m:
            out.append(m.group(0).strip())
    return "\n\n".join(out)


def split_meeting_sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Split a meeting page into its header and a list of (H2 title, body) sections."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    header_lines: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    fenced = False
    for line in lines:
        if _FENCE_RE.match(line):
            fenced = not fenced
        if not fenced:
            m = _H2_RE.match(line)
            if m:
                sections.append((m.group(1).strip(), []))
                continue
        if sections:
            sections[-1][1].append(line)
        else:
            header_lines.append(line)
    header = "\n".join(header_lines).strip()
    parsed = [(title, "\n".join(body).strip()) for title, body in sections]
    return header, parsed


def meeting_meta(text: str) -> dict[str, str]:
    """Parse meeting metadata lines from the header of a meeting page."""
    header, _ = split_meeting_sections(text)
    return {
        k: v.strip()
        for k, v in re.findall(r"^- (Date|Added by|Kind|Mentors): (.+)$", header, flags=re.M)
    }


def is_meeting_text_visible_to_mentors(text: str) -> bool:
    """True when a meeting page's header marks it visible to mentors."""
    return (meeting_meta(text).get("Mentors") or "").strip().lower() in ("visible", "yes", "true")


def _has_mentor_summary(text: str) -> bool:
    """True when a meeting page contains a non-empty '## Mentor summary' section."""
    _, sections = split_meeting_sections(text)
    return any(heading.strip().lower() == "mentor summary" and bool(body.strip()) for heading, body in sections)


_MEETING_META_LINE_RE = re.compile(r"^- (Date|Added by|Kind|Mentors):.*$")
_EMPTY_MENTOR_SUMMARY = "No summary has been added for this meeting yet."


def mentor_meeting_text(text: str) -> str:
    """Reconstruct mentor-safe markdown for a meeting page (never includes raw transcript)."""
    header, sections = split_meeting_sections(text)
    parts: list[str] = []
    title_line = next((ln.strip() for ln in header.splitlines() if ln.startswith("# ")), "")
    if title_line:
        parts.append(title_line)
    meta_lines = [
        ln.strip()
        for ln in header.splitlines()
        if re.match(r"^- (Date|Added by|Kind): .+$", ln)
    ]
    if meta_lines:
        parts.append("\n".join(meta_lines))

    by_title: dict[str, str] = {}
    for heading, body in sections:
        key = heading.strip().lower()
        if key not in by_title and body.strip():
            by_title[key] = body.strip()

    if "mentor summary" in by_title:
        parts.append(f"## Summary\n\n{by_title['mentor summary']}")
    elif "summary" in by_title:
        parts.append(f"## Summary\n\n{by_title['summary']}")
    elif "notes" in by_title:
        parts.append(f"## Notes\n\n{by_title['notes']}")
    else:
        parts.append(f"## Summary\n\n{_EMPTY_MENTOR_SUMMARY}")
    return "\n\n".join(parts) + "\n"


def mentor_meeting_search_text(text: str) -> str:
    """Title and mentor-safe summary body without top header metadata lines."""
    safe = mentor_meeting_text(text)
    header, sections = split_meeting_sections(safe)
    parts: list[str] = []
    title_lines = [
        ln.strip()
        for ln in header.splitlines()
        if ln.strip() and not _MEETING_META_LINE_RE.match(ln.strip())
    ]
    if title_lines:
        parts.append("\n".join(title_lines))
    for _, body in sections:
        cleaned = body.strip()
        if cleaned and cleaned != _EMPTY_MENTOR_SUMMARY:
            parts.append(cleaned)
    return "\n\n".join(parts)


class Brain:
    def __init__(
        self,
        settings: Settings,
        repo: GitRepo,
        people: PersonState,
        mentors: MentorStore | None = None,
    ) -> None:
        self.settings = settings
        self.mentors = mentors if mentors is not None else MentorStore()
        self.repo = repo
        self.people = people
        self.index = Index()
        self._index_lock = threading.Lock()
        self.tz = ZoneInfo(settings.timezone)
        self.comments = CommentBoard(self)
        self.tasks = TaskBoard(self)
        self.interviews = Interviews(self)
        self.connections = Connections(self)
        self.bell = Bell(self)

    @property
    def team(self) -> Team:
        return self.mentors.merge_team(self.settings.team)

    # -- small helpers ----------------------------------------------------------------------

    def today(self) -> str:
        return datetime.now(self.tz).date().isoformat()

    def url(self, path: str) -> str:
        return f"{self.settings.base_url}/page/{quote(path)}"

    def _message(self, summary: str, note: str, actor: Actor) -> str:
        note = (note or "").strip() or "No note given."
        return f"{summary}\n\n{note}\n\nChanged through {self.settings.brain_name} by {actor.member.name} via {actor.via}."

    def _saved(self, path: str, commit: Commit, **extra: Any) -> dict[str, Any]:
        return {
            "saved": path,
            "revision": self.repo.revision(path),
            "commit": commit.short,
            "url": self.url(path),
            **extra,
        }

    def _append_with_retry(self, path: str, build, *, actor: Actor, summary: str, note: str) -> Commit:
        """Append-only changes commute, so a collision is retried on the fresh page."""
        for attempt in range(3):
            text, rev = self.repo.read_with_revision(path)
            new_text, expected = build(text, rev)
            check_size(new_text)
            try:
                return self.repo.apply(
                    {path: new_text},
                    author=actor.member,
                    message=self._message(summary, note, actor),
                    expected={path: expected},
                )
            except ConflictError:
                if attempt == 2:
                    raise
                self.repo.refresh()
        raise AssertionError("unreachable")

    def page_owner(self, path: str) -> Member | None:
        """The teammate a page belongs to: its folder's owner, or whoever created it."""
        slug = folder_owner(path)
        if slug:
            return self.team.by_slug(slug)
        created = self.repo.creator(path)
        return self.team.by_email(created.author_email) if created else None

    def _refresh_index(self) -> None:
        with self._index_lock:
            revs = self.repo.revisions()
            paths = {p for p in revs if p.endswith(SEARCHABLE)}
            for path in paths:
                if self.index.revision(path) != revs[path]:
                    self.index.update(path, revs[path], self.repo.read(path) or "")
            self.index.retain(paths)

    def warm(self) -> None:
        """Clone and index ahead of the first request."""
        self.repo.ensure()
        self._refresh_index()

    # -- workspace config, admin settings and mentor boundaries -----------------------------

    def workspace_config(self) -> dict[str, Any]:
        """Team workspace configuration from brain.config.json merged with Settings defaults."""
        raw = self.repo.read(BRAIN_CONFIG_FILE)
        data: dict[str, Any] = {}
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    data = parsed
            except ValueError:
                data = {}

        def clean_text(value: Any) -> str:
            return value.strip() if isinstance(value, str) else ""

        name = clean_text(data.get("name")) or self.settings.brain_name
        tagline = clean_text(data.get("tagline")) or self.settings.team_tagline
        mission = clean_text(data.get("mission")) or self.settings.team_mission

        approvals_needed = self.settings.approvals_needed
        raw_approvals = data.get("approvals_needed")
        if isinstance(raw_approvals, int) and not isinstance(raw_approvals, bool) and raw_approvals > 0:
            approvals_needed = raw_approvals
        elif isinstance(raw_approvals, str) and raw_approvals.strip().isdigit() and int(raw_approvals.strip()) > 0:
            approvals_needed = int(raw_approvals.strip())

        papers: list[dict[str, Any]] = []
        raw_papers = data.get("papers")
        if isinstance(raw_papers, list):
            seen_paths: set[str] = set()
            for idx, entry in enumerate(raw_papers):
                if isinstance(entry, str):
                    entry = {"path": entry}
                if not isinstance(entry, dict):
                    continue
                raw_path = clean_text(entry.get("path"))
                if not raw_path:
                    continue
                try:
                    norm_path = normalize_path(raw_path)
                except RuleError:
                    continue
                if norm_path in seen_paths:
                    continue
                seen_paths.add(norm_path)
                stem_label = Path(norm_path).stem.replace("-", " ").replace("_", " ").strip().title() or norm_path
                papers.append(
                    {
                        "path": norm_path,
                        "nav": clean_text(entry.get("nav")) or stem_label,
                        "icon": clean_text(entry.get("icon")) or "book",
                        "kicker": clean_text(entry.get("kicker")) or "Main paper",
                        "about": clean_text(entry.get("about")),
                        "colour": clean_text(entry.get("colour") or entry.get("color")) or _PAPER_COLOURS[idx % len(_PAPER_COLOURS)],
                        "art": clean_text(entry.get("art")) or _PAPER_ARTS[idx % len(_PAPER_ARTS)],
                        "draft": bool(entry.get("draft", False)),
                        "optional": bool(entry.get("optional", False)),
                    }
                )
        if not papers:
            papers = [dict(p) for p in DEFAULT_PAPERS]

        interview_groups: list[str] = []
        raw_groups = data.get("interview_groups")
        if isinstance(raw_groups, list):
            seen_groups: set[str] = set()
            for g in raw_groups:
                cleaned = clean_text(g)
                if cleaned and cleaned.lower() not in seen_groups:
                    seen_groups.add(cleaned.lower())
                    interview_groups.append(cleaned)
        groups_tuple = tuple(interview_groups) if interview_groups else DEFAULT_INTERVIEW_GROUPS

        interview_purpose = clean_text(data.get("interview_purpose")) or DEFAULT_INTERVIEW_PURPOSE

        if "interview_guides" in data and isinstance(data["interview_guides"], list):
            interview_guides: list[dict[str, Any]] = []
            seen_guides: set[str] = set()
            for idx, entry in enumerate(data["interview_guides"]):
                if isinstance(entry, str):
                    entry = {"path": entry}
                if not isinstance(entry, dict):
                    continue
                raw_path = clean_text(entry.get("path"))
                if not raw_path:
                    continue
                try:
                    norm_path = normalize_path(raw_path)
                except RuleError:
                    continue
                if norm_path in seen_guides:
                    continue
                seen_guides.add(norm_path)
                interview_guides.append(
                    {
                        "path": norm_path,
                        "kicker": clean_text(entry.get("kicker")) or "Interview guide",
                        "about": clean_text(entry.get("about")),
                        "colour": clean_text(entry.get("colour") or entry.get("color")) or _PAPER_COLOURS[(idx + 2) % len(_PAPER_COLOURS)],
                        "art": clean_text(entry.get("art")) or ("lightbulb" if idx == 0 else "clipboard"),
                    }
                )
        else:
            interview_guides = [dict(g) for g in DEFAULT_INTERVIEW_GUIDES]

        return {
            "name": name,
            "tagline": tagline,
            "mission": mission,
            "approvals_needed": approvals_needed,
            "papers": papers,
            "interview_groups": groups_tuple,
            "interview_purpose": interview_purpose,
            "interview_guides": interview_guides,
        }

    def folder_paper_paths(self) -> list[str]:
        """Shared main papers saved inside papers/ (excluding README and hidden files)."""
        return sorted(
            p
            for p in self.repo.tracked_files()
            if p.startswith("papers/")
            and p.endswith((".md", ".txt"))
            and p != "papers/README.md"
            and not any(part.startswith(".") for part in p.split("/"))
        )

    def main_paper_paths(self) -> frozenset[str]:
        """Paths of the workspace's main papers, shared papers/, and interview guides, with root .md fallback."""
        cfg = self.workspace_config()
        paper_paths = [p["path"] for p in cfg["papers"]]
        guide_paths = [g["path"] for g in cfg["interview_guides"]]
        folder_papers = self.folder_paper_paths()
        paths: set[str] = set(paper_paths) | set(guide_paths) | set(folder_papers)
        if not any(self.repo.exists(p) for p in paper_paths) and not folder_papers:
            for p in self.repo.tracked_files():
                if (
                    "/" not in p
                    and p.endswith((".md", ".txt"))
                    and p not in ("BRAIN.md", "CLAUDE.md", "README.md", BRAIN_CONFIG_FILE)
                ):
                    paths.add(p)
        return frozenset(paths)

    def interview_groups(self) -> tuple[str, ...]:
        """Configured stakeholder groups for interviews."""
        return tuple(self.workspace_config()["interview_groups"])

    def _parse_settings(self, raw: str | None) -> dict[str, Any]:
        default: dict[str, Any] = {"meeting_summary_mode": "single", "starred_papers": []}
        if not raw:
            return dict(default)
        try:
            data = json.loads(raw)
        except ValueError:
            return dict(default)
        if not isinstance(data, dict):
            return dict(default)
        mode = str(data.get("meeting_summary_mode") or "single").strip().lower()
        if mode not in SUMMARY_MODES:
            mode = "single"
        raw_starred = data.get("starred_papers")
        starred: list[str] = []
        seen: set[str] = set()
        if isinstance(raw_starred, list):
            for item in raw_starred:
                if not isinstance(item, str) or not item.strip():
                    continue
                try:
                    norm = normalize_path(item)
                except RuleError:
                    continue
                if norm not in seen:
                    seen.add(norm)
                    starred.append(norm)
        return {**data, "meeting_summary_mode": mode, "starred_papers": starred}

    def get_settings(self) -> dict[str, Any]:
        return self._parse_settings(self.repo.read(SETTINGS_FILE))

    def update_settings(
        self, actor: Actor, *, meeting_summary_mode: str | None = None
    ) -> dict[str, Any]:
        if not actor.member.admin:
            raise RuleError("Only an admin can change brain settings.")
        updates: dict[str, Any] = {}
        if meeting_summary_mode is not None:
            mode = str(meeting_summary_mode).strip().lower()
            if mode not in SUMMARY_MODES:
                raise RuleError('meeting_summary_mode must be "single" or "dual".')
            updates["meeting_summary_mode"] = mode
        for attempt in range(3):
            raw, rev = self.repo.read_with_revision(SETTINGS_FILE)
            current = self._parse_settings(raw)
            updated = {**current, **updates}
            if updated == current:
                return {"settings": current, "changed": False}
            payload = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
            if raw == payload:
                return {"settings": updated, "changed": False}
            try:
                commit = self.repo.apply(
                    {SETTINGS_FILE: payload},
                    author=actor.member,
                    message=self._message(
                        "Update brain settings",
                        f"meeting_summary_mode={updated['meeting_summary_mode']}",
                        actor,
                    ),
                    expected={SETTINGS_FILE: rev or "new"},
                )
                return {"settings": updated, "commit": commit.short, "changed": True}
            except ConflictError:
                if attempt == 2:
                    raise
                self.repo.refresh()
        raise AssertionError("unreachable")

    def toggle_paper_star(self, actor: Actor, path: str) -> dict[str, Any]:
        """Star or unstar a paper for the team so starred papers always show first."""
        if actor.member.restricted_mentor:
            raise RuleError(MENTOR_NO)
        path = normalize_path(path)
        if not self.repo.exists(path):
            raise RuleError(f"There's no page at {path}.")
        if path not in self.main_paper_paths():
            raise RuleError("Only main papers can be starred.")
        for attempt in range(3):
            raw, rev = self.repo.read_with_revision(SETTINGS_FILE)
            current = self._parse_settings(raw)
            starred = list(current["starred_papers"])
            if path in starred:
                starred.remove(path)
                now_starred = False
            else:
                starred.append(path)
                now_starred = True
            updated = {**current, "starred_papers": starred}
            payload = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
            verb = "Star" if now_starred else "Unstar"
            try:
                commit = self.repo.apply(
                    {SETTINGS_FILE: payload},
                    author=actor.member,
                    message=self._message(
                        f"{verb} paper: {path}",
                        f"{'Starred' if now_starred else 'Unstarred'} {path} in main papers.",
                        actor,
                    ),
                    expected={SETTINGS_FILE: rev or "new"},
                )
                return {
                    "path": path,
                    "starred": now_starred,
                    "starred_papers": starred,
                    "commit": commit.short,
                }
            except ConflictError:
                if attempt == 2:
                    raise
                self.repo.refresh()
        raise AssertionError("unreachable")

    def is_meeting_visible_to_mentors(self, path: str) -> bool:
        text = self.repo.read(path)
        return is_meeting_text_visible_to_mentors(text) if text else False

    def check_meeting_edit_permission(
        self, member: Member, path: str, old_text: str | None, new_text: str
    ) -> None:
        """Prevent non-admins from changing mentor visibility or stripping a mentor summary."""
        if not (path.startswith("meetings/") and path != "meetings/README.md") or member.admin:
            return
        was_visible = is_meeting_text_visible_to_mentors(old_text or "")
        now_visible = is_meeting_text_visible_to_mentors(new_text)
        if was_visible != now_visible:
            raise RuleError("Only an admin can change whether a meeting is visible to mentors.")
        if was_visible and _has_mentor_summary(old_text or "") and not _has_mentor_summary(new_text):
            raise RuleError(
                "Only an admin can remove a mentor summary on a meeting shared with mentors."
            )

    def set_meeting_mentor_visibility(
        self, actor: Actor, path: str, visible: bool
    ) -> dict[str, Any]:
        if not actor.member.admin:
            raise RuleError("Only an admin can change meeting visibility for mentors.")
        path = normalize_path(path)
        if not (path.startswith("meetings/") and path.endswith(".md") and path != "meetings/README.md"):
            raise RuleError("Choose a meeting page in meetings/.")
        text, rev = self.repo.read_with_revision(path)
        if text is None:
            raise RuleError(f"There's no page at {path}.")
        raw_lines = text.replace("\r\n", "\n").splitlines(keepends=True)
        fenced = False
        header_end = len(raw_lines)
        for idx, line in enumerate(raw_lines):
            if _FENCE_RE.match(line):
                fenced = not fenced
            elif not fenced and _H2_RE.match(line):
                header_end = idx
                break
        orig_header = raw_lines[:header_end]
        has_mentors_line = any(re.match(r"^- Mentors: .*\n?$", ln) for ln in orig_header)
        if not visible and not has_mentors_line:
            return {"path": path, "mentor_visible": False, "changed": False}
        header_lines = [ln for ln in orig_header if not re.match(r"^- Mentors: .*\n?$", ln)]
        if visible:
            meta_indices = [
                i for i, ln in enumerate(header_lines)
                if re.match(r"^- (Date|Added by|Kind): .*\n?$", ln)
            ]
            if meta_indices:
                last_idx = meta_indices[-1]
                if not header_lines[last_idx].endswith("\n"):
                    header_lines[last_idx] += "\n"
                header_lines.insert(last_idx + 1, "- Mentors: visible\n")
            else:
                title_idx = next((i for i, ln in enumerate(header_lines) if ln.startswith("# ")), None)
                if title_idx is not None:
                    if not header_lines[title_idx].endswith("\n"):
                        header_lines[title_idx] += "\n"
                    insert_at = title_idx + 1
                    if insert_at < len(header_lines) and header_lines[insert_at].strip() == "":
                        header_lines.insert(insert_at + 1, "- Mentors: visible\n\n")
                    else:
                        header_lines.insert(insert_at, "\n- Mentors: visible\n")
                else:
                    header_lines.insert(0, "- Mentors: visible\n\n")
        new_text = "".join(header_lines) + "".join(raw_lines[header_end:])
        if new_text == text:
            return {"path": path, "mentor_visible": bool(visible), "changed": False}
        commit = self.repo.apply(
            {path: new_text},
            author=actor.member,
            message=self._message(
                f"{'Share' if visible else 'Hide'} meeting with mentors: {title_of(path, text)}",
                "Visible to mentors (summary only)." if visible else "Hidden from mentors.",
                actor,
            ),
            expected={path: rev},
        )
        return {
            "path": path,
            "mentor_visible": bool(visible),
            "commit": commit.short,
            "changed": True,
        }

    def mentor_can_read(self, path: str) -> bool:
        try:
            norm = normalize_path(path)
        except RuleError:
            return False
        main_papers = self.main_paper_paths()
        if norm in main_papers:
            return True
        if norm.startswith("papers/") and norm.endswith((".md", ".txt")) and norm != "papers/README.md":
            return True
        if norm.startswith("web/") and norm.endswith(".html"):
            stem = norm[len("web/") : -len(".html")]
            return "/" not in stem and f"{stem}.md" in main_papers
        if norm.startswith("meetings/") and norm.endswith(".md") and norm != "meetings/README.md":
            return self.is_meeting_visible_to_mentors(norm)
        if norm.startswith("mentor-materials/") and norm != "mentor-materials/README.md":
            return True
        if norm.startswith("interviews/") and norm.endswith(".md"):
            return True
        return False

    def filter_meeting_comments_for_mentor(
        self, path: str, threads: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        comments_only = [t for t in threads if t.get("kind") != "suggestion"]
        if not path.startswith("meetings/"):
            return comments_only
        raw = self.repo.read(path) or ""
        if not is_meeting_text_visible_to_mentors(raw):
            return []
        safe = mentor_meeting_text(raw)
        safe_keys = {b.key for b in reading.page_blocks(self.comments.markdown, safe)}
        out: list[dict[str, Any]] = []
        for t in comments_only:
            anchor_text = (t.get("passage") or t.get("quote") or "").replace("\r\n", "\n").strip()
            if not anchor_text or anchor_text not in safe:
                continue
            anchor = t.get("anchor")
            if anchor and anchor not in safe_keys:
                continue
            if not anchor:
                quote_text = (t.get("quote") or "").replace("\r\n", "\n").strip()
                if quote_text and quote_text not in safe:
                    continue
            out.append(t)
        return out

    # -- reading ----------------------------------------------------------------------------

    def rules_text(self) -> str:
        brain = self.repo.read("BRAIN.md") or "BRAIN.md is missing."
        claude = self.repo.read("CLAUDE.md") or ""
        extra = markdown_sections(claude, ["Files", "Working rules"])
        if extra:
            brain += "\n\n---\n\n# The team's files and working rules (from CLAUDE.md)\n\n" + extra
        mode = self.get_settings()["meeting_summary_mode"]
        if mode == "dual":
            brain += (
                "\n\n---\n\n## Meeting summaries (current admin setting: dual)\n\n"
                "When adding a meeting with `add_meeting_notes`, write two summaries:\n"
                "- `summary`: the full team summary.\n"
                "- `mentor_summary`: a clean, concise summary written for mentors "
                "(no raw transcript or internal team-only details).\n"
            )
        else:
            brain += (
                "\n\n---\n\n## Meeting summaries (current admin setting: single)\n\n"
                "When adding a meeting with `add_meeting_notes`, pass one `summary`. "
                "If an admin later shares the meeting with mentors, mentors see that summary "
                "(never the transcript).\n"
            )
        brain += (
            "\n## Main papers (`papers/`)\n\n"
            "The `papers/` folder is a shared folder for the team's main papers "
            "(alongside any root papers configured in `brain.config.json`). "
            "Any teammate can create, upload, or edit `.md` and `.txt` papers in `papers/`, "
            "and mentors can read and comment on them.\n"
        )
        brain += (
            "\n## Mentor materials (`mentor-materials/`)\n\n"
            "Files saved in `mentor-materials/` are shared directly with mentors in their "
            "**Mentor materials** section (and are accessible to mentors' AIs). "
            "Any teammate can add or edit `.md` and `.txt` files there.\n"
        )
        return brain

    def fetch(
        self,
        path: str,
        offset: int = 0,
        max_chars: int = FETCH_CHARS,
        *,
        member: Member | None = None,
    ) -> dict[str, Any]:
        path = normalize_path(path)
        restricted = bool(member is not None and member.restricted_mentor)
        if restricted and not self.mentor_can_read(path):
            raise RuleError(
                "Mentors can only read main papers, mentor materials, shared meeting summaries, and interviews."
            )
        text, rev = self.repo.read_with_revision(path)
        if text is None:
            raise RuleError(f"There's no page at {path}. Use search or list_pages to find it.")
        if restricted and path.startswith("meetings/"):
            text = mentor_meeting_text(text)
        max_chars = max(1_000, min(int(max_chars), 400_000))
        offset = max(0, int(offset))
        chunk = text[offset : offset + max_chars]
        end = offset + len(chunk)
        meta: dict[str, Any] = {"revision": rev, "size": len(text), "area": area(path)}
        last = self.repo.log(path=path, limit=1)
        if last:
            who = self.team.who(last[0].author_email)
            meta["last_changed"] = last[0].date[:16].replace("T", " ")
            meta["last_changed_iso"] = last[0].date
            meta["last_changed_by"] = who.name if who else last[0].author_name
        owner = self.page_owner(path)
        if owner:
            meta["owner"] = owner.name
        if end < len(text):
            meta["next_offset"] = end
            meta["note"] = (
                f"Showing characters {offset:,} to {end:,} of {len(text):,}. "
                f"Call fetch again with offset={end} for the rest."
            )
        replies = discussion_path(path)
        if not path.startswith("discussion/") and self.repo.exists(replies):
            meta["replies"] = replies
        if not path.startswith("discussion/") and self.repo.exists(comments_path(path)):
            if restricted:
                visible = self.filter_meeting_comments_for_mentor(path, self.comments.threads(path))
                open_comments = sum(1 for t in visible if t.get("status") == "open")
            else:
                open_comments = self.comments.open_count(path)
            meta["comments"] = comments_path(path)
            meta["open_comments"] = open_comments
            if open_comments:
                meta["comments_note"] = (
                    f"{open_comments} open comment(s) on passages of this page. See them with list_comments."
                    if restricted
                    else f"{open_comments} open comment(s) or suggestion(s) on passages of this page. See them with list_comments."
                )
        return {"id": path, "title": title_of(path, text), "text": chunk, "url": self.url(path), "metadata": meta}

    def list_pages(self, folder: str = "", *, member: Member | None = None) -> dict[str, Any]:
        folder = normalize_path(folder) if folder.strip(" /.") else ""
        prefix = f"{folder}/" if folder else ""
        files = [p for p in self.repo.tracked_files() if p.startswith(prefix)]
        files = [p for p in files if not any(part.startswith(".") for part in p.split("/"))]
        restricted = bool(member is not None and member.restricted_mentor)
        if restricted:
            files = [p for p in files if self.mentor_can_read(p)]
            if folder and not files:
                if folder in ("meetings", "interviews", "mentor-materials", "papers"):
                    return {"folder": folder, "folders": [], "pages": []}
                raise RuleError(
                    "Mentors can only browse main papers, mentor materials, shared meeting summaries, and interviews."
                )
        elif folder and not files:
            raise RuleError(f"There's no folder {folder}.")
        folders: dict[str, int] = {}
        pages = []
        for path in files:
            rest = path[len(prefix) :]
            if "/" in rest:
                name = rest.split("/", 1)[0]
                folders[name] = folders.get(name, 0) + 1
            else:
                if restricted and path.startswith("meetings/"):
                    size = len(mentor_meeting_text(self.repo.read(path) or "").encode("utf-8"))
                else:
                    size = (self.repo.path / path).stat().st_size
                pages.append({"path": path, "size": size, "url": self.url(path)})
        return {
            "folder": folder or "/",
            "folders": [{"path": prefix + name, "pages": n} for name, n in sorted(folders.items())],
            "pages": sorted(pages, key=lambda p: p["path"]),
        }

    def search(self, query: str, limit: int = 8, *, member: Member | None = None) -> list[dict[str, Any]]:
        if not (query or "").strip():
            raise RuleError("Give some words to search for.")
        limit = max(1, min(int(limit), 25))
        self._refresh_index()
        restricted = bool(member is not None and member.restricted_mentor)
        if not restricted:
            with self._index_lock:
                hits = self.index.search(query, limit=limit)
            return [
                {"id": h.path, "title": h.title, "url": self.url(h.path), "snippet": re.sub(r"\*\*|__|`", "", h.snippet), "line": h.line}
                for h in hits
            ]
        with self._index_lock:
            raw_hits = self.index.search(query, limit=max(200, limit * 10))
        phrases, words = parse_query(query)
        terms = [[p] for p in phrases] + [variants(w) for w in words]
        if not terms:
            return []
        results: list[dict[str, Any]] = []
        for h in raw_hits:
            if not self.mentor_can_read(h.path):
                continue
            if h.path.startswith("meetings/"):
                safe = mentor_meeting_search_text(self.repo.read(h.path) or "")
                norm_safe = normalize(safe)
                if not all(any(f in norm_safe for f in forms) for forms in terms):
                    continue
                matched_forms = [f for forms in terms for f in forms if f in norm_safe]
                body_only = "\n".join(safe.splitlines()[1:]) if safe.startswith("# ") else safe
                norm_body = normalize(body_only)
                body_forms = [f for f in matched_forms if f in norm_body]
                if body_forms:
                    snippet, body_line = _snippet(body_only, body_forms)
                    line_no = body_line + (1 if safe.startswith("# ") else 0)
                else:
                    snippet, line_no = _snippet(safe, matched_forms)
                results.append(
                    {
                        "id": h.path,
                        "title": title_of(h.path, safe),
                        "url": self.url(h.path),
                        "snippet": re.sub(r"\*\*|__|`", "", snippet),
                        "line": line_no,
                    }
                )
            else:
                results.append(
                    {
                        "id": h.path,
                        "title": h.title,
                        "url": self.url(h.path),
                        "snippet": re.sub(r"\*\*|__|`", "", h.snippet),
                        "line": h.line,
                    }
                )
            if len(results) >= limit:
                break
        return results

    def history(self, path: str, limit: int = 10) -> list[dict[str, Any]]:
        path = normalize_path(path)
        commits = self.repo.log(path=path, limit=max(1, min(int(limit), 50)))
        if not commits:
            raise RuleError(f"There's no history for {path}.")
        return [commit_summary(c, self.team) for c in commits]

    def whats_new(self, since: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        since = (since or "").strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
            commits = self.repo.log(since_date=since, limit=limit)
        elif since:
            commits = self.repo.log(since_commit=since, limit=limit)
        else:
            commits = self.repo.log(limit=limit)
        return [commit_summary(c, self.team) for c in commits]

    def open_action_items(self, slug: str | None = None) -> list[str]:
        """Open tasks from the Tasks board, as lines of the action items page. With slug: that person's."""
        return [self.tasks._line(t) for t in self.tasks.open_tasks(slug)]

    def recent_decisions(self, limit: int = 5) -> list[str]:
        text = self.repo.read(memory.DECISIONS_PAGE) or ""
        return [line for line in memory.agreed_lines(text) if line.startswith("- **")][:limit]

    def briefing(self, member: Member, last_seen: str | None) -> dict[str, Any]:
        """Everything brief_me reports, apart from updating the person's 'last seen' mark."""
        head = self.repo.head()
        if member.restricted_mentor:
            cfg = self.workspace_config()
            allowed_papers = self.main_paper_paths()
            starred_order = self.get_settings().get("starred_papers", [])
            configured_order = [p["path"] for p in cfg["papers"]] + [g["path"] for g in cfg["interview_guides"]]
            seen_papers: set[str] = set()
            ordered: list[str] = []
            for p in [*starred_order, *configured_order, *sorted(allowed_papers)]:
                if p in allowed_papers and p not in seen_papers:
                    seen_papers.add(p)
                    ordered.append(p)
            main_papers = [
                {"path": p, "title": title_of(p, self.repo.read(p) or "")}
                for p in ordered
                if self.repo.exists(p)
            ]
            allowed_by_page: dict[str, set[str]] = {}
            visible_open: list[tuple[str, dict[str, Any]]] = []
            for p, t in self.comments.all_threads():
                if t.get("status") != "open" or t.get("kind") == "suggestion" or not self.mentor_can_read(p):
                    continue
                if p.startswith("meetings/"):
                    if p not in allowed_by_page:
                        kept = self.filter_meeting_comments_for_mentor(p, self.comments.threads(p))
                        allowed_by_page[p] = {x["id"] for x in kept}
                    if t["id"] not in allowed_by_page[p]:
                        continue
                visible_open.append((p, t))
            return {
                "head": head,
                "first_time": not last_seen,
                "role": "mentor",
                "main_papers": main_papers,
                "mentor_materials": [
                    {"path": m["path"], "title": m["title"], "summary": m["summary"]}
                    for m in self.mentor_materials()[:12]
                ],
                "shared_meetings": self.meetings(member=member)[:10],
                "interviews_total": len(self.interviews.items()),
                "connections_total": len(self.connections.items()),
                "open_comments": [
                    {
                        "page": p,
                        "id": t["id"],
                        "kind": t["kind"],
                        "by": t["by"],
                        "says": one_line(t.get("text") or "")[:160] or "(no text)",
                    }
                    for p, t in visible_open[:12]
                ],
                "open_comments_total": len(visible_open),
                "your_folder": None,
            }

        commits = self.repo.log(since_commit=last_seen, limit=40) if last_seen else self.repo.log(limit=10)
        by_others = [c for c in commits if c.author_email.lower() not in member.emails]
        replies = []
        for c in by_others:
            for f in c.files:
                if f.startswith("discussion/") and f != "discussion/README.md":
                    comments = is_comments_file(f)
                    target = self.comments_target(f) if comments else f[len("discussion/") :]
                    owner = self.page_owner(target) if target else None
                    if owner and owner.slug == member.slug:
                        what = {"comments": f, "what": c.subject} if comments else {"replies_page": f}
                        replies.append({"page": target, **what, "by": c.author_name, "date": c.date[:10]})
        open_threads = [(p, t) for p, t in self.comments.all_threads() if t.get("status") == "open"]
        items = self.open_action_items()
        return {
            "head": head,
            "first_time": not last_seen,
            "changes_by_others": [commit_summary(c, self.team) for c in by_others[:20]],
            "replies_to_your_pages": replies,
            "your_open_action_items": self.open_action_items(member.slug),
            "open_action_items": items[:15],
            "recent_decisions": self.recent_decisions(),
            "open_comments": [
                {
                    "page": p,
                    "id": t["id"],
                    "kind": t["kind"],
                    "by": t["by"],
                    "says": one_line(t.get("text") or "")[:160] or "(a suggested edit, no reason given)",
                }
                for p, t in open_threads[:12]
            ],
            "open_comments_total": len(open_threads),
            "your_folder": f"people/{member.slug}/",
            "meeting_summary_mode": self.get_settings()["meeting_summary_mode"],
        }

    # -- overviews for the website ----------------------------------------------------------

    def last_changes(self, limit: int = 400) -> dict[str, Commit]:
        """The latest commit for every page touched in the last `limit` commits."""
        latest: dict[str, Commit] = {}
        for c in self.repo.log(limit=limit):
            for f in c.files:
                latest.setdefault(f, c)
        return latest

    def display_name(self, c: Commit | None) -> str:
        if c is None:
            return ""
        member = self.team.who(c.author_email)
        return member.name if member else c.author_name

    def page_card(self, path: str, changes: dict[str, Commit]) -> dict[str, Any]:
        """A page for the website's lists. The summary skips a dated status note at the top."""
        text = self.repo.read(path) or ""
        c = changes.get(path)
        layout = split_page(text) if path.endswith(".md") else None
        return {
            "path": path,
            "title": title_of(path, text),
            "summary": summary_of(layout.lead or layout.body) if layout else summary_of(text),
            "words": len(text.split()),
            "size": len(text.encode("utf-8")),
            "when": c.date if c else None,
            "by": self.display_name(c),
        }

    def documents(self) -> list[dict[str, Any]]:
        """The team's shared papers: top-level markdown pages and papers/ documents."""
        changes = self.last_changes()
        starred = set(self.get_settings().get("starred_papers", []))
        top_level = [
            p for p in self.repo.tracked_files()
            if "/" not in p and p.endswith(".md") and p not in ("BRAIN.md", "CLAUDE.md", "README.md")
        ]
        paths = list(dict.fromkeys([*self.folder_paper_paths(), *top_level]))
        cards = [self.page_card(p, changes) for p in paths]
        cards.sort(key=lambda d: d["when"] or "", reverse=True)
        cards.sort(key=lambda d: d["path"] in starred, reverse=True)
        return cards

    def mentor_materials(self) -> list[dict[str, Any]]:
        """Briefs, notes, and files shared specifically with mentors, newest first."""
        changes = self.last_changes()
        paths = [
            p
            for p in self.repo.tracked_files()
            if p.startswith("mentor-materials/")
            and p.endswith((".md", ".txt"))
            and p != "mentor-materials/README.md"
            and not any(part.startswith(".") for part in p.split("/"))
        ]
        cards = [self.page_card(p, changes) for p in paths]
        cards.sort(key=lambda d: d["title"].lower())
        cards.sort(key=lambda d: d["when"] or "", reverse=True)
        return cards

    def meetings(self, *, member: Member | None = None) -> list[dict[str, Any]]:
        restricted = bool(member is not None and member.restricted_mentor)
        out = []
        for path in self.repo.tracked_files():
            if not path.startswith("meetings/") or not path.endswith(".md") or path == "meetings/README.md":
                continue
            text = self.repo.read(path) or ""
            meta = meeting_meta(text)
            _, section_list = split_meeting_sections(text)
            sections: dict[str, str] = {}
            for heading, body in section_list:
                key = heading.strip().lower()
                if key not in sections and body.strip():
                    sections[key] = body.strip()
            mentor_visible = is_meeting_text_visible_to_mentors(text)
            has_mentor_summary = "mentor summary" in sections
            has_summary = "summary" in sections
            if restricted and not mentor_visible:
                continue
            source = mentor_meeting_text(text) if restricted else text
            body = re.split(r"^## .+$", source, maxsplit=1, flags=re.M)
            body_text = body[1] if len(body) > 1 else source
            name_date = re.match(r"meetings/(\d{4}-\d{2}-\d{2})", path)
            out.append(
                {
                    "path": path,
                    "title": title_of(path, text),
                    "date": meta.get("Date") or (name_date.group(1) if name_date else ""),
                    "kind": (meta.get("Kind") or "transcript").strip(),
                    "added_by": re.sub(r"\s*\(.*\)$", "", meta.get("Added by", "")).strip(),
                    "excerpt": summary_of(body_text, 260),
                    "words": len(body_text.split()),
                    "mentor_visible": mentor_visible,
                    "has_mentor_summary": has_mentor_summary,
                    "has_summary": has_summary,
                }
            )
        return sorted(out, key=lambda m: (m["date"], m["path"]), reverse=True)

    def memory_overview(self) -> list[dict[str, Any]]:
        pages = [
            ("decisions", "Decisions", "flag", "green", "What the team agreed, who decided and where."),
            ("action-items", "Action items", "check-circle", "amber", "Tasks with an owner and a date."),
            ("open-questions", "Open questions", "help", "blue", "What the team hasn't settled yet."),
            ("team", "Team", "users", "violet", "Who's who, and who works on what."),
        ]
        out = []
        for slug, title, icon_name, colour, about in pages:
            path = f"memory/{slug}.md"
            text = self.repo.read(path) or ""
            items = []
            for line in memory.agreed_lines(text):
                if line.startswith(("- [ ]", "- [x]")):
                    items.append({"done": line.startswith("- [x]"), "text": line[6:].strip()})
                else:
                    items.append({"done": None, "text": line[2:].strip()})
            out.append(
                {
                    "slug": slug,
                    "path": path,
                    "title": title,
                    "icon": icon_name,
                    "colour": colour,
                    "about": about,
                    "items": items,
                    "open": sum(1 for i in items if i["done"] is False),
                    "entries": log_entries(text)[:6],
                }
            )
        return out

    def people_overview(self) -> list[dict[str, Any]]:
        commits = self.repo.log(limit=400)
        files = self.repo.tracked_files()
        out = []
        for m in self.team.members:
            if m.mentor:
                out.append({"name": m.name, "slug": m.slug, "admin": False, "mentor": True, "pages": 0, "working_on": "",
                            "changes": 0, "last_active": None})
                continue
            readme = self.repo.read(f"people/{m.slug}/README.md") or ""
            working = re.search(r"^## What I'm working on\n(.*?)(?=^## |^---|\Z)", readme, flags=re.M | re.S)
            working_text = summary_of(working.group(1), 200) if working else ""
            if working_text.lower().startswith("nothing written here yet"):
                working_text = ""
            mine = [c for c in commits if c.author_email.lower() in m.emails]
            out.append(
                {
                    "name": m.name,
                    "slug": m.slug,
                    "admin": m.admin,
                    "mentor": False,
                    "pages": sum(1 for f in files if f.startswith(f"people/{m.slug}/")),
                    "working_on": working_text,
                    "changes": len(mine),
                    "last_active": mine[0].date if mine else None,
                }
            )
        return out

    def nav_counts(self, member: Member) -> dict[str, int]:
        """Lightweight nav badge counts without scanning every comment file or decision."""
        files = self.repo.tracked_files()
        mentor_materials = sum(
            1
            for f in files
            if f.startswith("mentor-materials/")
            and f.endswith((".md", ".txt"))
            and f != "mentor-materials/README.md"
            and not any(part.startswith(".") for part in f.split("/"))
        )
        if member.restricted_mentor:
            return {
                "meetings": len(self.meetings(member=member)),
                "mentor_materials": mentor_materials,
                "my_tasks": 0,
            }
        meetings = sum(
            1
            for f in files
            if f.startswith("meetings/") and f.endswith(".md") and f != "meetings/README.md"
        )
        my_tasks = len(self.tasks.open_tasks(member.slug))
        return {
            "meetings": meetings,
            "mentor_materials": mentor_materials,
            "my_tasks": my_tasks,
        }

    def stats(self) -> dict[str, int]:
        files = self.repo.tracked_files()
        pages = [
            f for f in files
            if f.endswith((".md", ".txt")) and not f.endswith("README.md") and not f.startswith("discussion/")
        ]
        return {
            "pages": len(pages),
            "meetings": sum(1 for f in files if f.startswith("meetings/") and f != "meetings/README.md"),
            "open_items": len(self.open_action_items()),
            "decisions": len(self.recent_decisions(limit=1000)),
            "discussions": sum(1 for f in files if f.startswith("discussion/") and f.endswith(".md") and f != "discussion/README.md"),
            "open_comments": self.comments.open_count(),
        }

    def comments_target(self, comments_file: str) -> str | None:
        """The page a discussion/<page>.comments.json file is about."""
        try:
            return json.loads(self.repo.read(comments_file) or "{}").get("page")
        except ValueError:
            return None

    def replies_thread(self, path: str) -> list[dict[str, str]]:
        """A page's replies, oldest first: date, signer and the markdown body."""
        text = self.repo.read(discussion_path(path)) or ""
        out = []
        for block in re.split(r"^## ", text, flags=re.M)[1:]:
            head, _, body = block.partition("\n")
            day, _, signer = head.partition(" · ")
            out.append({"date": day.strip(), "signer": signer.strip(), "body": body.strip()})
        return out

    # -- writing ----------------------------------------------------------------------------

    def ensure_person_folder(self, actor: Actor) -> None:
        member = actor.member
        if member.restricted_mentor:  # a restricted mentor isn't one of the team, so has no folder in people/
            return
        path = f"people/{member.slug}/README.md"
        if self.repo.exists(path):
            return
        content = (
            f"# {member.name}\n\n## What I'm working on\n\n_Nothing written here yet._\n\n---\n\n"
            f"Only {member.name}'s own AIs can change this folder. To comment, use `reply`.\n"
        )
        try:
            self.repo.apply(
                {path: content},
                author=member,
                message=f"Create people/{member.slug}/ for {member.name}\n\nCreated when {member.name} first signed in to the brain.",
                expected={path: "new"},
            )
        except ConflictError:
            pass

    def write(self, actor: Actor, path: str, content: str, note: str, base_revision: str | None = None) -> dict[str, Any]:
        path = normalize_path(path)
        check_write(path, actor.member, self.team, how="write")
        check_size(content)
        if not content.endswith("\n"):
            content += "\n"
        exists = self.repo.exists(path)
        if exists and not base_revision:
            raise RuleError(
                f"{path} already exists. Read it with fetch and pass its revision as base_revision "
                "to replace it, or use edit_page to change one passage."
            )
        existing = self.repo.read(path) if exists else None
        self.check_meeting_edit_permission(actor.member, path, existing, content)
        commit = self.repo.apply(
            {path: content},
            author=actor.member,
            message=self._message(f"{'Update' if exists else 'Add'} {path}", note, actor),
            expected={path: base_revision if exists else "new"},
        )
        return self._saved(path, commit)

    def edit(
        self,
        actor: Actor,
        path: str,
        old_text: str,
        new_text: str,
        note: str,
        base_revision: str | None = None,
        decided_by: str | None = None,
        where: str | None = None,
    ) -> dict[str, Any]:
        path = normalize_path(path)
        check_write(path, actor.member, self.team, how="edit")
        if path == TASKS_PAGE:
            raise RuleError(
                "Action items live on the Tasks board now, and this page is written from it. "
                "Use add_task or update_task. To add to the page's log, use append_memory."
            )
        text, rev = self.repo.read_with_revision(path)
        if text is None:
            raise RuleError(f"There's no page at {path}. To create one, use write_page.")
        if base_revision and base_revision != rev:
            raise ConflictError(f"{path} changed since you read it (now revision {rev}). Read it again.")
        if not old_text:
            raise RuleError("old_text is empty. Give the exact passage to replace.")
        count = text.count(old_text)
        if count == 0:
            raise RuleError("old_text isn't in the page. Fetch the page again and copy the passage exactly.")
        if count > 1:
            raise RuleError(f"old_text appears {count} times. Include more surrounding text so it matches once.")
        new_page = text.replace(old_text, new_text, 1)
        self.check_meeting_edit_permission(actor.member, path, text, new_page)
        if area(path) == "memory":
            memory.check_agreed_edit(text, old_text, new_text)
            if not (decided_by or "").strip() or not (where or "").strip():
                raise RuleError(
                    "To change the agreed part of a memory page, say who decided (decided_by) "
                    "and where (where): a meeting and its date, or a written agreement."
                )
            entry = (
                f"Changed the agreed part: {one_line(note) or 'no note given'}. "
                f"Decided by {one_line(decided_by)}, {one_line(where)}."
            )
            new_page = memory.append_entry(new_page, memory.format_entry(self.today(), actor.signer, entry))
        check_size(new_page)
        commit = self.repo.apply(
            {path: new_page},
            author=actor.member,
            message=self._message(f"Edit {path}", note, actor),
            expected={path: rev},
        )
        return self._saved(path, commit)

    def _memory_path(self, page: str) -> str:
        page = (page or "").strip()
        if "/" not in page:
            page = f"memory/{page}"
        if not page.endswith(".md"):
            page += ".md"
        path = normalize_path(page)
        if not path.startswith("memory/") or path.count("/") != 1:
            raise RuleError(f"append_memory works on memory pages: {', '.join(MEMORY_PAGES)}.")
        return path

    def append_memory(self, actor: Actor, page: str, entry: str) -> dict[str, Any]:
        if actor.member.restricted_mentor:
            raise RuleError(MENTOR_NO)
        path = self._memory_path(page)
        if not (entry or "").strip():
            raise RuleError("The entry is empty.")

        def build(text: str | None, rev: str | None):
            if text is None:
                raise RuleError(f"There's no memory page {path}. The memory pages are: {', '.join(MEMORY_PAGES)}.")
            line = memory.format_entry(self.today(), actor.signer, entry)
            return memory.append_entry(text, line), rev

        commit = self._append_with_retry(
            path, build, actor=actor, summary=f"Add to {path}", note=one_line(entry)[:200]
        )
        return self._saved(path, commit)

    def record_decision(
        self, actor: Actor, decision: str, decided_by: str, where: str, affects: str | None = None
    ) -> dict[str, Any]:
        if actor.member.restricted_mentor:
            raise RuleError(MENTOR_NO)
        decision, decided_by, where = one_line(decision), one_line(decided_by), one_line(where)
        if not decision or not decided_by or not where:
            raise RuleError("A decision needs the decision itself, who decided (decided_by) and where (where).")
        today = self.today()
        line = f"- **{decision}** Decided by {decided_by}, {where}. Recorded {today}."
        if (affects or "").strip():
            line += f" Affects: {one_line(affects)}."
        path = memory.DECISIONS_PAGE

        def build(text: str | None, rev: str | None):
            if text is None:
                raise RuleError(f"{path} is missing.")
            new = memory.add_decision(text, line)
            entry = memory.format_entry(today, actor.signer, f"Recorded a decision: {decision} Decided by {decided_by}, {where}.")
            return memory.append_entry(new, entry), rev

        commit = self._append_with_retry(path, build, actor=actor, summary="Record a decision", note=decision)
        return self._saved(
            path,
            commit,
            reminder="Carry this decision into every document it affects, such as your main papers. A person does that, not the brain.",
        )

    def reply(self, actor: Actor, path: str, text: str) -> dict[str, Any]:
        target = normalize_path(path)
        if target.startswith("discussion/"):
            target = target[len("discussion/") :]
        if actor.member.restricted_mentor and not self.mentor_can_read(target):
            raise RuleError(
                "Mentors can only reply to main papers, mentor materials, shared meeting summaries, and interviews."
            )
        if not self.repo.exists(target):
            raise RuleError(f"There's no page at {target}.")
        if not (text or "").strip():
            raise RuleError("The reply is empty.")
        dpath = discussion_path(target)
        today = self.today()

        def build(existing: str | None, rev: str | None):
            if existing is None:
                link = posixpath.relpath(target, posixpath.dirname(dpath))
                existing = (
                    f"# Replies to {target}\n\nSigned, dated replies to [{target}]({link}). "
                    "They never change the page itself.\n"
                )
                rev = "new"
            return existing.rstrip("\n") + f"\n\n## {today} · {actor.signer}\n\n{text.strip()}\n", rev

        commit = self._append_with_retry(dpath, build, actor=actor, summary=f"Reply to {target}", note=one_line(text)[:200])
        owner = self.page_owner(target)
        return self._saved(
            dpath,
            commit,
            page=target,
            page_owner=owner.name if owner else None,
            note="The page's owner sees new replies in brief_me.",
        )

    def add_meeting(
        self,
        actor: Actor,
        title: str,
        text: str,
        date: str | None = None,
        kind: str = "transcript",
        summary: str | None = None,
        mentor_summary: str | None = None,
        mentor_visible: bool = False,
    ) -> dict[str, Any]:
        """A meeting page: its summary on top (what the website opens on), then the transcript or notes,
        which the website folds away until someone opens them."""
        if actor.member.restricted_mentor:
            raise RuleError(MENTOR_NO)
        title = one_line(title)
        if not title:
            raise RuleError("Give the meeting a short title.")
        if not (text or "").strip():
            raise RuleError("The transcript or notes are empty.")
        kind = (kind or "transcript").strip().lower()
        if kind not in ("transcript", "notes"):
            raise RuleError('kind must be "transcript" or "notes".')
        day = (date or "").strip() or self.today()
        try:
            Date.fromisoformat(day)
        except ValueError as exc:
            raise RuleError("date must look like 2026-11-07.") from exc
        base = f"meetings/{day}-{slugify(title)}"
        path, n = f"{base}.md", 2
        while self.repo.exists(path):
            path, n = f"{base}-{n}.md", n + 1
        meta_lines = [f"- Date: {day}", f"- Added by: {actor.signer}", f"- Kind: {kind}"]
        if mentor_visible and actor.member.admin:
            meta_lines.append("- Mentors: visible")
        content = (
            f"# {title}\n\n"
            + "\n".join(meta_lines)
            + "\n\n"
            "> No speaker labels. Never guess who said what. Name a person only when the words themselves do.\n\n"
            + (f"## Summary\n\n{nest_headings(summary)}\n\n" if (summary or "").strip() else "")
            + (f"## Mentor summary\n\n{nest_headings(mentor_summary)}\n\n" if (mentor_summary or "").strip() else "")
            + f"## {'Transcript' if kind == 'transcript' else 'Notes'}\n\n{text.strip()}\n"
        )
        check_size(content)
        commit = self.repo.apply(
            {path: content},
            author=actor.member,
            message=self._message(f"Add meeting {kind}: {title}", f"Meeting of {day}.", actor),
            expected={path: "new"},
        )
        return self._saved(
            path,
            commit,
            next=(
                "Now carry the meeting into the brain. Tasks: add each task it agreed with add_task "
                f"(where: this meeting, {path}), and tick off or update tasks it finished or changed with "
                "update_task (list_tasks shows them). Pages: if it changes what a page says, suggest the change "
                f"with suggest_edit and based_on={path}. Decisions: record them with record_decision. "
                "Never guess who said what: give a task to someone only when the meeting names them."
            ),
        )

    def add_paper(
        self,
        actor: Actor,
        title: str,
        content: str,
        note: str = "",
    ) -> dict[str, Any]:
        """Save a new shared paper into papers/."""
        if actor.member.restricted_mentor:
            raise RuleError(MENTOR_NO)
        title = one_line(title)
        if not title:
            raise RuleError("Give the paper a short title.")
        body = (content or "").replace("\r\n", "\n").strip()
        if not body:
            raise RuleError("Write or upload the paper content first.")
        slug = slugify(title, fallback="paper")
        if slug == "readme":
            slug = "readme-paper"
        base = f"papers/{slug}"
        path, n = f"{base}.md", 2
        while self.repo.exists(path):
            path, n = f"{base}-{n}.md", n + 1
        text = body if body.startswith("# ") else f"# {title}\n\n{body}"
        if not text.endswith("\n"):
            text += "\n"
        check_size(text)
        commit = self.repo.apply(
            {path: text},
            author=actor.member,
            message=self._message(
                f"Add paper: {title}",
                (note or "").strip() or f"Added main paper: {title}.",
                actor,
            ),
            expected={path: "new"},
        )
        return self._saved(path, commit)

    def add_mentor_material(
        self,
        actor: Actor,
        title: str,
        content: str,
        note: str = "",
    ) -> dict[str, Any]:
        """Save a brief, note, or uploaded text file into mentor-materials/ for mentors."""
        if actor.member.restricted_mentor:
            raise RuleError(MENTOR_NO)
        title = one_line(title)
        if not title:
            raise RuleError("Give the material a short title.")
        body = (content or "").replace("\r\n", "\n").strip()
        if not body:
            raise RuleError("Write or upload the content first.")
        slug = slugify(title, fallback="material")
        if slug == "readme":
            slug = "readme-material"
        base = f"mentor-materials/{slug}"
        path, n = f"{base}.md", 2
        while self.repo.exists(path):
            path, n = f"{base}-{n}.md", n + 1
        text = body if body.startswith("# ") else f"# {title}\n\n{body}"
        if not text.endswith("\n"):
            text += "\n"
        check_size(text)
        commit = self.repo.apply(
            {path: text},
            author=actor.member,
            message=self._message(
                f"Add mentor material: {title}",
                (note or "").strip() or f"Shared with mentors: {title}.",
                actor,
            ),
            expected={path: "new"},
        )
        return self._saved(path, commit)
