"""Who can change what in the brain. The same rules guard the AI tools and the website.

The rules come from BRAIN.md in the brain repo:
- people/<slug>/ belongs to one teammate. Only they can change it.
- memory/ pages keep an agreed part on top and an append-only log below <!-- timeline -->.
- discussion/ only grows through replies.
- A few files are never changed through the brain (the workspace config, the rules, web/, data/).
- Shared project documents are edited directly only by the admin; teammates comment or suggest edits (applied once enough teammates agree).
"""

from __future__ import annotations

import re

from .config import Member, Team

SETTINGS_FILE = "memory/brain-settings.json"
BRAIN_CONFIG_FILE = "brain.config.json"
PROTECTED_FILES = frozenset(
    {
        "BRAIN.md",
        "CLAUDE.md",
        ".gitignore",
        "people/README.md",
        "meetings/README.md",
        "mentor-materials/README.md",
        "papers/README.md",
        "discussion/README.md",
        SETTINGS_FILE,
        BRAIN_CONFIG_FILE,
    }
)
PROTECTED_PREFIXES = ("web/", "data/")
MAIN_PAPER_PATHS = frozenset(
    {
        "thesis.md",
        "strategy.md",
        "hypotheses.md",
        "evidence-log.md",
        "interview-methods.md",
    }
)
WRITABLE_SUFFIXES = (".md", ".txt")
MAX_PAGE_CHARS = 400_000


MENTOR_NO = "Mentors read the brain and comment; changes and decisions are for the team."


class RuleError(Exception):
    """A change the brain's rules don't allow. The message is shown to the person and their AI."""


class ConflictError(Exception):
    """The page changed since it was read, or two changes collided."""


def normalize_path(path: str) -> str:
    """Turn what an AI or a person typed into a clean repo path, or refuse it."""
    p = (path or "").strip().replace("\\", "/")
    p = re.sub(r"^https?://[^/]+/(page|browse)/", "", p)
    p = p.lstrip("/")
    while p.startswith("./"):
        p = p[2:]
    p = p.rstrip("/")
    if not p:
        raise RuleError("Give a page path, such as thesis.md.")
    if "\x00" in p or len(p) > 300:
        raise RuleError(f"Not a valid page path: {path!r}")
    parts = p.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise RuleError(f"Not a valid page path: {path!r}")
    if any(part.startswith(".") for part in parts):
        raise RuleError(f"Hidden files aren't part of the brain: {path!r}")
    return "/".join(parts)


def area(path: str) -> str:
    """Which part of the brain a normalized path is in."""
    if path in PROTECTED_FILES or path.startswith(PROTECTED_PREFIXES):
        return "protected"
    top = path.split("/", 1)[0]
    if top == "people":
        return "people" if path.count("/") >= 2 else "doc"
    if top in ("memory", "discussion", "meetings", "mentor-materials", "papers") and "/" in path:
        return top
    return "doc"


def folder_owner(path: str) -> str | None:
    """The slug of the teammate whose folder holds this path, if any."""
    m = re.match(r"people/([^/]+)/", path)
    return m.group(1) if m else None


def check_write(path: str, member: Member, team: Team, *, how: str) -> None:
    """Raise RuleError unless `member` may change `path` this way.

    how: "write" (create or replace a page), "edit" (direct passage edit), or "accept" (apply a suggestion).
    The memory, discussion and meeting tools check their own areas.
    """
    if getattr(member, "restricted_mentor", getattr(member, "mentor", False)):
        raise RuleError(MENTOR_NO)
    kind = area(path)
    if kind == "protected":
        raise RuleError(
            f"Nobody can change {path} through the brain. Only the admin updates it directly in the repository."
        )
    if not path.endswith(WRITABLE_SUFFIXES):
        raise RuleError("The brain only writes .md and .txt pages.")
    if kind == "discussion":
        raise RuleError("Pages in discussion/ only grow through reply.")
    if kind == "memory" and how == "write":
        raise RuleError(
            "Memory pages can't be rewritten. Use append_memory to add to the log, "
            "or edit_page with decided_by and where to change the agreed part."
        )
    if path.startswith("people/") and kind != "people":
        raise RuleError("Write inside your own folder: people/<your folder>/.")
    if kind == "people":
        owner = folder_owner(path)
        if owner != member.slug:
            owner_member = team.by_slug(owner)
            who = owner_member.name if owner_member else "its owner"
            raise RuleError(
                f"Only {who} can change people/{owner}/, through their own AI. "
                "To comment, use reply."
            )
    if kind == "doc" and how in ("write", "edit") and not member.admin:
        admins = " or ".join(m.name for m in team.members if m.admin) or "the admin"
        raise RuleError(
            f"Only {admins} can edit shared documents like {path} directly. "
            f"Use comment to comment on a passage, suggest_edit to propose a change "
            f"(it goes in once 3 teammates agree, or when {admins} accepts it), "
            f"or write your own pages in people/{member.slug}/."
        )


def check_size(text: str) -> None:
    if len(text) > MAX_PAGE_CHARS:
        raise RuleError(
            f"That's {len(text):,} characters; a page can hold up to {MAX_PAGE_CHARS:,}. Split it."
        )
