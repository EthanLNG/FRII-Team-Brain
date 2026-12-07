"""The team's outreach: the interviews it has done, and the people it can reach.

- Interviews live in memory/interviews.json. Each has a date, who on the team took part, the people
  interviewed (full name and job title or position), which group they speak for, a summary, the
  insights the team took from it, and a link to its transcript or notes.
- Connections live in memory/connections.json: people the team could talk to or learn from, each with a
  job title or position, how warm the connection is (On fire, Hot or Cold), whether we've made contact,
  who on the team knows them, and up to three people they can introduce us to.
- Each person who appears anywhere (a connection, someone they can link us to, someone we interviewed)
  can have one shared text: a description of who they are and why they matter. It lives in
  memory/connections.json under "people", and anyone on the team changes it.
- An interview's transcript is its own page in interviews/, apart from the team's meetings.
- Like the Tasks board, the brain writes each one into the agreed part of a memory page as a readable
  list (memory/interviews.md, memory/connections.md), so AIs and search can read them, and adds a
  signed line to that page's log for every change.
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import date as Date
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote

from . import memory
from .rules import MENTOR_NO, ConflictError, RuleError, check_size, normalize_path

if TYPE_CHECKING:
    from .brain import Actor, Brain
    from .config import Member

HEATS = ("onfire", "hot", "cold")
HEAT_NAMES = {"onfire": "On fire", "hot": "Hot", "cold": "Cold"}
# How far along an introduction is, for each person a connection can link us to.
INTROS = ("notasked", "asked", "introduced", "talked")
INTRO_NAMES = {"notasked": "Not asked yet", "asked": "Asked for intro", "introduced": "Introduced", "talked": "We talked"}
SORTS = {"warm": "Warmest first", "name": "Name A-Z", "new": "Newest first", "waiting": "Not contacted first", "links": "Most introductions"}
# Default stakeholder groups for interviews (teams can customize these in brain.config.json).
GROUPS = ("Users", "Customers", "Experts", "Partners", "Decision makers", "Researchers", "Other")
MAX_LINKS = 3
MAX_PEOPLE = 12
MAX_NAME = 120
MAX_ROLE = 200
MAX_TEXT = 20_000
MAX_ABOUT = 5_000
TRANSCRIPTS = "interviews/"


def clean(text: Any, what: str, limit: int, required: bool = False) -> str:
    text = str(text or "").replace("\r\n", "\n").strip()
    if required and not text:
        raise RuleError(f"The {what} is empty.")
    if len(text) > limit:
        raise RuleError(f"The {what} is {len(text):,} characters; keep it under {limit:,}.")
    return text


def one_line(text: Any, what: str, limit: int, required: bool = False) -> str:
    return " ".join(clean(text, what, limit, required).split())


def a_day(value: Any, required: bool = False) -> str | None:
    value = str(value or "").strip()
    if not value:
        if required:
            raise RuleError("Give the date, such as 2026-12-02.")
        return None
    try:
        return Date.fromisoformat(value[:10]).isoformat()
    except ValueError as exc:
        raise RuleError("A date looks like 2026-12-02.") from exc


def intro_status(value: Any) -> str:
    v = str(value or "").strip().lower().replace(" ", "").replace("_", "").replace("-", "")
    v = {"notyet": "notasked", "": "notasked", "askedforintro": "asked", "requested": "asked", "talked": "talked",
         "wetalked": "talked", "met": "talked", "spoke": "talked"}.get(v, v)
    if v not in INTROS:
        raise RuleError('An introduction is "notasked", "asked", "introduced" or "talked".')
    return v


def people_list(rows: Any, what: str, limit: int, role_required: bool) -> list[dict[str, str]]:
    """[{"name", "role"}] from a list of dicts, or of "Name — role" lines. Empty rows are dropped.
    A row's "status" (an introduction's) is kept when given."""
    if isinstance(rows, str):
        rows = [r for r in rows.splitlines() if r.strip()]
    out: list[dict[str, str]] = []
    for row in rows or []:
        if isinstance(row, str):
            name, role = (re.split(r"\s+[—–-]\s+|,\s*", row.strip(), maxsplit=1) + [""])[:2]
            row = {"name": name, "role": role}
        name = one_line(row.get("name"), f"name of the {what}", MAX_NAME)
        role = one_line(row.get("role"), f"job title of {name or 'the ' + what}", MAX_ROLE)
        if not name and not role:
            continue
        if not name:
            raise RuleError(f"Give the full name of the {what} whose job title is {role!r}.")
        if role_required and not role:
            raise RuleError(f"Give {name}'s job title or position.")
        person = {"name": name, "role": role}
        if row.get("status") is not None:
            person["status"] = intro_status(row.get("status"))
        out.append(person)
    if len(out) > limit:
        raise RuleError(f"Up to {limit} {what}s, please.")
    return out


def lines_of(text: Any, what: str) -> list[str]:
    """Insights: one per line, bullets and numbers taken off."""
    if isinstance(text, list):
        text = "\n".join(str(t) for t in text)
    text = clean(text, what, MAX_TEXT)
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
        if line:
            out.append(line)
    return out


def same_person(a: str, b: str) -> bool:
    norm = lambda s: " ".join(s.lower().split())
    return bool(a.strip()) and norm(a) == norm(b)


class Records:
    """A list of records kept as JSON in memory/, with a readable list and a signed log on a memory page.
    Interviews and Connections are both one of these."""

    noun = "record"
    plural = "records"
    json_path = ""
    md_path = ""
    intro = ""

    def __init__(self, brain: Brain) -> None:
        self.brain = brain
        self.repo = brain.repo

    @property
    def team(self):
        return self.brain.team

    @property
    def start(self) -> str:
        return f"<!-- {self.plural}: the brain writes this list from the website. Change {self.plural} there. -->"

    @property
    def end(self) -> str:
        return f"<!-- /{self.plural} -->"

    # -- to be filled in by each kind -------------------------------------------------------

    def fields(self, given: dict[str, Any], old: dict[str, Any] | None) -> dict[str, Any]:
        raise NotImplementedError

    def line(self, item: dict[str, Any]) -> str:
        raise NotImplementedError

    def label(self, item: dict[str, Any]) -> str:
        raise NotImplementedError

    def order(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return items

    def extra(self, items: list[dict[str, Any]]) -> str:
        """More lines for the readable list, after the records."""
        return ""

    # -- reading ----------------------------------------------------------------------------

    def now(self) -> str:
        return datetime.now(self.brain.tz).isoformat(timespec="seconds")

    def load(self) -> tuple[dict[str, Any], str | None]:
        raw, rev = self.repo.read_with_revision(self.json_path)
        if raw:
            data = json.loads(raw)
            data.setdefault(self.plural, [])
            return data, rev
        about = f"The team's {self.plural}. The team brain keeps this file; change {self.plural} on the website."
        return {"about": about, self.plural: []}, None

    def items(self) -> list[dict[str, Any]]:
        return self.order(self.load()[0][self.plural])

    def get(self, item_id: str) -> dict[str, Any]:
        return self._find(self.load()[0][self.plural], item_id)

    def _find(self, items: list[dict[str, Any]], item_id: str) -> dict[str, Any]:
        iid = (item_id or "").strip().lstrip("#").lower()
        for item in items:
            if item["id"] == iid:
                return item
        raise RuleError(f"There's no {self.noun} {item_id!r}.")

    def names(self, slugs: list[str]) -> list[str]:
        return [m.name for m in (self.team.by_slug(s) for s in slugs) if m is not None]

    def teammates(self, who: Any) -> list[str]:
        """Names, first names or folder names of teammates (mentors too). Everyone means the whole team."""
        if who is None or who == "":
            return []
        items = who if isinstance(who, list) else re.split(r"[,;]| and ", str(who))
        out: list[str] = []
        for raw in items:
            name = str(raw).strip().lstrip("@").strip().lower()
            if not name:
                continue
            if name in ("everyone", "all", "the team", "team", "everybody"):
                return [m.slug for m in self.team.teammates]
            member = next((m for m in self.team.members if name in (m.slug, m.name.lower(), m.name.split()[0].lower())), None)
            if member is None:
                known = ", ".join(m.name.split()[0] for m in self.team.members)
                raise RuleError(f"There's no teammate called {str(raw).strip()!r}. The team is {known}.")
            if member.slug not in out:
                out.append(member.slug)
        return out

    # -- writing ----------------------------------------------------------------------------

    def _page(self, md_text: str | None, items: list[dict[str, Any]]) -> str:
        if md_text is None:
            md_text = self.intro + f"{memory.TIMELINE}\n\n## Log\n\nThe log only grows. Each entry is signed and dated.\n"
        top, bottom = memory.split(md_text)
        listed = "\n".join(self.line(i) for i in self.order(items)) or f"_No {self.plural} yet._"
        listed += self.extra(items)
        block = f"{self.start}\n{listed}\n{self.end}\n"
        if self.start in top and self.end in top:
            before, _, rest = top.partition(self.start)
            _, _, after = rest.partition(self.end + "\n")
            top = before + block + after
        else:
            top = self.intro + block + "\n"
        return top + bottom

    def _commit(
        self,
        build: Callable[[dict[str, Any]], tuple[Any, str]],
        *,
        actor: Actor,
        summary: Callable[[], str],
        extra_files: Callable[[], dict[str, str]] | dict[str, str] | None = None,
    ):
        if actor.member.restricted_mentor:
            raise RuleError(MENTOR_NO)
        for attempt in range(3):
            data, rev = self.load()
            md_text, md_rev = self.repo.read_with_revision(self.md_path)
            item, entry = build(data)
            self.data = data
            text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
            page = memory.append_entry(
                self._page(md_text, data[self.plural]), memory.format_entry(self.brain.today(), actor.signer, entry)
            )
            check_size(text)
            check_size(page)
            extra = extra_files() if callable(extra_files) else dict(extra_files or {})
            for content in extra.values():
                check_size(content)
            changes = {self.json_path: text, self.md_path: page, **extra}
            expected = {self.json_path: rev or "new", self.md_path: md_rev or "new", **{p: "new" for p in extra}}
            try:
                commit = self.repo.apply(
                    changes,
                    author=actor.member,
                    message=self.brain._message(summary(), entry, actor),
                    expected=expected,
                )
                return commit, item
            except ConflictError:
                if attempt == 2:
                    raise
                self.repo.refresh()
        raise AssertionError("unreachable")

    def _person(self, actor: Actor) -> dict[str, str]:
        return {"by": actor.member.name, "slug": actor.member.slug, "via": actor.via, "at": self.now()}

    def _new_id(self, items: list[dict[str, Any]]) -> str:
        taken = {i["id"] for i in items}
        while True:
            iid = secrets.token_hex(3)
            if iid not in taken and not iid.isdigit():
                return iid

    def add(self, actor: Actor, given: dict[str, Any]) -> dict[str, Any]:
        values = self.fields(given, None)
        me = self._person(actor)
        label = self.label(values)

        def build(data):
            item = {"id": self._new_id(data[self.plural]), **values, **me, "updated": me["at"]}
            data[self.plural].append(item)
            return item, f"Added the {self.noun} {label}."

        commit, item = self._commit(build, actor=actor, summary=lambda: f"Add {self.article()} {self.noun}: {label[:60]}")
        return {"id": item["id"], "commit": commit.short}

    def article(self) -> str:
        return "an" if self.noun[0] in "aeiou" else "a"

    def edit(self, actor: Actor, item_id: str, given: dict[str, Any]) -> dict[str, Any]:
        outcome: dict[str, str] = {}

        def build(data):
            item = self._find(data[self.plural], item_id)
            values = self.fields(given, item)
            changed = [k for k, v in values.items() if item.get(k) != v]
            if not changed:
                raise RuleError("Nothing changed.")
            item.update(values)
            item["updated"] = self.now()
            item["updated_by"] = actor.member.name
            outcome["label"] = self.label(item)
            return item, f"Changed the {self.noun} {outcome['label']}: {', '.join(k.replace('_', ' ') for k in changed)}."

        commit, item = self._commit(build, actor=actor, summary=lambda: f"Update {self.article()} {self.noun}: {outcome.get('label', item_id)[:60]}")
        return {"id": item["id"], "commit": commit.short}

    def remove(self, actor: Actor, item_id: str) -> dict[str, Any]:
        outcome: dict[str, str] = {}

        def build(data):
            item = self._find(data[self.plural], item_id)
            data[self.plural].remove(item)
            outcome["label"] = self.label(item)
            return item, f"Removed the {self.noun} {outcome['label']}. Its history keeps it."

        commit, _ = self._commit(build, actor=actor, summary=lambda: f"Remove {self.article()} {self.noun}: {outcome.get('label', item_id)[:60]}")
        return {"commit": commit.short}


class Interviews(Records):
    noun = "interview"
    plural = "interviews"
    json_path = "memory/interviews.json"
    md_path = "memory/interviews.md"
    intro = (
        "# Interviews\n\n"
        "Every interview the team has done: who we spoke to, who on the team was there, and what we learned. "
        "They live on the Interviews page on the website.\n\n"
        "- Each line: `- date — interviewees (job title) — with teammates [group] · insights`.\n"
        "- Every change is signed and logged below.\n\n"
    )

    def fields(self, given: dict[str, Any], old: dict[str, Any] | None) -> dict[str, Any]:
        old = old or {}
        pick = lambda k: given[k] if k in given else old.get(k)
        interviewees = people_list(pick("interviewees"), "person interviewed", MAX_PEOPLE, role_required=True)
        if not interviewees:
            raise RuleError("Give at least one person interviewed: their full name and job title or position.")
        allowed_groups = self.brain.interview_groups()
        group = one_line(pick("group"), "group", 60)
        if group:
            matched = next((g for g in allowed_groups if g.lower() == group.lower()), None)
            if matched is not None:
                group = matched
            else:
                other = next((g for g in allowed_groups if g.lower() == "other"), None)
                if other is not None:
                    group = other
        link = one_line(pick("link"), "link", 500)
        if link:
            if not link.lower().startswith(("http://", "https://")):
                try:
                    link = normalize_path(link)
                except RuleError as exc:
                    raise RuleError(
                        "The link must be a web address (https://...) or a valid page path in the brain, "
                        "such as interviews/2026-12-01-interview.md."
                    ) from exc
                if not re.fullmatch(r"[\w֐-׿ .()/-]+\.(md|txt|pdf|docx)", link):
                    raise RuleError(
                        "The link is a web address (https://...) or a page in the brain, "
                        "such as interviews/2026-12-01-interview.md."
                    )
        return {
            "date": a_day(pick("date"), required=True),
            "team": self.teammates(pick("team")),
            "interviewees": interviewees,
            "group": group,
            "summary": clean(pick("summary"), "summary", MAX_TEXT),
            "insights": lines_of(pick("insights"), "insights"),
            "link": link,
        }

    def _prepare_transcript(self, actor: Actor, names: str, day: str, text: str) -> tuple[str, str]:
        from .brain import slugify

        text = (text or "").replace("\r\n", "\n").strip()
        if not text:
            raise RuleError("The transcript is empty.")
        title = f"Interview with {names}"
        base = f"{TRANSCRIPTS}{day}-{slugify(title)}"
        path, n = f"{base}.md", 2
        while self.repo.exists(path):
            path, n = f"{base}-{n}.md", n + 1
        content = (
            f"# {title}\n\n- Date: {day}\n- Added by: {actor.signer}\n- Kind: interview transcript\n\n"
            "> No speaker labels unless the transcript has them. Never guess who said what.\n\n"
            f"## Transcript\n\n{text}\n"
        )
        check_size(content)
        return path, content

    def save_transcript(self, actor: Actor, names: str, day: str, text: str) -> str:
        """An interview's transcript, as its own page in interviews/ (not with the team's meetings)."""
        if actor.member.restricted_mentor:
            raise RuleError(MENTOR_NO)
        path, content = self._prepare_transcript(actor, names, day, text)
        title = f"Interview with {names}"
        self.repo.apply(
            {path: content},
            author=actor.member,
            message=self.brain._message(f"Add an interview transcript: {title[:60]}", f"Interview of {day}.", actor),
            expected={path: "new"},
        )
        return path

    def add(self, actor: Actor, given: dict[str, Any], *, transcript: str | None = None) -> dict[str, Any]:
        transcript_text = (transcript or "").replace("\r\n", "\n").strip()
        base_values = self.fields(given, None)
        me = self._person(actor)
        label = self.label(base_values)
        extra: dict[str, str] = {}

        def build(data):
            extra.clear()
            values = dict(base_values)
            if transcript_text:
                names = ", ".join(p["name"] for p in values["interviewees"])
                path, content = self._prepare_transcript(actor, names, values["date"], transcript_text)
                values["link"] = path
                extra[path] = content
            item = {"id": self._new_id(data[self.plural]), **values, **me, "updated": me["at"]}
            data[self.plural].append(item)
            return item, f"Added the {self.noun} {label}."

        commit, item = self._commit(
            build,
            actor=actor,
            summary=lambda: f"Add {self.article()} {self.noun}: {label[:60]}",
            extra_files=lambda: dict(extra),
        )
        return {"id": item["id"], "commit": commit.short}

    def edit(
        self, actor: Actor, item_id: str, given: dict[str, Any], *, transcript: str | None = None
    ) -> dict[str, Any]:
        transcript_text = (transcript or "").replace("\r\n", "\n").strip()
        outcome: dict[str, str] = {}
        extra: dict[str, str] = {}

        def build(data):
            extra.clear()
            item = self._find(data[self.plural], item_id)
            values = self.fields(given, item)
            if transcript_text:
                names = ", ".join(p["name"] for p in values["interviewees"])
                path, content = self._prepare_transcript(actor, names, values["date"], transcript_text)
                values["link"] = path
                extra[path] = content
            changed = [k for k, v in values.items() if item.get(k) != v]
            if not changed:
                raise RuleError("Nothing changed.")
            item.update(values)
            item["updated"] = self.now()
            item["updated_by"] = actor.member.name
            outcome["label"] = self.label(item)
            return item, f"Changed the {self.noun} {outcome['label']}: {', '.join(k.replace('_', ' ') for k in changed)}."

        commit, item = self._commit(
            build,
            actor=actor,
            summary=lambda: f"Update {self.article()} {self.noun}: {outcome.get('label', item_id)[:60]}",
            extra_files=lambda: dict(extra),
        )
        return {"id": item["id"], "commit": commit.short}

    def label(self, item: dict[str, Any]) -> str:
        who = ", ".join(p["name"] for p in item.get("interviewees", []))
        return f"with {who} ({item.get('date')})"

    def order(self, items):
        return sorted(items, key=lambda i: (i.get("date") or "", i.get("at", "")), reverse=True)

    def line(self, i: dict[str, Any]) -> str:
        who = "; ".join(f"{p['name']} ({p['role']})" if p.get("role") else p["name"] for p in i.get("interviewees", []))
        team = ", ".join(self.names(i.get("team", []))) or "nobody named"
        out = f"- {i['date']} — {who} — with {team}"
        if i.get("group"):
            out += f" [{i['group']}]"
        if i.get("link"):
            out += f" ({i['link']})"
        out += f" · #{i['id']}"
        for insight in i.get("insights", []):
            out += f"\n  - {insight}"
        return out


class Connections(Records):
    noun = "connection"
    plural = "connections"
    json_path = "memory/connections.json"
    md_path = "memory/connections.md"
    intro = (
        "# Connections\n\n"
        "People the team can reach: how warm each connection is, whether we've made contact, who on the team "
        "knows them, and who they can introduce us to. They live on the Networking page on the website.\n\n"
        "- Each line: `- Name (job title) — On fire, Hot or Cold — contacted or not — known by · can link us to`.\n"
        "- Every change is signed and logged below.\n\n"
    )

    def fields(self, given: dict[str, Any], old: dict[str, Any] | None) -> dict[str, Any]:
        old = old or {}
        pick = lambda k: given[k] if k in given else old.get(k)
        heat = str(pick("heat") or "cold").strip().lower().replace(" ", "").replace("_", "")
        heat = {"fire": "onfire", "warm": "hot"}.get(heat, heat)
        if heat not in HEATS:
            raise RuleError('How warm is it: "onfire", "hot" or "cold".')
        contacted = pick("contacted")
        if isinstance(contacted, str):
            contacted = contacted.strip().lower() in ("1", "yes", "true", "on", "y")
        return {
            "name": one_line(pick("name"), "name", MAX_NAME, required=True),
            "role": one_line(pick("role"), "job title", MAX_ROLE),
            "heat": heat,
            "contacted": bool(contacted),
            "known_by": self.teammates(pick("known_by")),
            "links": self._links(pick("links"), old.get("links") or []),
        }

    def _links(self, rows: Any, old: list[dict[str, str]]) -> list[dict[str, str]]:
        """Up to three people they can link us to, each with how far the introduction has got. A link
        given without a status keeps the one it had."""
        links = people_list(rows, "person they can link us to", MAX_LINKS, role_required=False)
        for link in links:
            if "status" not in link:
                was = next((o for o in old if same_person(o["name"], link["name"])), {})
                link["status"] = was.get("status", "notasked")
        return links

    def find(self, key: str) -> dict[str, Any]:
        """A connection by its id or by the person's name."""
        items = self.load()[0][self.plural]
        hit = next((c for c in items if c["id"] == (key or "").strip().lstrip("#").lower()), None)
        hit = hit or next((c for c in items if same_person(c["name"], key or "")), None)
        if hit is None:
            raise RuleError(f"There's no connection {key!r}. Use list_connections, or add_connection to add them.")
        return hit

    def label(self, item: dict[str, Any]) -> str:
        return item.get("name", "")

    def add(self, actor: Actor, given: dict[str, Any], *, about: str | None = None) -> dict[str, Any]:
        values = self.fields(given, None)
        raw_about = about if about is not None else given.get("about")
        about_text = clean(raw_about, "description", MAX_ABOUT)
        me = self._person(actor)
        label = self.label(values)

        def build(data):
            item = {"id": self._new_id(data[self.plural]), **values, **me, "updated": me["at"]}
            data[self.plural].append(item)
            if about_text:
                people = data.setdefault("people", [])
                was = next((a for a in people if same_person(a["name"], item["name"])), None)
                if (was["text"] if was else "") != about_text:
                    if was is not None:
                        people.remove(was)
                    people.append({"name": was["name"] if was else item["name"], "text": about_text, **me})
            return item, f"Added the {self.noun} {label}."

        commit, item = self._commit(
            build, actor=actor, summary=lambda: f"Add {self.article()} {self.noun}: {label[:60]}"
        )
        return {"id": item["id"], "commit": commit.short}

    def order(self, items):
        return sorted(items, key=lambda c: (HEATS.index(c.get("heat", "cold")), c.get("contacted", False), c.get("name", "").lower()))

    # -- who they are and why they matter ---------------------------------------------------

    def abouts(self, data: dict[str, Any] | None = None) -> list[dict[str, str]]:
        data = data if data is not None else self.load()[0]
        return data.get("people", [])

    def about_of(self, name: str, data: dict[str, Any] | None = None) -> dict[str, str] | None:
        return next((a for a in self.abouts(data) if same_person(a["name"], name)), None)

    def set_about(self, actor: Actor, name: str, text: str) -> dict[str, Any]:
        """One person's description and why they matter. Anyone on the team changes it; empty removes it."""
        name = one_line(name, "name", MAX_NAME, required=True)
        text = clean(text, "description", MAX_ABOUT)

        def build(data):
            about = data.setdefault("people", [])
            was = next((a for a in about if same_person(a["name"], name)), None)
            if (was["text"] if was else "") == text:
                raise RuleError("Nothing changed.")
            me = self._person(actor)
            if was is not None:
                about.remove(was)
            if text:
                about.append({"name": was["name"] if was else name, "text": text, **me})
                return None, f"Changed who {name} is and why they matter: {' '.join(text.split())[:160]}"
            return None, f"Cleared who {name} is and why they matter."

        commit, _ = self._commit(build, actor=actor, summary=lambda: f"Describe a person: {name[:60]}")
        return {"commit": commit.short}

    def extra(self, items: list[dict[str, Any]]) -> str:
        """Descriptions of people who are neither a connection nor someone one can link us to."""
        data = getattr(self, "data", None) or {}
        listed = [c["name"] for c in items] + [p["name"] for c in items for p in c.get("links", [])]
        rest = [a for a in self.abouts(data) if not any(same_person(a["name"], n) for n in listed)]
        if not rest:
            return ""
        return "\n\nOther people:\n" + "\n".join(f"- {a['name']}: {' '.join(a['text'].split())}" for a in rest)

    def line(self, c: dict[str, Any]) -> str:
        out = f"- {c['name']}" + (f" ({c['role']})" if c.get("role") else "")
        out += f" — {HEAT_NAMES[c['heat']]} — " + ("contacted" if c.get("contacted") else "not contacted yet")
        if c.get("known_by"):
            out += f" — known by {', '.join(self.names(c['known_by']))}"
        if c.get("links"):
            out += " · can link us to " + "; ".join(
                f"{p['name']} ({', '.join(x for x in (p.get('role'), INTRO_NAMES[p.get('status', 'notasked')].lower()) if x)})"
                for p in c["links"]
            )
        out += f" · #{c['id']}"
        data = getattr(self, "data", None)
        for who in [c["name"], *(p["name"] for p in c.get("links", []))]:
            about = self.about_of(who, data) if data is not None else None
            if about:
                out += f"\n  - Why {who} matters: {' '.join(about['text'].split())}"
        return out

    def sort(self, items: list[dict[str, Any]], how: str) -> list[dict[str, Any]]:
        if how == "name":
            return sorted(items, key=lambda c: c.get("name", "").lower())
        if how == "new":
            return sorted(items, key=lambda c: c.get("at", ""), reverse=True)
        if how == "waiting":
            return sorted(items, key=lambda c: (c.get("contacted", False), HEATS.index(c.get("heat", "cold")), c.get("name", "").lower()))
        if how == "links":
            return sorted(items, key=lambda c: (-len(c.get("links", [])), HEATS.index(c.get("heat", "cold")), c.get("name", "").lower()))
        return self.order(items)

    def introductions(self) -> list[dict[str, Any]]:
        """Everyone a connection can link us to: who they are, who can introduce us, and how far it has got."""
        out = []
        for c in self.order(self.load()[0][self.plural]):
            for n, link in enumerate(c.get("links", [])):
                out.append({**link, "status": link.get("status", "notasked"), "index": n, "via": c})
        return sorted(out, key=lambda x: (INTROS.index(x["status"]), x["name"].lower()))

    def set_intro(self, actor: Actor, item_id: str, name: str, status: str) -> dict[str, Any]:
        """Move one introduction along: Not asked yet, Asked for intro, Introduced, We talked."""
        status = intro_status(status)
        outcome: dict[str, str] = {}

        def build(data):
            c = self._find(data[self.plural], item_id)
            link = next((p for p in c.get("links", []) if same_person(p["name"], name)), None)
            if link is None:
                raise RuleError(f"{c['name']} has no one called {name!r} to link us to.")
            if link.get("status", "notasked") == status:
                raise RuleError(f"That introduction is already {INTRO_NAMES[status]}.")
            link["status"] = status
            c["updated"] = self.now()
            c["updated_by"] = actor.member.name
            outcome["label"] = f"{link['name']}, through {c['name']}"
            return c, f"The introduction to {link['name']} through {c['name']} is now: {INTRO_NAMES[status]}."

        commit, item = self._commit(build, actor=actor, summary=lambda: f"Update an introduction: {outcome.get('label', name)[:60]}")
        return {"id": item["id"], "commit": commit.short}

    def toggle_contacted(self, actor: Actor, item_id: str) -> dict[str, Any]:
        item = self.get(item_id)
        return self.edit(actor, item_id, {"contacted": not item.get("contacted")})


