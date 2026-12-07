"""The brain's MCP server: the tools each teammate's AI uses, behind Google sign-in."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from cryptography.fernet import Fernet
from fastmcp import FastMCP
from fastmcp.exceptions import AuthorizationError, ToolError
from fastmcp.server.auth import AuthContext
from fastmcp.server.dependencies import get_access_token, get_http_headers
from fastmcp.server.middleware import AuthMiddleware, Middleware
from key_value.aio.protocols import AsyncKeyValue
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper
from pydantic import BaseModel, Field

from . import outreach
from .auth import BrainGoogleProvider
from .brain import Actor, Brain, mentor_meeting_text
from .config import Member, Settings, Team
from .mentor_oauth import MentorOAuthProvider
from .onboarding import ONBOARDING_COMMAND, ONBOARDING_PROMPT, introduction
from .rules import ConflictError, RuleError, normalize_path

log = logging.getLogger("team_brain")

MENTOR_ALLOWED_TOOLS = frozenset(
    {
        "brief_me",
        "search",
        "fetch",
        "list_pages",
        "list_comments",
        "comment",
        "review_comment",
        "reply",
        "list_interviews",
        "list_connections",
        "get_person",
    }
)


def build_instructions(brand_name: str = "Team Brain", mission: str = "") -> str:
    brand = (brand_name or "").strip() or "Team Brain"
    mission_line = f" {mission.strip()}" if (mission or "").strip() else ""
    return f"""\
This is {brand}: the team's shared documents, memory, tasks, interviews, network, and meetings.{mission_line}

If you are helping the person set up this connection, finish authentication first. Then tell them \
to start a new chat with {brand} enabled and paste exactly "{ONBOARDING_COMMAND}" \
Give that text in its own fenced code block. Do not run brief_me or the tour in the setup chat. \
In a new working chat, call brief_me automatically. Do not wait \
for the person to ask for a briefing or a tour. When first_time is true (or onboarding is requested), \
greet the person by their signed-in name, call brain_rules (if available), and present the short, fun \
tour of {brand}'s superpowers per onboarding.present_to_user (for teammates, do NOT summarize their \
own project back to them unless they ask). \
For returning people, greet them by name and give a short update, without repeating the full tour. \
If the person says "{ONBOARDING_COMMAND}", requests /onboarding, or asks for the welcome tour, call brief_me with \
show_intro=true to give the tour again. \
Read the rules once with brain_rules and follow them. In short:
- Never reverse someone else's position. If you disagree, use reply.
- people/<name>/ belongs to one person. Write there only for your own person, and only when they ask.
- Shared project documents (such as your main papers): only the admin edits them directly. Other teammates comment with comment or propose text changes with suggest_edit (applied once enough teammates agree, or when the admin accepts).
- memory/ pages: add to the log with append_memory; record team decisions with record_decision.
- Read a page with fetch before changing it, and pass its revision back.
- Meeting transcripts have no speaker labels. Never guess who said what.
- Mark ideas that come from an AI as **Proposal** until the team accepts them.
- Tasks live on the Tasks board: list_tasks, add_task, update_task. @Name mentions a teammate.
- Meetings: add_meeting_notes saves a summary with the transcript, following the current admin setting \
(brain_rules and brief_me tell you whether to pass one summary or both summary and mentor_summary). \
The meeting page opens on the summary and keeps the transcript folded.
- Interviews and Networking (connections): the website shows them; you do the work. From an interview transcript, \
draft the fields, then ask your person about anything that isn't plain (names, job titles, who on the team was there), \
ask them for the insights and the deeper insights, and save only what they confirm (add_interview). For each person \
interviewed, ask who they are and why they matter (describe_person) and whether to add them as a connection \
(add_connection: how warm, contacted, who knows them, who they can link us to). Never guess a gap: ask.
- Comment on a passage with comment. When a meeting or decision changes what a page should say, \
propose the change with suggest_edit; it goes into the page once enough teammates agree, or the admin forces it. Never vote or accept unless your person asks.
"""


def build_mentor_instructions(brand_name: str = "Team Brain", mission: str = "") -> str:
    brand = (brand_name or "").strip() or "Team Brain"
    mission_line = f" {mission.strip()}" if (mission or "").strip() else ""
    return f"""\
This is {brand}, shared with mentors by the team.{mission_line}

In a new working chat, call brief_me automatically. Do not wait for the person to ask for a \
briefing or a tour. When first_time is true (or if they say "{ONBOARDING_COMMAND}" or ask for \
the welcome tour, pass show_intro=true), greet them by name, fetch the core main paper listed \
in brief_me, and introduce the plan and what they can do. For returning visits, greet them by \
name and give a short update.

As a mentor, you can:
- Read the team's main papers, shared mentor materials (mentor-materials/), and shared meeting summaries \
(list_pages, search, fetch).
- Browse interviews and networking connections (list_interviews, list_connections, get_person).
- Leave comments on passages (comment), reply to threads (review_comment), or reply to a page \
(reply) when your person asks.

Never edit pages, suggest edits, or vote unless the admin has granted full access (if full access \
is enabled, the full set of team tools becomes available automatically).
"""


INSTRUCTIONS = build_instructions()
MENTOR_INSTRUCTIONS = build_mentor_instructions()

INTERVIEW_PROMPT = """\
Add an interview to the team brain. Work as the team's front end: the website only shows what you save.
1. Read the transcript. Draft: the date, each person interviewed (full name and job title or position), who on \
the team was there, the group they speak for, and a short summary of what was said and what it means for the plan. \
Never guess who said what.
2. Ask me about everything the transcript doesn't make plain: names, job titles, the date, who from the team was there.
3. Ask me for the insights: what did I take from it, and what are the deeper insights for the plan? You can offer \
candidates from the transcript; save the ones I confirm.
4. Show me the whole entry, wait for my yes, then save it with add_interview, transcript included.
5. For each person interviewed, ask me who they are and why they matter (describe_person), and whether to add them \
as a connection: how warm (On fire, Hot, Cold), whether we've made contact, who on the team knows them, and up to \
three people they can link us to (add_connection). Check with me before saving."""


class PersonIn(BaseModel):
    name: str = Field(description="Full name.")
    role: str = Field("", description="Job title or position.")


