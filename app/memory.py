"""Memory pages: an agreed part on top and a signed, append-only log below <!-- timeline -->."""

from __future__ import annotations

from .rules import RuleError

TIMELINE = "<!-- timeline -->"
DECISIONS_PAGE = "memory/decisions.md"
DECISIONS_ANCHOR = "<!-- decisions: newest first -->"
DECISIONS_PLACEHOLDER = "_No decisions recorded in the brain yet._"


def split(text: str) -> tuple[str, str]:
    """Split a memory page into (agreed part, log part). The log part starts with the marker."""
    i = text.find(TIMELINE)
    if i < 0:
        raise RuleError(f"This memory page has no log line ({TIMELINE}).")
    return text[:i], text[i:]


def format_entry(day: str, signer: str, text: str) -> str:
    """One log entry: '- 2026-11-07 · Alex Chen (Claude): text', continuation lines indented."""
    lines = [line.rstrip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        raise RuleError("The entry is empty.")
    entry = f"- {day} · {signer}: {lines[0]}"
    for line in lines[1:]:
        entry += "\n  " + line.lstrip()
    return entry


def append_entry(text: str, entry: str) -> str:
    """Add an entry at the end of the log."""
    split(text)  # must be a memory page
    body = text.rstrip("\n")
    last = body.splitlines()[-1] if body else ""
    separator = "\n" if last.startswith(("- ", "  ")) else "\n\n"
    return f"{body}{separator}{entry}\n"


def check_agreed_edit(text: str, old: str, new: str) -> None:
    """An edit to a memory page may only touch the agreed part above the log."""
    top, _ = split(text)
    if TIMELINE in old or TIMELINE in new:
        raise RuleError("The log line can't be moved or removed.")
    start = text.find(old)
    if start < 0 or start + len(old) > len(top):
        raise RuleError(
            "The log below <!-- timeline --> only grows. Use append_memory to add to it."
        )


def add_decision(text: str, line: str) -> str:
    """Put a decision at the top of the agreed list (newest first)."""
    top, bottom = split(text)
    if DECISIONS_ANCHOR not in top:
        raise RuleError(f"{DECISIONS_PAGE} has lost its list marker ({DECISIONS_ANCHOR}).")
    top = top.replace(DECISIONS_PLACEHOLDER + "\n", "", 1)
    top = top.replace(DECISIONS_ANCHOR + "\n", f"{DECISIONS_ANCHOR}\n{line}\n", 1)
    return top + bottom


def agreed_lines(text: str) -> list[str]:
    """The bullet lines of the agreed part, for briefings."""
    try:
        top, _ = split(text)
    except RuleError:
        return []
    return [line for line in top.splitlines() if line.startswith(("- [ ]", "- [x]", "- **"))]