# -- what an AI reads -------------------------------------------------------------------------

def interview_summary(
    brain: Brain, i: dict[str, Any], full: bool = False, *, member: Member | None = None
) -> dict[str, Any]:
    """An interview for an AI."""
    link = i.get("link") or None
    if link and member is not None and member.restricted_mentor and not link.lower().startswith(("http://", "https://")):
        try:
            norm = normalize_path(link)
        except RuleError:
            link = None
        else:
            if not brain.mentor_can_read(norm):
                link = None
            else:
                link = norm
    out: dict[str, Any] = {
        "id": i["id"],
        "date": i["date"],
        "interviewees": i.get("interviewees", []),
        "team": brain.interviews.names(i.get("team", [])),
        "group": i.get("group") or None,
        "summary": i.get("summary") or "",
        "insights": i.get("insights", []),
        "transcript": link,
        "url": f"{brain.settings.base_url}/interviews/{i['id']}",
    }
    if not out["summary"]:
        out["missing"] = "No summary yet. Ask your person for one, or draft it from the transcript and check it with them."
    if full:
        out["added_by"] = i.get("by")
        out["updated_by"] = i.get("updated_by")
    return out


def connection_summary(brain: Brain, c: dict[str, Any]) -> dict[str, Any]:
    """A connection for an AI."""
    board = brain.connections
    about = board.about_of(c["name"])
    return {
        "id": c["id"],
        "name": c["name"],
        "role": c.get("role") or "",
        "heat": HEAT_NAMES[c["heat"]],
        "contacted": bool(c.get("contacted")),
        "known_by": board.names(c.get("known_by", [])),
        "can_link_us_to": [
            {"name": p["name"], "role": p.get("role", ""), "introduction": INTRO_NAMES[p.get("status", "notasked")],
             "why_they_matter": (board.about_of(p["name"]) or {}).get("text", "")}
            for p in c.get("links", [])
        ],
        "why_they_matter": about["text"] if about else "",
        "url": f"{brain.settings.base_url}/person/{quote(c['name'], safe='')}",
    }