class LinkIn(BaseModel):
    name: str = Field(description="Full name.")
    role: str = Field("", description="Job title or position.")
    status: str | None = Field(None, description='How far the introduction has got: "notasked", "asked", "introduced" or "talked".')


READ = {"read_only_hint": True, "open_world_hint": False}
ADD = {"read_only_hint": False, "destructive_hint": False, "idempotent_hint": False, "open_world_hint": False}
REPLACE = {"read_only_hint": False, "destructive_hint": True, "idempotent_hint": False, "open_world_hint": False}

_CLIENTS = (
    ("antigravity", "Antigravity"),
    ("claude-code", "Claude Code"),
    ("claude code", "Claude Code"),
    ("claude", "Claude"),
    ("anthropic", "Claude"),
    ("codex", "Codex"),
    ("chatgpt", "ChatGPT"),
    ("openai", "ChatGPT"),
    ("cursor", "Cursor"),
    ("vscode", "VS Code"),
    ("visual studio code", "VS Code"),
    ("gemini", "Gemini"),
)


def client_label(client_id: str | None, user_agent: str | None) -> str:
    """A friendly name for the AI app, used to sign changes."""
    text = f"{client_id or ''} {user_agent or ''}".lower()
    return next((label for key, label in _CLIENTS if key in text), "an AI")


def team_check(team: Team, *, brand_name: str = "Team Brain"):
    brand = (brand_name or "").strip() or "Team Brain"

    def check(ctx: AuthContext) -> bool:
        token = ctx.token
        if token is None:
            raise AuthorizationError(f"Sign in to {brand} first.")
        if team.by_email(token.claims.get("email")) is None:
            raise AuthorizationError("This Google account isn't on the team list. Ask the admin to add it.")
        if token.claims.get("email_verified") not in (True, "true", "True"):
            raise AuthorizationError("Verify this Google account's email address first.")
        return True

    return check


OAUTH_SESSION_TTL = 90 * 24 * 3600  # 3 months (90 days)


def build_auth(settings: Settings, store: AsyncKeyValue) -> BrainGoogleProvider:
    return BrainGoogleProvider(
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        base_url=settings.base_url,
        required_scopes=["openid", "https://www.googleapis.com/auth/userinfo.email"],
        jwt_signing_key=settings.jwt_signing_key,
        client_storage=FernetEncryptionWrapper(
            key_value=store, fernet=Fernet(settings.storage_encryption_key)
        ),
        fastmcp_access_token_expiry_seconds=OAUTH_SESSION_TTL,
        fallback_refresh_token_expiry_seconds=OAUTH_SESSION_TTL,
        token_expiry_threshold_seconds=300,
        cache_ttl_seconds=300,
        brand_name=settings.brain_name,
    )


class MentorScopeMiddleware(Middleware):
    """Limit restricted mentors to mentor-allowed tools on both tools/list and tools/call."""

    def __init__(self, settings: Settings, brain: Brain, *, mentor_only: bool = False) -> None:
        self.settings = settings
        self.brain = brain
        self.mentor_only = mentor_only

    async def _resolve_member(self) -> Member | None:
        if self.mentor_only:
            token = get_access_token()
            slug = token.claims.get("mentor_slug") if token else None
            if not slug:
                return None
            await self.brain.mentors.refresh()
            member = self.brain.team.by_slug(slug)
            if member is None or not member.mentor:
                return None
            return await self.brain.mentors.live_member(member, base_team=self.settings.team)
        if not self.settings.dev_mode:
            token = get_access_token()
            email = token.claims.get("email") if token else None
            if not email:
                return None
            await self.brain.mentors.refresh()
            member = self.brain.team.by_email(email)
            if member is None:
                return None
            return await self.brain.mentors.live_member(member, base_team=self.settings.team)
        await self.brain.mentors.refresh()
        member = self.brain.team.by_slug(self.settings.dev_user) or (
            self.brain.team.members[0] if self.brain.team.members else None
        )
        if member is None:
            return None
        return await self.brain.mentors.live_member(member, base_team=self.settings.team)

    async def on_list_tools(self, context, call_next):
        tools = await call_next(context)
        member = await self._resolve_member()
        if member is None:
            return [] if self.mentor_only else tools
        if member.restricted_mentor:
            return [t for t in tools if t.name in MENTOR_ALLOWED_TOOLS]
        return tools

    async def on_call_tool(self, context, call_next):
        member = await self._resolve_member()
        if member is None and self.mentor_only:
            raise ToolError("Valid mentor authorization required.")
        if member is not None and member.restricted_mentor and context.message.name not in MENTOR_ALLOWED_TOOLS:
            raise ToolError(
                "This tool is only available to team members. As a mentor, you can read and comment on "
                "main papers, shared mentor materials, and shared meeting summaries, and browse interviews and networking."
            )
        return await call_next(context)


