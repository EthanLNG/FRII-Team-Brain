"""The team's tasks: a small board, in the spirit of Trello and Linear.

- Tasks live in memory/action-items.json. The brain also writes them, as a readable list, into the
  agreed part of memory/action-items.md, and adds a signed line to that page's log for every change.
  AIs and search read the page as before, and the log keeps who changed what.
- A task has a title, notes, a status (to do, in progress, done or canceled), who it's for (named
  teammates, or everyone, which takes in anyone who joins later), a due date, where it was agreed,
  comments and its own activity.
- A task for several people, or for everyone, has a part for each of them: each one ticks off their
  own, and the task is done when everyone has.
- Teammates change tasks on the board. Their AIs use add_task and update_task, when their person asks
  or when the team agreed a task at a meeting.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import date as Date
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable

from . import memory
from .rules import MENTOR_NO, ConflictError, RuleError, check_size

if TYPE_CHECKING:
    from .brain import Actor, Brain
    from .config import Member, Team

JSON_PATH = "memory/action-items.json"
MD_PATH = "memory/action-items.md"
STATUSES = ("todo", "doing", "done", "canceled")
STATUS_NAMES = {"todo": "To do", "doing": "In progress", "done": "Done", "canceled": "Canceled"}
EVERYONE = "everyone"
START = "<!-- tasks: the brain writes this list from the Tasks board. Change tasks on the board, or with add_task and update_task. -->"
END = "<!-- /tasks -->"
INTRO = (
    "# Action items\n\n"
    "The team's tasks. They live on the Tasks board on the website, where anyone can add one, take one, "
    "move it along and comment on it. Your AI uses `add_task` and `update_task`.\n\n"
    "- Each line: `- [ ] Task — who it's for — due date (where it was agreed)`.\n"
    "- Every change is signed and logged below.\n\n"
)
MAX_TITLE = 200
MAX_NOTES = 20_000
_OLD_LINE = re.compile(r"^- \[( |x)\] (.+)$")


def _clean(text: str | None, what: str, limit: int, required: bool = False) -> str:
    text = (text or "").replace("\r\n", "\n").strip()
    if required and not text:
        raise RuleError(f"The {what} is empty.")
    if len(text) > limit:
        raise RuleError(f"The {what} is {len(text):,} characters; keep it under {limit:,}.")
    return text


def _due(value: str | None) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return Date.fromisoformat(value[:10]).isoformat()
    except ValueError as exc:
        raise RuleError("A due date looks like 2026-11-16.") from exc


class TaskBoard:
    """Every task operation. The AI tools and the website both go through it."""

    def __init__(self, brain: Brain) -> None:
        self.brain = brain
        self.repo = brain.repo

    @property
    def team(self) -> Team:
        return self.brain.team

    # -- people -----------------------------------------------------------------------------

    def now(self) -> str:
        return datetime.now(self.brain.tz).isoformat(timespec="seconds")

    def resolve(self, who: str | list[str] | None) -> list[str]:
        """Turn names, first names, folder names or "everyone" into who a task is for."""
        if who is None:
            return []
        items = who if isinstance(who, list) else re.split(r"[,;]| and ", who)
        out: list[str] = []
        for raw in items:
            name = raw.strip().lstrip("@").strip().lower()
            if not name:
                continue
            if name in ("everyone", "all", "the team", "team", "everybody"):
                return [EVERYONE]
            member = next(
                (
                    m for m in self.team.members
                    if name in (m.slug, m.name.lower(), m.name.split()[0].lower())
                ),
                None,
            )
            if member is None:
                known = ", ".join(m.name.split()[0] for m in self.team.members)
                raise RuleError(f"There's no teammate called {raw.strip()!r}. The team is {known}, or everyone.")
            if member.slug not in out:
                out.append(member.slug)
        return out

    def people_of(self, task: dict[str, Any]) -> list[str]:
        """The teammates a task is for, as folder names. Everyone means the whole team, as it is now."""
        if EVERYONE in task.get("for", []):
            return [m.slug for m in self.team.teammates]
        return [s for s in task.get("for", []) if self.team.by_slug(s)]

    def is_for(self, task: dict[str, Any], slug: str) -> bool:
        return slug in self.people_of(task)

    def visible_to(self, task: dict[str, Any], member: Member | None) -> bool:
        """Restricted mentors don't have access to the Tasks board."""
        if member is not None and getattr(member, "restricted_mentor", member.mentor):
            return False
        return True

    def shared(self, task: dict[str, Any]) -> bool:
        """A task with a part for each person: for everyone, or for more than one teammate."""
        return EVERYONE in task.get("for", []) or len(task.get("for", [])) > 1

    def names(self, slugs: list[str]) -> list[str]:
        out = []
        for s in slugs:
            if s == EVERYONE:
                out.append("Everyone")
            elif (m := self.team.by_slug(s)) is not None:
                out.append(m.name)
        return out

    # -- reading ----------------------------------------------------------------------------

    def load(self) -> tuple[dict[str, Any], str | None]:
        raw, rev = self.repo.read_with_revision(JSON_PATH)
        if raw:
            data = json.loads(raw)
            data.setdefault("tasks", [])
            return data, rev
        return {"about": "The team's tasks. Team Brain keeps this file; change tasks on the Tasks board.", "tasks": self._migrate()}, None

    def _migrate(self) -> list[dict[str, Any]]:
        """Action items written by hand in the old list become tasks the first time the board loads."""
        text = self.repo.read(MD_PATH) or ""
        try:
            top, _ = memory.split(text)
        except RuleError:
            return []
        if START in top:
            return []
        # Ids and times come from the page itself, so they stay the same each time until the board saves.
        last = self.repo.log(path=MD_PATH, limit=1)
        stamp = last[0].date if last else self.now()
        out = []
        for line in top.splitlines():
            m = _OLD_LINE.match(line.strip())
            if not m:
                continue
            parts = [p.strip() for p in m.group(2).split(" — ")]
            title = parts[0]
            owner = parts[1] if len(parts) > 1 else ""
            rest = " — ".join(parts[2:])
            where = re.search(r"\(([^)]*)\)\s*$", rest)
            day = re.search(r"\d{4}-\d{2}-\d{2}", rest)
            try:
                who = self.resolve(owner) if owner else []
                extra = ""
            except RuleError:
                who, extra = [], f"Owner: {owner}"
            out.append(
                {
                    "id": hashlib.sha1(line.strip().encode("utf-8")).hexdigest()[:6], "title": title, "notes": extra, "status": "done" if m.group(1) == "x" else "todo",
                    "for": who, "done_by": [], "due": day.group(0) if day else None, "where": where.group(1) if where else None,
                    "by": "The brain", "slug": "", "via": "the old action items list", "at": stamp, "updated": stamp,
                    "comments": [], "activity": [{"type": "created", "by": "The brain", "slug": "", "via": "the old list", "at": stamp}],
                }
            )
        return out

    def tasks(self) -> list[dict[str, Any]]:
        return self.load()[0]["tasks"]

    def get(self, task_id: str) -> dict[str, Any]:
        return self._find(self.tasks(), task_id)

    def _find(self, tasks: list[dict[str, Any]], task_id: str) -> dict[str, Any]:
        tid = (task_id or "").strip().lstrip("#").lower()
        for t in tasks:
            if t["id"] == tid:
                return t
        raise RuleError(f"There's no task {task_id!r}. Use list_tasks to see them.")

    def _new_id(self, tasks: list[dict[str, Any]]) -> str:
        taken = {t["id"] for t in tasks}
        while True:
            tid = secrets.token_hex(3)
            if tid not in taken and not tid.isdigit():
                return tid

    def open_tasks(self, slug: str | None = None) -> list[dict[str, Any]]:
        tasks = [t for t in self.tasks() if t["status"] in ("todo", "doing")]
        if slug:
            tasks = [t for t in tasks if self.is_for(t, slug) and slug not in t.get("done_by", [])]
        return sorted(tasks, key=lambda t: (t.get("due") or "9999", t.get("at", "")))

    def summary(self, t: dict[str, Any], full: bool = False) -> dict[str, Any]:
        """A task for an AI."""
        people = self.people_of(t)
        out: dict[str, Any] = {
            "id": t["id"],
            "title": t["title"],
            "status": STATUS_NAMES[t["status"]],
            "for": self.names(t.get("for", [])) or ["nobody yet"],
            "due": t.get("due"),
            "where": t.get("where"),
            "added_by": t.get("by"),
            "url": f"{self.brain.settings.base_url}/tasks/{t['id']}",
        }
        if self.shared(t):
            out["parts_done"] = f"{len([s for s in t.get('done_by', []) if s in people])} of {len(people)}"
            out["done_by"] = self.names([s for s in t.get("done_by", []) if s in people])
        if full or t.get("notes"):
            out["notes"] = t.get("notes") or ""
        if t.get("comments"):
            out["comments"] = [{"by": f"{c['by']} ({c['via']})", "at": c["at"], "text": c["text"]} for c in t["comments"][-10:]]
        return out

    def list(self, status: str = "open", mine: bool = False, member: Member | None = None) -> dict[str, Any]:
        status = (status or "open").strip().lower()
        if status not in ("open", "done", "all"):
            raise RuleError('status must be "open", "done" or "all".')
        tasks = self.tasks()
        if status == "open":
            tasks = [t for t in tasks if t["status"] in ("todo", "doing")]
        elif status == "done":
            tasks = [t for t in tasks if t["status"] == "done"]
        if member is not None:
            tasks = [t for t in tasks if self.visible_to(t, member)]
        if mine and member is not None:
            tasks = [t for t in tasks if self.is_for(t, member.slug)]
        tasks = sorted(tasks, key=lambda t: (STATUSES.index(t["status"]), t.get("due") or "9999", t.get("at", "")))
        return {"tasks": [self.summary(t) for t in tasks], "total": len(tasks)}

    # -- writing ----------------------------------------------------------------------------

    def _line(self, t: dict[str, Any]) -> str:
        who = ", ".join(self.names(t.get("for", []))) or "nobody yet"
        line = f"- [{'x' if t['status'] == 'done' else ' '}] {t['title']} — {who}"
        if t.get("due"):
            line += f" — due {t['due']}"
        if t.get("where"):
            line += f" ({t['where']})"
        extras = []
        if t["status"] == "doing":
            extras.append("in progress")
        if self.shared(t) and t["status"] != "done":
            people = self.people_of(t)
            extras.append(f"{len([s for s in t.get('done_by', []) if s in people])} of {len(people)} done")
        extras.append(f"#{t['id']}")
        return line + " · " + " · ".join(extras)

    def _page(self, md_text: str | None, tasks: list[dict[str, Any]]) -> str:
        """memory/action-items.md with its agreed list written from the tasks. The log is kept."""
        if md_text is None:
            md_text = INTRO + f"{memory.TIMELINE}\n\n## Log\n\nThe log only grows. Each entry is signed and dated.\n"
        top, bottom = memory.split(md_text)
        shown = sorted(
            [t for t in tasks if t["status"] != "canceled"],
            key=lambda t: (t["status"] == "done", t.get("due") or "9999", t.get("at", "")),
        )
        block = START + "\n" + ("\n".join(self._line(t) for t in shown) or "_No tasks yet._") + "\n" + END + "\n"
        if START in top and END in top:
            before, _, rest = top.partition(START)
            _, _, after = rest.partition(END + "\n")
            top = before + block + after
        else:
            top = INTRO + block + "\n"
        return top + bottom

    def _commit(
        self,
        build: Callable[[dict[str, Any]], tuple[dict[str, Any], str]],
        *,
        actor: Actor,
        summary: Callable[[], str] | str,
    ) -> tuple[Any, dict[str, Any]]:
        """Change the tasks, rewrite the page's list and add a signed line to its log, in one commit.

        build changes the data in place and returns (the task it changed, what to write in the log).
        A collision is retried on the fresh files.
        """
        for attempt in range(3):
            data, rev = self.load()
            md_text, md_rev = self.repo.read_with_revision(MD_PATH)
            task, entry = build(data)
            text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
            page = memory.append_entry(
                self._page(md_text, data["tasks"]),
                memory.format_entry(self.brain.today(), actor.signer, entry),
            )
            check_size(text)
            check_size(page)
            subject = summary() if callable(summary) else summary
            try:
                commit = self.repo.apply(
                    {JSON_PATH: text, MD_PATH: page},
                    author=actor.member,
                    message=self.brain._message(subject, entry, actor),
                    expected={JSON_PATH: rev or "new", MD_PATH: md_rev or "new"},
                )
                return commit, task
            except ConflictError:
                if attempt == 2:
                    raise
                self.repo.refresh()
        raise AssertionError("unreachable")

    def _person(self, actor: Actor) -> dict[str, str]:
        return {"by": actor.member.name, "slug": actor.member.slug, "via": actor.via, "at": self.now()}

    def add(
        self,
        actor: Actor,
        title: str,
        for_whom: str | list[str] | None = None,
        *,
        due: str | None = None,
        notes: str | None = None,
        where: str | None = None,
        status: str = "todo",
    ) -> dict[str, Any]:
        if getattr(actor.member, "restricted_mentor", actor.member.mentor):
            raise RuleError(MENTOR_NO)
        title = _clean(title, "task", MAX_TITLE, required=True)
        notes = _clean(notes, "notes", MAX_NOTES)
        where = _clean(where, "where it was agreed", 300) or None
        who = self.resolve(for_whom)
        day = _due(due)
        if status not in ("todo", "doing"):
            raise RuleError('A new task is "todo" or "doing".')
        me = self._person(actor)

        def build(data):
            task = {
                "id": self._new_id(data["tasks"]), "title": title, "notes": notes, "status": status, "for": who,
                "done_by": [], "due": day, "where": where, **me, "updated": me["at"], "comments": [],
                "activity": [{"type": "created", **me}],
            }
            data["tasks"].append(task)
            who_text = ", ".join(self.names(who)) or "nobody yet"
            return task, f'Added the task "{title}", for {who_text}' + (f", due {day}" if day else "") + "."

        commit, task = self._commit(build, actor=actor, summary=f"Add a task: {title[:60]}")
        return self._saved(task, commit)

    def _saved(self, task: dict[str, Any], commit, **extra: Any) -> dict[str, Any]:
        return {"task": self.summary(task), "commit": commit.short, **extra}

    def act(
        self,
        actor: Actor,
        task_id: str,
        action: str,
        *,
        title: str | None = None,
        notes: str | None = None,
        for_whom: str | list[str] | None = None,
        due: str | None = None,
        where: str | None = None,
        status: str | None = None,
        text: str | None = None,
    ) -> dict[str, Any]:
        """edit (title, notes, who, due, where), move (status), comment, take, or part (tick off your own part)."""
        if getattr(actor.member, "restricted_mentor", actor.member.mentor):
            raise RuleError(MENTOR_NO)
        action = (action or "").strip().lower()
        if action not in ("edit", "move", "comment", "take", "part"):
            raise RuleError('action must be "edit", "move", "comment", "take" or "part".')
        me = self._person(actor)
        slug = actor.member.slug
        outcome: dict[str, Any] = {}

        def build(data):
            t = self._find(data["tasks"], task_id)
            name = t["title"]
            outcome["title"] = name[:60]
            if action == "comment":
                body = _clean(text, "comment", MAX_NOTES, required=True)
                t["comments"].append({"id": secrets.token_hex(3), **me, "text": body})
                t["updated"] = me["at"]
                return t, f'Commented on the task "{name}": {" ".join(body.split())[:160]}'
            if action == "take":
                if t["status"] in ("done", "canceled"):
                    raise RuleError("This task is closed. Move it back to To do first.")
                if self.is_for(t, slug):
                    raise RuleError("This task is already yours.")
                t["for"] = [s for s in t.get("for", []) if s != EVERYONE] + [slug]
                t["activity"].append({"type": "assigned", **me, "added": [slug]})
                t["updated"] = me["at"]
                return t, f'Took the task "{name}".'
            if action == "part":
                if not self.is_for(t, slug):
                    raise RuleError("This task isn't for you, so you have no part in it to tick off.")
                done = t.setdefault("done_by", [])
                if slug in done:
                    done.remove(slug)
                    t["activity"].append({"type": "part-undone", **me})
                    if t["status"] == "done":
                        t["status"] = "doing"
                    what = "Took back their part of"
                else:
                    done.append(slug)
                    t["activity"].append({"type": "part-done", **me})
                    if t["status"] == "todo":
                        t["status"] = "doing"
                    what = "Did their part of"
                people = self.people_of(t)
                if people and all(s in done for s in people) and t["status"] != "done":
                    t["status"] = "done"
                    t["done_at"] = me["at"]
                    t["activity"].append({"type": "moved", **me, "to": "done", "auto": True})
                    what += " (everyone has done theirs, so it's done)"
                t["updated"] = me["at"]
                outcome["part"] = slug in done
                return t, f'{what} the task "{name}".'
            if action == "move":
                to = (status or "").strip().lower().replace(" ", "")
                to = {"inprogress": "doing", "open": "todo", "cancel": "canceled", "cancelled": "canceled"}.get(to, to)
                if to not in STATUSES:
                    raise RuleError('status must be "todo", "doing", "done" or "canceled".')
                if to == t["status"]:
                    raise RuleError(f"This task is already {STATUS_NAMES[to]}.")
                t["activity"].append({"type": "moved", **me, "from": t["status"], "to": to})
                t["status"] = to
                t["done_at"] = me["at"] if to == "done" else None
                t["updated"] = me["at"]
                return t, f'Moved the task "{name}" to {STATUS_NAMES[to]}.'
            # edit
            changes = []
            if title is not None:
                new_title = _clean(title, "task", MAX_TITLE, required=True)
                if new_title != t["title"]:
                    changes.append(f'renamed it "{new_title}"')
                    t["title"] = new_title
            if notes is not None:
                new_notes = _clean(notes, "notes", MAX_NOTES)
                if new_notes != t.get("notes", ""):
                    changes.append("changed the notes")
                    t["notes"] = new_notes
            if due is not None:
                new_due = _due(due)
                if new_due != t.get("due"):
                    changes.append(f"due {new_due}" if new_due else "removed the due date")
                    t["due"] = new_due
            if where is not None:
                new_where = _clean(where, "where it was agreed", 300) or None
                if new_where != t.get("where"):
                    changes.append("changed where it was agreed")
                    t["where"] = new_where
            if for_whom is not None:
                new_for = self.resolve(for_whom)
                if new_for != t.get("for", []):
                    added = [s for s in new_for if s not in t.get("for", [])]
                    t["activity"].append({"type": "assigned", **me, "added": added, "for": new_for})
                    changes.append("for " + (", ".join(self.names(new_for)) or "nobody"))
                    t["for"] = new_for
            if not changes:
                raise RuleError("Nothing changed.")
            t["activity"].append({"type": "edited", **me, "what": "; ".join(changes)})
            t["updated"] = me["at"]
            return t, f'Changed the task "{name}": {"; ".join(changes)}.'

        commit, task = self._commit(build, actor=actor, summary=lambda: f"Update a task: {outcome.get('title', task_id)}")
        extra = {"your_part_done": outcome["part"]} if "part" in outcome else {}
        return self._saved(task, commit, **extra)