def person_summary(brain: Brain, name: str, *, member: Member | None = None) -> dict[str, Any] | None:
    """Everything the brain knows about one person, from wherever they appear. None if nowhere."""
    connections = brain.connections.items()
    interviews = brain.interviews.items()
    conn = next((c for c in connections if same_person(c["name"], name)), None)
    interviewed = [i for i in interviews if any(same_person(p["name"], name) for p in i.get("interviewees", []))]
    introducers = [
        {"through": c["name"], "connection_id": c["id"], "introduction": INTRO_NAMES[link.get("status", "notasked")], "role": link.get("role", "")}
        for c in connections for link in c.get("links", []) if same_person(link["name"], name)
    ]
    about = brain.connections.about_of(name)
    if conn is None and not interviewed and not introducers and about is None:
        return None
    roles = ([conn["role"]] if conn and conn.get("role") else []) + [
        p["role"] for i in interviewed for p in i["interviewees"] if same_person(p["name"], name) and p.get("role")
    ] + [x["role"] for x in introducers if x["role"]]
    shown = conn["name"] if conn else next(
        (p["name"] for i in interviewed for p in i["interviewees"] if same_person(p["name"], name)),
        about["name"] if about else name,
    )
    out = {
        "name": shown,
        "role": roles[0] if roles else "",
        "why_they_matter": about["text"] if about else "",
        "connection": connection_summary(brain, conn) if conn else None,
        "can_introduce_us": introducers,
        "interviews": [interview_summary(brain, i, member=member) for i in interviewed],
        "url": f"{brain.settings.base_url}/person/{quote(shown, safe='')}",
    }
    gaps = []
    if not out["why_they_matter"]:
        gaps.append("who they are and why they matter (describe_person)")
    if not out["role"]:
        gaps.append("their job title or position")
    if gaps:
        out["missing"] = "Ask your person for " + " and ".join(gaps) + ". Don't guess."
    return out