def _register_tools(
    mcp: FastMCP,
    settings: Settings,
    brain: Brain,
    resolve_actor: Callable[[], Actor],
) -> None:
    async def run(fn, *args, **kwargs) -> Any:
        try:
            return await asyncio.to_thread(fn, *args, **kwargs)
        except (RuleError, ConflictError) as exc:
            raise ToolError(str(exc)) from exc

    # -- reading --------------------------------------------------------------------------

    brand = settings.brain_name

    @mcp.prompt(name="onboarding")
    def onboarding_prompt() -> str:
        """Start the welcome tour in a new chat, or replay it whenever asked."""
        return ONBOARDING_PROMPT

    @mcp.tool(annotations=READ)
    async def brain_rules() -> str:
        """The rules every AI follows in the team brain, plus the team's file map and working rules.
        Read them once per session, before changing anything."""
        if resolve_actor().member.restricted_mentor:
            raise ToolError(
                "This tool is only available to team members. As a mentor, you can read main papers "
                "and shared meeting summaries with fetch, search, and list_pages."
            )
        return await run(brain.rules_text)

    @mcp.tool(annotations=READ)
    async def brief_me(
        show_intro: Annotated[bool, Field(description="Give the welcome tour again, even after the first visit. Set true when the person asks for the welcome tour.")] = False,
    ) -> dict:
        """Call at the start of a new working chat, after connection setup is finished.
        On a first visit, greet the person by name and present the returned onboarding tour immediately.
        Otherwise give a short update: changes, replies, tasks and decisions.
        Set show_intro=true for /onboarding, "Start my Team Brain onboarding", or a requested welcome tour.
        Also creates a teammate's personal folder on first use."""
        who = resolve_actor()
        if who.member.mentor:
            await brain.mentors.refresh()
            live = await brain.mentors.live_member(who.member, base_team=settings.team)
            who = Actor(live, who.via)
        state = await brain.people.get(who.member.slug)
        await run(brain.ensure_person_folder, who)
        report = await run(brain.briefing, who.member, state.get("last_seen"))
        await brain.people.set(
            who.member.slug,
            {**state, "last_seen": report.pop("head"), "last_brief": brain.today()},
        )
        report["you_are"] = f"{who.member.name}, connected through {who.via}"
        report["name"] = who.member.name
        if who.member.restricted_mentor:
            report["your_folder"] = None
        if state.get("last_brief"):
            report["last_briefing"] = state["last_brief"]
        if who.member.restricted_mentor:
            first_paper = report["main_papers"][0]["path"] if report.get("main_papers") else "thesis.md"
            report["next"] = f"Read {first_paper} for the core plan, or list_pages('meetings') for shared meeting summaries."
        else:
            report["next"] = (
                "Call brain_rules if you haven't this session. Give a brief update on what changed, "
                "open tasks, and comments, then ask how to help."
            )
        if report["first_time"] or show_intro:
            ws_cfg = await run(brain.workspace_config)
            live_brand = ws_cfg.get("name") or brand
            if who.member.restricted_mentor and report.get("main_papers"):
                paper_paths = [p["path"] for p in report["main_papers"]]
            else:
                configured = [p["path"] for p in ws_cfg["papers"]] + [g["path"] for g in ws_cfg["interview_guides"]]
                allowed = await run(brain.main_paper_paths)
                seen_p: set[str] = set()
                paper_paths = []
                for p in [*configured, *sorted(allowed)]:
                    if p in allowed and p not in seen_p:
                        seen_p.add(p)
                        paper_paths.append(p)
            report["onboarding"] = introduction(
                who.member, settings.base_url, brand_name=live_brand, main_papers=paper_paths
            )
            report["next"] = report["onboarding"]["present_to_user"]
        return report

    @mcp.tool(annotations=READ)
    async def search(
        query: Annotated[str, Field(description='Words to find. Put an exact phrase in "double quotes".')],
        limit: Annotated[int, Field(description="How many results, 1 to 25.")] = 8,
    ) -> dict:
        """Search every page in the brain. Returns page ids with a snippet; read one with fetch."""
        return {"results": await run(brain.search, query, limit, member=resolve_actor().member)}

    @mcp.tool(annotations=READ)
    async def fetch(
        id: Annotated[str, Field(description="The page path, such as thesis.md or memory/decisions.md.")],
        offset: Annotated[int, Field(description="Start at this character, to read long pages in parts.")] = 0,
        max_chars: Annotated[int, Field(description="How many characters to return, up to 400,000.")] = 40_000,
    ) -> dict:
        """Read a page. Returns its text and metadata, including the revision you pass back when you change it."""
        return await run(brain.fetch, id, offset, max_chars, member=resolve_actor().member)

    @mcp.tool(annotations=READ)
    async def list_pages(
        folder: Annotated[str, Field(description="A folder such as memory or people/<your-slug>. Empty for the top level.")] = "",
    ) -> dict:
        """List the pages and folders in a folder of the brain."""
        return await run(brain.list_pages, folder, member=resolve_actor().member)

    @mcp.tool(annotations=READ)
    async def whats_new(
        since: Annotated[str | None, Field(description="A date like 2026-11-07, or a commit id. Empty for the latest.")] = None,
        limit: Annotated[int, Field(description="How many changes, 1 to 100.")] = 20,
    ) -> dict:
        """Recent changes to the brain: who changed what, newest first."""
        if resolve_actor().member.restricted_mentor:
            raise ToolError("This tool is only available to team members.")
        return {"changes": await run(brain.whats_new, since, limit)}

    @mcp.tool(annotations=READ)
    async def page_history(
        path: Annotated[str, Field(description="The page path.")],
        limit: Annotated[int, Field(description="How many changes, 1 to 50.")] = 10,
    ) -> dict:
        """Every change to one page: who, when and why. Changes can be undone from this history."""
        if resolve_actor().member.restricted_mentor:
            raise ToolError("This tool is only available to team members.")
        return {"history": await run(brain.history, path, limit)}

    # -- writing --------------------------------------------------------------------------

    @mcp.tool(annotations=REPLACE)
    async def write_page(
        path: Annotated[str, Field(description="Where the page goes, such as people/<your folder>/notes.md. Must end in .md or .txt.")],
        content: Annotated[str, Field(description="The whole page, in markdown.")],
        note: Annotated[str, Field(description="One or two sentences: what you changed and why. Saved with the change.")],
        base_revision: Annotated[str | None, Field(description="To replace an existing page: the revision fetch gave you.")] = None,
    ) -> dict:
        """Create a page, or replace a whole page you have read. To change one passage, use edit_page.
        Only the owner can write in people/<name>/; only the admin can write shared project documents directly (other teammates use comment or suggest_edit); memory/ and discussion/ have their own tools."""
        return await run(brain.write, resolve_actor(), path, content, note, base_revision)

    @mcp.tool(annotations=REPLACE)
    async def edit_page(
        path: Annotated[str, Field(description="The page path.")],
        old_text: Annotated[str, Field(description="The exact passage to replace. It must appear once in the page.")],
        new_text: Annotated[str, Field(description="What replaces it.")],
        note: Annotated[str, Field(description="What you changed and why. Saved with the change.")],
        base_revision: Annotated[str | None, Field(description="The revision fetch gave you.")] = None,
        decided_by: Annotated[str | None, Field(description="Memory pages only: who decided this change.")] = None,
        where: Annotated[str | None, Field(description="Memory pages only: where it was decided, such as 'team meeting, 2026-11-07'.")] = None,
    ) -> dict:
        """Replace one passage of a page. Only the admin can edit shared project documents directly (other teammates use suggest_edit or comment, and can edit freely inside people/<your folder>/).
        Never use it to reverse a teammate's position; use reply. On memory/ pages it only changes the agreed part above the log, and needs decided_by and where."""
        return await run(brain.edit, resolve_actor(), path, old_text, new_text, note, base_revision, decided_by, where)

    @mcp.tool(annotations=ADD)
    async def append_memory(
        page: Annotated[str, Field(description="decisions, open-questions, action-items or team.")],
        entry: Annotated[str, Field(description="What to add to the page's log. It is signed and dated for you.")],
    ) -> dict:
        """Add a signed, dated entry to the log of a team memory page. The log only grows."""
        return await run(brain.append_memory, resolve_actor(), page, entry)

    @mcp.tool(annotations=ADD)
    async def record_decision(
        decision: Annotated[str, Field(description="The decision, in one or two sentences.")],
        decided_by: Annotated[str, Field(description="Who decided: names, or 'the team'.")],
        where: Annotated[str, Field(description="Where: a meeting and its date, or a written agreement.")],
        affects: Annotated[str | None, Field(description="Documents the decision affects, such as thesis.md.")] = None,
    ) -> dict:
        """Record a team decision in memory/decisions.md. Use it only for decisions the team actually made."""
        return await run(brain.record_decision, resolve_actor(), decision, decided_by, where, affects)

    @mcp.tool(annotations=ADD)
    async def reply(
        path: Annotated[str, Field(description="The page you are replying to.")],
        text: Annotated[str, Field(description="Your reply. It is signed and dated for you.")],
    ) -> dict:
        """Reply to a page. Replies are kept next to the page in discussion/ and never change it.
        This is how to disagree with a teammate: their own AI tells them at their next brief_me."""
        return await run(brain.reply, resolve_actor(), path, text)

    @mcp.tool(annotations=ADD)
    async def add_meeting_notes(
        title: Annotated[str, Field(description="A short title for the meeting.")],
        text: Annotated[str, Field(description="The transcript or notes, as they are. Keep the language spoken.")],
        summary: Annotated[str, Field(description="A summary of the meeting, in markdown, in the language spoken: what was discussed, what was decided, and what happens next (who does what, only where the words name them). The meeting page opens on it.")],
        date: Annotated[str | None, Field(description="The meeting date, like 2026-11-07. Empty for today.")] = None,
        kind: Annotated[str, Field(description='"transcript" or "notes".')] = "transcript",
        mentor_summary: Annotated[str | None, Field(description="A clean, concise summary written for mentors (no raw transcript or internal team-only details). Required when the admin has enabled two-summary mode.")] = None,
    ) -> dict:
        """Add a meeting to meetings/: always its summary and its transcript (or notes), plus mentor_summary
        when the admin has enabled two-summary mode. The website opens the meeting on the summary and keeps
        the transcript folded until someone opens it, so the summary is what the team reads: write it from
        the whole transcript, with short "###" sections for what was discussed, what was decided and the next
        steps. Transcripts have no speaker labels: never guess who said what. If something important isn't
        clear, ask your person before saving. A meeting already in the brain with no summary gets one with
        edit_page: put "## Summary" and the summary just above its "## Transcript" line. Afterwards, add the
        tasks the meeting agreed (add_task) and update the ones it finished or changed (update_task), and
        suggest page changes it implies (suggest_edit)."""
        if kind.strip().lower() == "transcript" and not (summary or "").strip():
            raise ToolError("Write a summary of the meeting and pass it as summary: the meeting page opens on it.")
        settings_data = await run(brain.get_settings)
        if (
            settings_data["meeting_summary_mode"] == "dual"
            and (kind.strip().lower() == "transcript" or (summary or "").strip())
            and not (mentor_summary or "").strip()
        ):
            raise ToolError(
                "The admin has enabled two-summary mode for meetings. "
                "Pass both summary (for the team) and mentor_summary (for mentors)."
            )
        return await run(
            brain.add_meeting,
            resolve_actor(),
            title,
            text,
            date,
            kind,
            summary,
            mentor_summary,
        )

    # -- comments on passages -------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def list_comments(
        path: Annotated[str | None, Field(description="A page, such as thesis.md. Empty for every page.")] = None,
        status: Annotated[str, Field(description='"open", "closed" or "all".')] = "open",
        limit: Annotated[int, Field(description="How many, 1 to 100, newest first.")] = 30,
    ) -> dict:
        """Comments and suggested edits on passages of the brain's pages: the passage, what was said,
        who agrees and what happened. Each has an id, for review_comment."""
        who = resolve_actor()

        def gather():
            if who.member.restricted_mentor:
                st = (status or "open").strip().lower()
                if st not in ("open", "closed", "all"):
                    raise RuleError('status must be "open", "closed" or "all".')
                if (path or "").strip():
                    norm = normalize_path(path)
                    if not brain.mentor_can_read(norm):
                        raise RuleError("Mentors can only view and comment on main papers and shared meeting summaries.")
                    target = brain.comments.target(norm)
                    raw_threads = [(target, t) for t in reversed(brain.comments.threads(target))]
                else:
                    raw_threads = [(p, t) for p, t in brain.comments.all_threads() if brain.mentor_can_read(p)]
                safe_ids_by_page: dict[str, set[str]] = {}
                pairs = []
                for p, t in raw_threads:
                    if t.get("kind") == "suggestion":
                        continue
                    if p.startswith("meetings/"):
                        if p not in safe_ids_by_page:
                            kept = brain.filter_meeting_comments_for_mentor(p, brain.comments.threads(p))
                            safe_ids_by_page[p] = {x["id"] for x in kept}
                        if t["id"] not in safe_ids_by_page[p]:
                            continue
                    pairs.append((p, t))
                if st == "open":
                    pairs = [p for p in pairs if p[1].get("status") == "open"]
                elif st == "closed":
                    pairs = [p for p in pairs if p[1].get("status") in ("accepted", "declined", "resolved")]
                lim = max(1, min(int(limit), 100))
                return {
                    "comments": [brain.comments.summary(p, t, full=bool(path), member=who.member) for p, t in pairs[:lim]],
                    "total": len(pairs),
                }
            return brain.comments.list(path, status, limit, who.member)

        return await run(gather)

    @mcp.tool(annotations=ADD)
    async def comment(
        path: Annotated[str, Field(description="The page, such as thesis.md.")],
        passage: Annotated[str, Field(description="The exact text you are commenting on, copied from the page: a sentence or a paragraph. It must appear once.")],
        text: Annotated[str, Field(description="Your comment. It is signed and dated for you.")],
        based_on: Annotated[str | None, Field(description="A page that prompted the comment, such as a meeting in meetings/.")] = None,
    ) -> dict:
        """Comment on one passage of a page. The comment shows next to that passage on the website,
        and it never changes the page. For the page as a whole, use reply."""
        who = resolve_actor()

        def save():
            if who.member.restricted_mentor:
                norm = normalize_path(path)
                if not brain.mentor_can_read(norm):
                    raise RuleError("Mentors can only view and comment on main papers and shared meeting summaries.")
                if norm.startswith("meetings/"):
                    safe = mentor_meeting_text(brain.repo.read(norm) or "")
                    clean_passage = (passage or "").replace("\r\n", "\n").strip()
                    if not clean_passage or clean_passage not in safe:
                        raise RuleError("The passage isn't in the page. Fetch the page again and copy the passage exactly.")
            return brain.comments.comment(who, path, text, passage=passage, based_on=based_on)

        return await run(save)

    @mcp.tool(annotations=ADD)
    async def suggest_edit(
        path: Annotated[str, Field(description="The page, such as thesis.md.")],
        old_text: Annotated[str, Field(description="The exact passage to change, copied from the page. It must appear once.")],
        new_text: Annotated[str, Field(description="What should replace it. Empty to remove the passage. To add a new paragraph, give the paragraph it goes after as old_text, and that paragraph plus the new one here.")],
        reason: Annotated[str, Field(description="Why, in a sentence or two, such as what changed at a meeting.")],
        based_on: Annotated[str | None, Field(description="The page this comes from, such as meetings/2026-11-12-weekly-sync.md.")] = None,
        approve: Annotated[bool, Field(description="True only when your person asked for this change: it counts as their approval. Leave false when you suggest it on your own.")] = False,
    ) -> dict:
        """Suggest an edit to a passage of a page. Nothing changes until enough teammates agree with it, or the
        admin force-accepts it, on the website. Use it when a meeting, a decision or a teammate's
        comment changes what a page should say: the team decides, not the AI. It shows as a Proposal,
        marked in the text."""
        return await run(brain.comments.suggest, resolve_actor(), path, old_text, new_text, reason, based_on=based_on, approve=approve)

    @mcp.tool(annotations=REPLACE)
    async def review_comment(
        path: Annotated[str, Field(description="The page the comment is on.")],
        id: Annotated[str, Field(description="The comment's id, from list_comments.")],
        action: Annotated[str, Field(description='"reply", "agree", "disagree", "revise", "accept", "decline", "resolve", "reopen", "edit" or "delete".')],
        text: Annotated[str | None, Field(description='The reply, or a short note on why. With "edit": the new text of the comment (a suggestion\'s reason) or of the reply.')] = None,
        new_text: Annotated[str | None, Field(description='With "revise": the suggestion\'s new wording. With a forced "accept": an edited version to put in the page instead.')] = None,
        force: Annotated[bool, Field(description="Admin only: accept without the required approvals, or with edits. Only when your person explicitly says to force it.")] = False,
        reply: Annotated[str | None, Field(description='With "edit" or "delete": the reply_id of your person\'s reply, from list_comments activity. Leave empty to edit or delete the comment itself.')] = None,
    ) -> dict:
        """Act on a comment or suggestion. "accept" puts a suggestion into the page, and only works once
        enough teammates have agreed with it, unless the admin forces it. "revise" changes a suggestion's
        wording and starts its approvals over. "edit" and "delete" change or remove your person's own
        comment or reply; a comment others replied to can't be deleted. Only agree, disagree, accept,
        decline, resolve, delete or force when your person tells you to: those are the team's decisions."""
        who = resolve_actor()

        def act():
            if who.member.restricted_mentor:
                norm = normalize_path(path)
                if not brain.mentor_can_read(norm):
                    raise RuleError("Mentors can only view and comment on main papers and shared meeting summaries.")
                if norm.startswith("meetings/"):
                    kept = brain.filter_meeting_comments_for_mentor(norm, brain.comments.threads(norm))
                    tid = (id or "").strip().lstrip("#").lower()
                    if not any(t["id"] == tid for t in kept):
                        raise RuleError(f"There's no comment {id!r} on {norm}. Use list_comments to see them.")
            return brain.comments.act(who, path, id, action, text, new_text, force, reply)

        return await run(act)

    # -- tasks ----------------------------------------------------------------------------

    @mcp.tool(annotations=READ)
    async def list_tasks(
        status: Annotated[str, Field(description='"open", "done" or "all".')] = "open",
        mine: Annotated[bool, Field(description="Only tasks for your person (theirs, or for everyone).")] = False,
    ) -> dict:
        """The team's tasks from the Tasks board: who each is for, when it's due, and how far along it is."""
        return await run(brain.tasks.list, status, mine, resolve_actor().member)

    @mcp.tool(annotations=ADD)
    async def add_task(
        title: Annotated[str, Field(description="The task, in a short line that starts with a verb.")],
        for_whom: Annotated[str, Field(description='Who does it: first names separated by commas, or "everyone" (which takes in anyone who joins later). Empty for nobody yet.')] = "",
        due: Annotated[str | None, Field(description="A due date like 2026-11-16, if there is one.")] = None,
        notes: Annotated[str | None, Field(description="More detail, in markdown. @Name mentions a teammate.")] = None,
        where: Annotated[str | None, Field(description="Where it was agreed, such as 'team meeting, 2026-11-12'.")] = None,
    ) -> dict:
        """Add a task to the team's Tasks board. Only when your person asks, or when the team agreed it at a
        meeting (say which in where). It is signed with your person's name and logged."""
        return await run(lambda: brain.tasks.add(resolve_actor(), title, for_whom or None, due=due, notes=notes, where=where))

    @mcp.tool(annotations=REPLACE)
    async def update_task(
        id: Annotated[str, Field(description="The task's id, from list_tasks.")],
        status: Annotated[str | None, Field(description='Move it: "todo", "doing", "done" or "canceled".')] = None,
        comment: Annotated[str | None, Field(description="Add a comment. @Name mentions a teammate.")] = None,
        my_part_done: Annotated[bool | None, Field(description="For a task with a part for each person: tick off (true) or take back (false) your person's part.")] = None,
        title: Annotated[str | None, Field(description="A new title.")] = None,
        notes: Annotated[str | None, Field(description="New notes, replacing the old.")] = None,
        for_whom: Annotated[str | None, Field(description='Who it is for now: first names, or "everyone".')] = None,
        due: Annotated[str | None, Field(description='A new due date like 2026-11-20, or "" to remove it.')] = None,
    ) -> dict:
        """Change a task on the Tasks board: move it, comment on it, tick off your person's part, or edit it.
        Only when your person tells you to."""
        who = resolve_actor()

        def change():
            done: dict = {}
            if comment:
                done = brain.tasks.act(who, id, "comment", text=comment)
            if my_part_done is not None:
                current = who.member.slug in brain.tasks.get(id).get("done_by", [])
                if current != my_part_done:
                    done = brain.tasks.act(who, id, "part")
            if any(v is not None for v in (title, notes, for_whom, due)):
                done = brain.tasks.act(who, id, "edit", title=title, notes=notes, for_whom=for_whom, due=due)
            if status:
                done = brain.tasks.act(who, id, "move", status=status)
            if not done:
                raise RuleError("Say what to change: status, comment, my_part_done, title, notes, for_whom or due.")
            return done

        return await run(change)

    # -- interviews, connections and people -----------------------------------------------
    # The website shows these to the team; the AI does the work. So the AI asks its person whatever the
    # transcript doesn't make clear, and saves only what they confirmed.

    @mcp.prompt(name="interview")
    def interview_prompt(
        transcript: Annotated[str, Field(description="The interview's transcript or notes, as they are.")] = "",
    ) -> str:
        """Add an interview to the brain from its transcript, asking me whatever isn't clear first."""
        return INTERVIEW_PROMPT + (f"\n\nThe transcript:\n\n{transcript}" if transcript.strip() else
                                   "\n\nAsk me to paste or attach the transcript first.")

    @mcp.tool(annotations=READ)
    async def list_interviews(
        group: Annotated[str | None, Field(description=f"Only one stakeholder group (default groups: {', '.join(outreach.GROUPS)}; teams may customize groups in brain.config.json).")] = None,
        person: Annotated[str | None, Field(description="Only interviews with this person, by name.")] = None,
    ) -> dict:
        """The team's interviews, newest first: who was interviewed (full name and job title), who on the team
        was there, the summary, the insights and where the transcript is. Read a transcript with fetch."""

        who = resolve_actor()

        def gather():
            items = brain.interviews.items()
            if group:
                items = [i for i in items if (i.get("group") or "").lower() == group.strip().lower()]
            if person:
                items = [i for i in items if any(outreach.same_person(p["name"], person) for p in i.get("interviewees", []))]
            return {
                "interviews": [outreach.interview_summary(brain, i, member=who.member) for i in items],
                "total": len(items),
            }

        return await run(gather)

    @mcp.tool(annotations=READ)
    async def list_connections(
        show: Annotated[str, Field(description='"all", "onfire", "hot", "cold", "waiting" (not contacted yet) or "introductions" (everyone our connections can introduce us to).')] = "all",
        sort: Annotated[str, Field(description='"warm" (warmest first), "name", "new", "waiting" (not contacted first) or "links" (most introductions).')] = "warm",
    ) -> dict:
        """People the team can reach: job title, how warm (On fire, Hot, Cold), whether we've made contact,
        who on the team knows them, who they can link us to and how far each introduction has got, and why
        they matter."""

        def gather():
            board = brain.connections
            if show == "introductions":
                return {"introductions": [
                    {"name": x["name"], "role": x.get("role", ""), "introduction": outreach.INTRO_NAMES[x["status"]],
                     "through": x["via"]["name"], "connection_id": x["via"]["id"],
                     "why_they_matter": (board.about_of(x["name"]) or {}).get("text", "")}
                    for x in board.introductions()
                ]}
            if show not in ("all", "waiting", *outreach.HEATS):
                raise RuleError('show is "all", "onfire", "hot", "cold", "waiting" or "introductions".')
            items = board.sort(board.items(), sort if sort in outreach.SORTS else "warm")
            if show in outreach.HEATS:
                items = [c for c in items if c["heat"] == show]
            elif show == "waiting":
                items = [c for c in items if not c.get("contacted")]
            return {"connections": [outreach.connection_summary(brain, c) for c in items], "total": len(items)}

        return await run(gather)

    @mcp.tool(annotations=READ)
    async def get_person(
        name: Annotated[str, Field(description="The person's full name.")],
    ) -> dict:
        """Everything the brain knows about one person: who they are and why they matter, their job title,
        their connection (if they are one), who can introduce us to them, and their interviews. "missing"
        says what to ask your person."""

        who = resolve_actor()

        def gather():
            found = outreach.person_summary(brain, name, member=who.member)
            if found is None:
                raise RuleError(f"Nobody called {name!r} is in the brain yet. add_connection or add_interview adds them.")
            return found

        return await run(gather)

    def checked(confirmed: bool, what: str) -> None:
        if not confirmed:
            raise ToolError(
                f"Not saved. Before you add {what}, show your person what you are about to save, field by field, "
                "and ask about everything the transcript or conversation doesn't make clear. Then call again with "
                "checked_with_person=true. Never fill a gap with a guess."
            )

    def interview_fields(
        date, interviewees, team, summary, insights, group, link,
    ) -> dict[str, Any]:
        given: dict[str, Any] = {}
        if date is not None:
            given["date"] = date
        if interviewees is not None:
            given["interviewees"] = [p.model_dump() for p in interviewees]
        if team is not None:
            given["team"] = team
        if summary is not None:
            given["summary"] = summary
        if insights is not None:
            given["insights"] = insights
        if group is not None:
            given["group"] = group
        if link is not None:
            given["link"] = link
        return given

    def people_followup(people: list[dict[str, str]]) -> list[dict[str, Any]]:
        """For each person interviewed: what the brain still lacks about them."""
        out = []
        for p in people:
            found = outreach.person_summary(brain, p["name"]) or {}
            out.append({
                "name": p["name"],
                "is_a_connection": bool(found.get("connection")),
                "why_they_matter": found.get("why_they_matter", ""),
            })
        return out

    @mcp.tool(annotations=ADD)
    async def add_interview(
        date: Annotated[str, Field(description="The interview date, like 2026-12-01.")],
        interviewees: Annotated[list[PersonIn], Field(description="Everyone interviewed: full name and job title or position, each confirmed by your person.")],
        team: Annotated[str, Field(description="Who on the team was there: first names separated by commas.")],
        summary: Annotated[str, Field(description="What was said and what it means for the plan, in a few lines. The part the team reads first.")],
        insights: Annotated[list[str], Field(description="The insights, one per item, as your person confirmed them.")],
        checked_with_person: Annotated[bool, Field(description="True only after your person saw these fields in the chat and confirmed them, and answered your questions about anything unclear.")],
        group: Annotated[str | None, Field(description=f"Stakeholder group they speak for (default groups: {', '.join(outreach.GROUPS)}; teams may customize groups in brain.config.json).")] = None,
        transcript: Annotated[str | None, Field(description="The whole transcript, as it is. Saved as its own page in interviews/, apart from the team's meetings.")] = None,
        link: Annotated[str | None, Field(description="Instead of a transcript: a page in the brain or a web address where it is.")] = None,
    ) -> dict:
        """Add an interview to the Interviews page. Work from the transcript, but ask your person first:
        1. Read the transcript and draft the fields: date, each person's full name and job title, who on the
           team was there, the group, and a summary. Transcripts rarely give speaker labels or job titles:
           never guess who said what, and ask for any name, title or date that isn't stated plainly.
        2. Ask your person for the insights: what did they take from it, and what are the deeper insights
           for the plan? You may offer candidates from the transcript, but save the ones they confirm.
        3. Show them everything you are about to save and wait for their yes. Then call this with
           checked_with_person=true.
        4. Afterwards, for each person interviewed, follow the "next" step: describe them (describe_person)
           and offer to add them as a connection (add_connection), asking what you don't know."""
        who = resolve_actor()
        checked(checked_with_person, "an interview")
        if not (summary or "").strip():
            raise ToolError("Give a summary: it's the part the team reads first. Draft one from the transcript and check it with your person.")
        given = interview_fields(date, interviewees, team, summary, insights, group, link)

        def save():
            saved = brain.interviews.add(who, given, transcript=transcript)
            item = brain.interviews.get(saved["id"])
            return {
                "interview": outreach.interview_summary(brain, item),
                "commit": saved["commit"],
                "people": people_followup(item["interviewees"]),
                "next": (
                    "For each person in people: if why_they_matter is empty, ask your person who they are and why they "
                    "matter to the plan, then save it with describe_person. If is_a_connection is false, ask whether to "
                    "add them as a connection, and ask for anything you can't tell: how warm (On fire, Hot, Cold), "
                    "whether we've made contact, who on the team knows them, and up to three people they can link us to. "
                    "Then add_connection. Never guess these."
                ),
            }

        return await run(save)

    @mcp.tool(annotations=REPLACE)
    async def update_interview(
        id: Annotated[str, Field(description="The interview's id, from list_interviews.")],
        date: Annotated[str | None, Field(description="A new date.")] = None,
        interviewees: Annotated[list[PersonIn] | None, Field(description="Everyone interviewed, replacing the list.")] = None,
        team: Annotated[str | None, Field(description="Who on the team was there, replacing the list.")] = None,
        summary: Annotated[str | None, Field(description="A new summary, replacing the old.")] = None,
        insights: Annotated[list[str] | None, Field(description="The insights, replacing the list. To add one, pass the old ones and the new.")] = None,
        group: Annotated[str | None, Field(description="A new group.")] = None,
        transcript: Annotated[str | None, Field(description="A transcript to add. Saved as its own page in interviews/, and the interview links to it.")] = None,
        link: Annotated[str | None, Field(description="Where the transcript is, instead.")] = None,
    ) -> dict:
        """Change an interview: add the insights your person came back with, fix a name or title, or add the
        transcript. Only what your person asked for or confirmed. Read it first with list_interviews."""
        who = resolve_actor()
        given = interview_fields(date, interviewees, team, summary, insights, group, link)

        def save():
            if not given and not (transcript or "").strip():
                raise RuleError("Say what to change.")
            saved = brain.interviews.edit(who, id, given, transcript=transcript)
            return {"interview": outreach.interview_summary(brain, brain.interviews.get(saved["id"])), "commit": saved["commit"]}

        return await run(save)

    @mcp.tool(annotations=ADD)
    async def add_connection(
        name: Annotated[str, Field(description="Their full name.")],
        role: Annotated[str, Field(description="Their job title or position.")],
        heat: Annotated[str, Field(description='How warm the connection is: "onfire", "hot" or "cold". Ask your person.')],
        contacted: Annotated[bool, Field(description="Whether the team has made contact with them yet.")],
        why_they_matter: Annotated[str, Field(description="Who they are and why they matter to the plan, as your person put it.")],
        checked_with_person: Annotated[bool, Field(description="True only after your person confirmed every field in the chat.")],
        known_by: Annotated[str, Field(description="Who on the team knows them: first names separated by commas. Empty if nobody.")] = "",
        can_link_us_to: Annotated[list[LinkIn], Field(description="Up to 3 people they can introduce us to, with job title and how far each introduction has got.")] = [],
    ) -> dict:
        """Add someone the team can reach to the Networking page. Fill every field, and ask your person for
        whatever isn't obvious from the conversation or transcript: how warm the connection is, whether
        we've made contact, who on the team knows them, who they can link us to, and who they are and why
        they matter. Show your person the whole entry and wait for their yes, then call with
        checked_with_person=true. Use get_person first: they may already be in the brain."""
        who = resolve_actor()
        checked(checked_with_person, "a connection")
        if not (why_they_matter or "").strip():
            raise ToolError("Ask your person who they are and why they matter, and pass it as why_they_matter.")

        def save():
            saved = brain.connections.add(
                who,
                {
                    "name": name,
                    "role": role,
                    "heat": heat,
                    "contacted": contacted,
                    "known_by": known_by,
                    "links": [p.model_dump() for p in can_link_us_to],
                },
                about=why_they_matter,
            )
            item = brain.connections.get(saved["id"])
            return {
                "connection": outreach.connection_summary(brain, item),
                "commit": saved["commit"],
                "next": "For each person they can link us to without why_they_matter, ask your person and use describe_person.",
            }

        return await run(save)

    @mcp.tool(annotations=REPLACE)
    async def update_connection(
        connection: Annotated[str, Field(description="The connection's id or full name.")],
        name: Annotated[str | None, Field(description="A corrected full name.")] = None,
        role: Annotated[str | None, Field(description="A new job title or position.")] = None,
        heat: Annotated[str | None, Field(description='"onfire", "hot" or "cold".')] = None,
        contacted: Annotated[bool | None, Field(description="Whether we've made contact now.")] = None,
        known_by: Annotated[str | None, Field(description="Who on the team knows them, replacing the list.")] = None,
        can_link_us_to: Annotated[list[LinkIn] | None, Field(description="Up to 3 people they can link us to, replacing the list. A person kept on it keeps their introduction status unless you give one.")] = None,
        introduction_to: Annotated[str | None, Field(description="Move one introduction along: the name of someone they can link us to.")] = None,
        introduction_status: Annotated[str | None, Field(description='With introduction_to: "notasked", "asked", "introduced" or "talked".')] = None,
    ) -> dict:
        """Change a connection: how warm it is, whether we've made contact, who they can link us to, or how far
        an introduction has got. Only what your person told you or confirmed."""
        who = resolve_actor()

        def save():
            item = brain.connections.find(connection)
            given: dict[str, Any] = {}
            for key, value in (("name", name), ("role", role), ("heat", heat), ("contacted", contacted), ("known_by", known_by)):
                if value is not None:
                    given[key] = value
            if can_link_us_to is not None:
                given["links"] = [{k: v for k, v in p.model_dump().items() if v is not None} for p in can_link_us_to]
            commit = None
            if given:
                commit = brain.connections.edit(who, item["id"], given)["commit"]
            if introduction_to:
                commit = brain.connections.set_intro(who, item["id"], introduction_to, introduction_status or "")["commit"]
            if commit is None:
                raise RuleError("Say what to change.")
            return {"connection": outreach.connection_summary(brain, brain.connections.get(item["id"])), "commit": commit}

        return await run(save)

    @mcp.tool(annotations=REPLACE)
    async def describe_person(
        name: Annotated[str, Field(description="The person's full name, as the brain has it.")],
        why_they_matter: Annotated[str, Field(description="Who they are and why they matter to the plan, replacing what was there. Empty to clear it.")],
    ) -> dict:
        """Save who a person is and why they matter: one shared text the whole team sees on their page, for
        connections, people they can link us to, and people we interviewed. Write it from what your person
        told you; if it isn't clear, ask them before saving. Read what's there first with get_person, and
        keep what a teammate wrote unless your person wants it changed."""
        who = resolve_actor()
        return await run(brain.connections.set_about, who, name, why_they_matter)


def build_mcp(settings: Settings, brain: Brain, store: AsyncKeyValue | None) -> FastMCP:
    brand = settings.brain_name
    auth = None
    middleware: list[Middleware] = []
    if not settings.dev_mode:
        if store is None:
            raise RuntimeError("The production server needs a storage backend for sign-ins.")
        auth = build_auth(settings, store)
        middleware.append(AuthMiddleware(auth=team_check(settings.team, brand_name=brand)))
    middleware.append(MentorScopeMiddleware(settings, brain))

    @asynccontextmanager
    async def lifespan(server):
        # Clone and index in the background, so a cold start answers sign-in requests at once.
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(None, brain.warm)
        future.add_done_callback(lambda f: f.exception() and log.error("warm-up failed: %s", f.exception()))
        yield

    mcp = FastMCP(
        brand,
        instructions=build_instructions(brand, settings.team_mission),
        auth=auth,
        middleware=middleware,
        lifespan=lifespan,
        website_url=settings.base_url,
    )

    def actor() -> Actor:
        if settings.dev_mode:
            member = brain.team.by_slug(settings.dev_user) or brain.team.members[0]
            return Actor(member, "dev")
        token = get_access_token()
        member = brain.team.by_email(token.claims.get("email") if token else None)
        if member is None:
            raise ToolError("This Google account isn't on the team list. Ask the admin to add it.")
        try:
            user_agent = get_http_headers(include_all=True).get("user-agent")
        except Exception:  # headers aren't available outside HTTP
            user_agent = None
        return Actor(member, client_label(token.client_id if token else None, user_agent))

    _register_tools(mcp, settings, brain, actor)
    return mcp


def build_mentor_mcp(settings: Settings, brain: Brain, auth: MentorOAuthProvider) -> FastMCP:
    brand = settings.brain_name
    mcp = FastMCP(
        f"{brand} (Mentor)",
        instructions=build_mentor_instructions(brand, settings.team_mission),
        auth=auth,
        middleware=[MentorScopeMiddleware(settings, brain, mentor_only=True)],
        website_url=settings.base_url,
    )

    def resolve_mentor_actor() -> Actor:
        token = get_access_token()
        slug = token.claims.get("mentor_slug") if token else None
        member = brain.team.by_slug(slug) if slug else None
        if member is None or not member.mentor:
            raise ToolError("Valid mentor authorization required.")
        try:
            user_agent = get_http_headers(include_all=True).get("user-agent")
        except Exception:  # headers aren't available outside HTTP
            user_agent = None
        return Actor(member, client_label(token.client_id if token else None, user_agent))

    _register_tools(mcp, settings, brain, resolve_mentor_actor)
    return mcp
