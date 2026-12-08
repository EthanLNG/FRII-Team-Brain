"""The brain's website: sign in with Google, connect your AI, read, search, reply, add a meeting."""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse, urlsplit

import httpx
from fastmcp import FastMCP
from google.auth import exceptions as google_exceptions
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from markupsafe import Markup, escape
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.templating import Jinja2Templates

from . import comments, outreach, reading, ui
from .brain import (
    DEFAULT_INTERVIEW_GROUPS,
    DEFAULT_INTERVIEW_PURPOSE,
    Actor,
    Brain,
    mentor_meeting_text,
    plain,
    summary_of,
)
from .config import Member, Settings
from .onboarding import ONBOARDING_COMMAND
from .rules import MENTOR_NO, ConflictError, RuleError, area, folder_owner, normalize_path
from .search import title_of
from .state import RateLimiter, client_ip
from .tasks import STATUS_NAMES

GOOGLE_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
MAX_UPLOAD = 3_000_000
MAX_WEBHOOK = 5_000_000
STATIC = Path(__file__).with_name("static")
STATIC_FILES = {
    "brain.css": "text/css",
    "brain.js": "text/javascript",
    "onboarding.js": "text/javascript",
    "neurons.js": "text/javascript",
    "favicon.svg": "image/svg+xml",
    # Self-hosted fonts with Hebrew, subset to Latin and Hebrew. Licences: static/FONTS-OFL.txt.
    "rubik.woff2": "font/woff2",
    "rubik-italic.woff2": "font/woff2",
    "fredoka.woff2": "font/woff2",
    "playpen.woff2": "font/woff2",
}
ASSET_VERSION = hashlib.sha1(b"".join((STATIC / n).read_bytes() for n in STATIC_FILES)).hexdigest()[:10]
# The stylesheet and script shrink to a quarter when gzipped, so they're packed once, at start.
STATIC_GZIP = {n: gzip.compress((STATIC / n).read_bytes(), 9, mtime=0) for n in STATIC_FILES if n.endswith((".css", ".js"))}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; font-src 'self'; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}
SENSITIVE_HEADERS = {
    **SECURITY_HEADERS,
    "Referrer-Policy": "no-referrer",
}
# Reading pages in web/ are whole HTML pages with their own scripts, maintained directly in the
# repository. They open sandboxed, in an origin of their own, so their scripts can't act on the website
# or its sign-in. Fonts come from Google Fonts. Only the website itself may show them in a frame.
READING_PAGE_HEADERS = {
    "Content-Security-Policy": (
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox; default-src 'none'; "
        "script-src 'unsafe-inline'; style-src 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src data: https:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    # The browser asks every time, and gets "not modified" while its copy is still the page at HEAD.
    "Cache-Control": "private, no-cache",
    "Vary": "Accept-Encoding",
}
# Every reading page gets a small script that, inside the website's frame, puts a comment button on each
# paragraph that comes from the page's text. See reading_comments.js.
READING_SCRIPT = "<script>\n" + (Path(__file__).parent / "reading_comments.js").read_text(encoding="utf-8") + "</script>\n"
READING_SCRIPT_VERSION = hashlib.sha1(READING_SCRIPT.encode("utf-8")).hexdigest()[:6]


def with_reading_script(page: str) -> str:
    """The reading page with the comments script just before its </body>, or at its end."""
    at = page.lower().rfind("</body>")
    return page + READING_SCRIPT if at < 0 else page[:at] + READING_SCRIPT + page[at:]


# The page that shows a reading page inside the website's shell may frame the website's own pages, nothing else.
# The frame itself is sandboxed too (see reading_frame.html), so the reading page stays in an opaque origin.
FRAME_SHELL_HEADERS = {
    **SECURITY_HEADERS,
    "Content-Security-Policy": SECURITY_HEADERS["Content-Security-Policy"] + "; frame-src 'self'",
}
_FALLBACK_COLOURS = ("blue", "cyan", "indigo", "slate")
_FALLBACK_ARTS = ("summit", "kite", "lightbulb", "clipboard")


def slug_for_brand(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-") or "team-brain"


def _iso_timestamp(iso: str | None) -> float:
    if not iso:
        return 0.0
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def is_reading_page(path: str) -> bool:
    return path.startswith("web/") and path.endswith(".html") and ".." not in path


def accepts_gzip(request: Request) -> bool:
    """The browser takes gzipped responses (all of them do, unless they say gzip;q=0)."""
    for part in request.headers.get("accept-encoding", "").split(","):
        coding, _, params = part.partition(";")
        if coding.strip().lower() == "gzip":
            return not re.fullmatch(r"\s*q\s*=\s*0(\.0*)?\s*", params)
    return False


def not_modified(request: Request, etag: str) -> bool:
    """The browser already has this version (it sent the same ETag back)."""
    sent = request.headers.get("if-none-match", "")
    return etag in (t.strip() for t in sent.split(",")) or sent.strip() == "*"


def subtitles_to_text(raw: str) -> str:
    """Turn a .vtt or .srt file into plain lines of speech."""
    out = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s == "WEBVTT" or s.isdigit() or "-->" in s or s.startswith(("NOTE", "STYLE", "REGION")):
            continue
        out.append(re.sub(r"</?c[^>]*>|<\d\d:[^>]*>", "", s))
    return "\n".join(out)


CONNECT_PROMPT = """\
Connect yourself to my team's shared workspace, {brand_name}. It's a remote MCP server with Google sign-in:

{url}

If you already have the brain's tools (brief_me, brain_rules), you're connected: skip to the handoff instructions after sign-in below. If the server is already added but I haven't signed in, skip adding it and just help me sign in.

Otherwise, do whichever of these fits you:

- If you can run commands on my computer (Claude Code, Codex, Gemini CLI, Cursor's agent), add the server yourself, then tell me how to sign in:
  - Claude Code: run `claude mcp add --transport http --scope user {server_slug} {url}`, so the brain works in every folder. Then I type /mcp, choose {server_slug} and sign in. If {server_slug} isn't listed there yet, I start a new session first.
  - Codex: run `codex mcp add {server_slug} --url {url}`, then `codex mcp login {server_slug}`.
  - Cursor: add "{server_slug}": {{"url": "{url}"}} under "mcpServers" in ~/.cursor/mcp.json, then sign in from Cursor's MCP settings.
  - Anything else: use your own way of adding a remote (streamable HTTP) MCP server with OAuth.
- If you're a chat app that can't add connectors itself (Claude on the web, desktop or phone, or ChatGPT), walk me through it one step at a time:
  - Claude: Settings > Connectors > Add custom connector. Name it "{brand_name}", paste the address, choose Connect.
  - ChatGPT: in Settings, open the connectors (apps) section, turn on Developer mode under the advanced settings (needs Plus or Pro), then create a connector with the address and OAuth sign-in.

When it asks me to sign in, I use the Google account that's on the team list. Google may say the app "hasn't been verified"; that's expected, I choose Continue.

After sign-in succeeds, tell me to start a new chat with {brand_name} enabled and paste the following exact text. Put it in its own fenced code block so I can copy it:

{onboarding_command}

Do not run brief_me or the welcome tour in this setup chat. In the new chat, this onboarding request calls brief_me with show_intro=true and brain_rules, greets me by my signed-in name, and shows the workspace's superpowers and practical examples. If my app offers the onboarding MCP prompt, I can choose that instead. Follow the brain's rules from then on.
"""

MENTOR_CONNECT_PROMPT = """\
Connect yourself to {brand_name} as a mentor. It's a remote MCP server with OAuth sign-in:

{url}

If you already have the brain's tools (brief_me, brain_rules), you're connected: skip to the handoff instructions after sign-in below. If the server is already added but I haven't signed in, skip adding it and just help me sign in.

Otherwise, do whichever of these fits you:

- If you can run commands on my computer (Claude Code, Codex, Gemini CLI, Cursor's agent), add the server yourself, then tell me how to sign in:
  - Claude Code: run `claude mcp add --transport http --scope user {server_slug} {url}`, so the brain works in every folder. Then I type /mcp, choose {server_slug} and sign in. If {server_slug} isn't listed there yet, I start a new session first.
  - Codex: run `codex mcp add {server_slug} --url {url}`, then `codex mcp login {server_slug}`.
  - Cursor: add "{server_slug}": {{"url": "{url}"}} under "mcpServers" in ~/.cursor/mcp.json, then sign in from Cursor's MCP settings.
  - Anything else: add a remote (streamable HTTP) MCP server with OAuth sign-in using the address above.
- If you're a chat app that can't add connectors itself (Claude on the web, desktop or phone, or ChatGPT), walk me through it one step at a time:
  - Claude: Settings > Connectors > Add custom connector. Name it "{brand_name}", paste the address above, and choose Connect.
  - ChatGPT: in Settings, open the connectors (apps) section, turn on Developer mode under advanced settings (needs Plus or Pro), then create a connector with the address above and OAuth sign-in.

When it asks me to sign in, my browser opens {brand_name} to approve the connection (or enter my personal one-time mentor code). That one-time code is automatically disabled as soon as the connection succeeds, while you stay signed in via OAuth.

After sign-in succeeds, tell me to start a new chat with {brand_name} enabled and paste the following exact text. Put it in its own fenced code block so I can copy it:

{onboarding_command}

Do not run brief_me or the welcome tour in this setup chat. In the new chat, this onboarding request calls brief_me with show_intro=true, reads the team's main papers, greets me by my name, and explains the plan, mentor materials, and what is visible to mentors. Follow the brain's rules from then on.
"""

_TASK_BOARD_FRAGMENT = """\
{% import "_tasks.html" as tk with context %}
<div class="board" aria-label="The board">
  {% for col in columns %}
  <section class="column col-{{ col.key }}" data-status="{{ col.key }}" aria-label="{{ col.name }}">
    <header class="column-head"><span class="dot" aria-hidden="true"></span><h2>{{ col.name }}</h2><span class="tag count" data-count="{{ col.tasks|length }}" data-more="{{ col.more or 0 }}">{{ col.tasks|length }}{% if col.more %}+{{ col.more }}{% endif %}</span></header>
    <div class="column-cards">
      {% for t in col.tasks %}{{ tk.card(t) }}{% else %}<p class="column-empty">{{ "Nothing here. Drag a card in, or add a task." if col.key != "done" else "Done tasks land here." }}</p>{% endfor %}
      {% if col.more %}<a class="column-more" href="?{{ 'who=' ~ show ~ '&' if show != 'all' }}done=all">Show {{ col.more }} more</a>{% endif %}
    </div>
  </section>
  {% endfor %}
</div>
"""

_TASK_CANCELED_FRAGMENT = """\
{% if canceled %}
<details class="canceled-tasks">
  <summary>{{ icon("x", 14) }}{{ canceled|length }} canceled task{{ "s" if canceled|length != 1 }}</summary>
  <ul>{% for t in canceled %}<li><a href="/tasks/{{ t.id }}" data-task-open dir="auto">{{ t.title }}</a></li>{% endfor %}</ul>
</details>
{% endif %}
"""

_TASK_SHEET_FRAGMENT = """\
{% import "_tasks.html" as tk with context %}
<article class="paper task-sheet {{ t.status }}" id="task-{{ t.id }}" data-id="{{ t.id }}">
  <header class="task-sheet-head">
    <span class="tag status-tag {{ t.status }}">{{ t.status_name }}</span>
    {% if t.due %}<span class="due {{ t.due_state }}">{{ icon("calendar", 14) }}{{ t.due_label }}</span>{% endif %}
    <span class="muted small">Added by {{ t.by }} · {{ t.at|ago }}</span>
    <button type="button" class="btn small task-close">{{ icon("check", 16) }}Done</button>
  </header>

  <section class="task-main">
    <h1 class="task-heading" dir="auto">{{ t.title }}</h1>
    <p class="task-facts">
      <span>{{ icon("users", 15) }}For {{ t.for_names }}</span>
      {% if t.where %}<span>{{ icon("flag", 15) }}Agreed: {{ t.where }}</span>{% endif %}
    </p>
    {% if t.notes %}<div class="prose task-notes-full" dir="auto">{{ md(t.notes) }}</div>{% else %}<p class="muted small task-notes-empty">No notes.</p>{% endif %}
  </section>

  {% if t.can_move %}
  <form method="post" action="/tasks/act" class="task-move" aria-label="Move the task">
    {{ tk.hidden(t, "task") }}<input type="hidden" name="action" value="move">
    {% for key, name in [("todo", "To do"), ("doing", "In progress"), ("done", "Done")] %}
    <button class="move-btn {{ key }}{{ ' on' if t.status == key }}" name="status" value="{{ key }}"{{ ' disabled aria-current=true' if t.status == key }}>{{ name }}</button>
    {% endfor %}
    {% if t.status != "canceled" %}<button class="move-btn canceled" name="status" value="canceled" title="Nobody needs to do it any more">{{ icon("x", 14) }}Cancel task</button>
    {% else %}<button class="move-btn on canceled" disabled>Canceled</button>{% endif %}
  </form>
  {% endif %}

  {% if t.shared and t.parts_total %}
  <section class="task-parts" data-done="{{ t.parts_done }}" data-total="{{ t.parts_total }}">
    <div class="task-section-label">Everyone's part <span>{{ t.parts_done }} of {{ t.parts_total }} done</span></div>
    <ul class="parts">
      {% for p in t.people %}<li class="{{ 'done' if p.done }}" data-slug="{{ p.slug }}">{{ avatar(p.name, "sm") }}<span>{{ p.name }}</span><span class="part-state">{% if p.done %}{{ icon("check", 14) }}Done{% else %}Not yet{% endif %}</span></li>{% endfor %}
    </ul>
    {% if t.can_part %}
    <form method="post" action="/tasks/act">{{ tk.hidden(t, "task") }}<input type="hidden" name="action" value="part">
      <button class="btn small{{ ' ghost' if t.my_part_done }}">{{ icon("check", 16) }}{{ "Take back my part" if t.my_part_done else "Mark my part done" }}</button>
    </form>
    {% endif %}
  </section>
  {% elif t.can_take %}
  <form method="post" action="/tasks/act" class="task-take">{{ tk.hidden(t, "task") }}<input type="hidden" name="action" value="take">
    <button class="btn small ghost">{{ icon("plus", 16) }}Take it</button>
  </form>
  {% endif %}

  {% if t.can_edit %}
  <details class="task-edit-box">
    <summary class="chip">{{ icon("edit", 15) }}Edit the task</summary>
    <form method="post" action="/tasks/act" class="task-form task-edit">
      {{ tk.hidden(t, "task") }}<input type="hidden" name="action" value="edit">
      <input type="text" name="title" class="task-title-input" dir="auto" required maxlength="200" value="{{ t.title }}" aria-label="The task">
      <div class="task-form-row">
        <div><div class="label-like">Who it's for</div>{{ tk.for_chips(members, t["for"], t.id) }}</div>
        <div class="task-form-small"><label for="due-{{ t.id }}">Due</label><input type="date" id="due-{{ t.id }}" name="due" value="{{ t.due or '' }}"></div>
      </div>
      <label for="notes-{{ t.id }}">Notes <span class="hint">@Name mentions a teammate</span></label>
      <textarea id="notes-{{ t.id }}" name="notes" dir="auto" data-mentions placeholder="What done looks like, links, who to ask.">{{ t.notes }}</textarea>
      <label for="where-{{ t.id }}">Where it was agreed</label>
      <input type="text" id="where-{{ t.id }}" name="where" dir="auto" maxlength="300" value="{{ t.where or '' }}" placeholder="Team meeting, 12 Nov">
      <p class="form-actions"><button class="btn small" type="submit">{{ icon("check", 16) }}Save changes</button></p>
    </form>
  </details>
  {% endif %}

  <section class="task-talk">
    <div class="task-section-label">Comments <span data-comment-count>{{ t.comments|length }}</span></div>
    <ol class="t-events">
      {% for c in t.comments %}
      <li class="t-event">{{ avatar(c.by, "sm") }}<div class="grow"><div class="t-event-head"><strong>{{ c.by }}</strong>{% if c.via != "the website" %} <span class="via">via {{ c.via }}</span>{% endif %}<span class="when">{{ c.at|ago }}</span></div><div class="prose t-text" dir="auto">{{ md(c.text) }}</div></div></li>
      {% else %}
      <li class="muted small task-comments-empty">No comments yet.</li>
      {% endfor %}
    </ol>
    <form method="post" action="/tasks/act" class="t-form">{{ tk.hidden(t, "task") }}<input type="hidden" name="action" value="comment">
      <textarea name="text" dir="auto" required data-mentions placeholder="Comment, ask, or @mention someone..." aria-label="Your comment"></textarea>
      <button class="btn small" type="submit">{{ icon("send", 16) }}Comment</button>
    </form>
  </section>

  <details class="task-activity">
    <summary>{{ icon("history", 14) }}Activity</summary>
    <ol>
      {% for a in t.activity|reverse %}
      <li><strong>{{ a.by }}</strong>
        {% if a.type == "created" %}added the task
        {% elif a.type == "moved" %}moved it to {{ {"todo": "To do", "doing": "In progress", "done": "Done", "canceled": "Canceled"}[a.to] }}{% if a.auto %} (everyone had done their part){% endif %}
        {% elif a.type == "assigned" %}changed who it's for
        {% elif a.type == "part-done" %}did their part
        {% elif a.type == "part-undone" %}took back their part
        {% elif a.type == "edited" %}{{ a.what }}
        {% endif %}
        <span class="muted">· {{ a.at|ago }}{% if a.via and a.via != "the website" %} · via {{ a.via }}{% endif %}</span></li>
      {% endfor %}
    </ol>
  </details>
</article>
"""


TAG_SPLIT = re.compile(r"(<[^>]+>)")
MENTION = re.compile(r"(?<![\w@&])@([A-Za-z\u0590-\u05FF][\w\u0590-\u05FF-]*)")


def mark_mentions(html: str, handles: dict[str, str]) -> str:
    """Wrap @mentions of teammates (and @everyone) in <span class="mention" data-who="slug">."""
    parts = TAG_SPLIT.split(html)
    for i in range(0, len(parts), 2):
        parts[i] = MENTION.sub(
            lambda m: f'<span class="mention" data-who="{handles[m.group(1).lower()]}">@{m.group(1)}</span>'
            if m.group(1).lower() in handles else m.group(0),
            parts[i],
        )
    return "".join(parts)


def highlight(text: str, query: str) -> Markup:
    """Escape a snippet and mark the query's words in it."""
    safe = str(escape(text))
    words = sorted({w for w in re.findall(r"[\w\u0590-\u05FF]{2,}", query)}, key=len, reverse=True)
    if words:
        pattern = re.compile("(" + "|".join(re.escape(w) for w in words) + ")", re.IGNORECASE)
        safe = pattern.sub(r"<mark>\1</mark>", safe)
    return Markup(safe)


def safe_back(value: str | None, fallback: str = "/") -> str:
    """Where a form or login redirects: a relative path on this site, nothing else."""
    if not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return fallback
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return fallback
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc:
        return fallback
    return value


def register_portal(mcp: FastMCP, brain: Brain, settings: Settings) -> None:
    templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))
    markdown = reading.new_markdown()
    callback_url = f"{settings.base_url}/portal/callback"
    mentor_login_limiter = RateLimiter(20, 300)
    env = templates.env

    def current_handles() -> dict[str, str]:
        handles: dict[str, str] = {"everyone": "everyone", "all": "everyone", "team": "everyone"}
        for m in brain.team.members:
            handles[m.name.split()[0].lower()] = m.slug
            handles[m.slug.lower()] = m.slug
        return handles

    def current_team_list() -> list[dict[str, str]]:
        items = [
            {"name": m.name + (" (mentor)" if m.mentor else ""), "first": m.name.split()[0], "slug": m.slug}
            for m in brain.team.members
        ]
        items.append({"name": "Everyone", "first": "everyone", "slug": "everyone"})
        return items

    env.globals.update(
        team_list=current_team_list(),
        icon=ui.icon,
        avatar=ui.avatar,
        file_icon=ui.file_icon,
        folder_style=ui.folder_style,
        quote=quote,
        highlight=highlight,
        md=lambda text: Markup(mark_mentions(markdown.render(text or ""), current_handles())),
        md_inline=lambda text: Markup(mark_mentions(markdown.renderInline(text or ""), current_handles())),
        asset_version=ASSET_VERSION,
        papers=(),
    )
    env.filters.update(ui.make_filters(settings.timezone))
    task_board_tpl = env.from_string(_TASK_BOARD_FRAGMENT)
    task_canceled_tpl = env.from_string(_TASK_CANCELED_FRAGMENT)
    task_sheet_tpl = env.from_string(_TASK_SHEET_FRAGMENT)

    def paper_catalog() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        """All shared main papers: configured papers plus papers/*.md/.txt, with root .md fallback."""
        cfg = brain.workspace_config()
        configured = cfg["papers"]
        existing: list[dict[str, Any]] = []
        seen: set[str] = set()
        for p in configured:
            if brain.repo.exists(p["path"]) and p["path"] not in seen:
                seen.add(p["path"])
                existing.append(dict(p))
        for path in brain.folder_paper_paths():
            if path not in seen:
                seen.add(path)
                stem = Path(path).stem.replace("-", " ").replace("_", " ").strip().title() or path
                idx = len(existing)
                existing.append(
                    {
                        "path": path,
                        "nav": stem,
                        "icon": "book",
                        "kicker": "Shared paper",
                        "about": "",
                        "colour": _FALLBACK_COLOURS[idx % len(_FALLBACK_COLOURS)],
                        "art": _FALLBACK_ARTS[idx % len(_FALLBACK_ARTS)],
                        "draft": False,
                        "optional": False,
                    }
                )
        if not existing:
            fallback_paths = sorted(
                p
                for p in brain.repo.tracked_files()
                if "/" not in p and p.endswith(".md") and p not in ("BRAIN.md", "CLAUDE.md", "README.md")
            )
            for idx, path in enumerate(fallback_paths):
                stem = Path(path).stem.replace("-", " ").replace("_", " ").strip().title() or path
                existing.append(
                    {
                        "path": path,
                        "nav": stem,
                        "icon": "book",
                        "kicker": "Main paper",
                        "about": "",
                        "colour": _FALLBACK_COLOURS[idx % len(_FALLBACK_COLOURS)],
                        "art": _FALLBACK_ARTS[idx % len(_FALLBACK_ARTS)],
                        "draft": False,
                        "optional": False,
                    }
                )
        num = 0
        for item in existing:
            if not item.get("optional"):
                num += 1
                item["num"] = num
            else:
                item.pop("num", None)
        return existing, {item["path"]: item for item in existing}

    def workspace_render_context() -> dict[str, Any]:
        try:
            cfg = brain.workspace_config()
            dynamic_papers, _ = paper_catalog()
        except Exception:
            return {
                "brand_name": settings.brain_name,
                "brand_slug": slug_for_brand(settings.brain_name),
                "brand_tagline": settings.team_tagline,
                "brand_mission": settings.team_mission,
                "interview_purpose": DEFAULT_INTERVIEW_PURPOSE,
                "all_groups": DEFAULT_INTERVIEW_GROUPS,
                "papers": [],
            }
        return {
            "brand_name": cfg["name"],
            "brand_slug": slug_for_brand(cfg["name"]),
            "brand_tagline": cfg["tagline"],
            "brand_mission": cfg["mission"],
            "interview_purpose": cfg["interview_purpose"],
            "all_groups": tuple(cfg["interview_groups"]),
            "papers": dynamic_papers,
        }

    async def member_of(request: Request) -> Member | None:
        email = request.session.get("email")
        if email:
            member = settings.team.by_email(email)
            if member is not None:
                return await brain.mentors.live_member(member, base_team=settings.team)
        mslug = request.session.get("mentor_slug")
        mver = request.session.get("mentor_code_version")
        if mslug:
            member = await brain.mentors.resolve_session_mentor(mslug, mver, base_team=settings.team)
            if member is None:
                request.session.pop("mentor_slug", None)
                request.session.pop("mentor_code_version", None)
                return None
            return member
        if settings.dev_mode:  # someone with no email yet, signed in by /dev-login
            dev_slug = request.session.get("dev_slug")
            if dev_slug:
                await brain.mentors.refresh()
                return brain.team.by_slug(dev_slug)
        return None

    def csrf(request: Request) -> str:
        token = request.session.get("csrf")
        if not token:
            token = request.session["csrf"] = secrets.token_urlsafe(24)
        return token

    async def call(fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    async def render(
        request: Request,
        name: str,
        status: int = 200,
        headers: dict[str, str] = SECURITY_HEADERS,
        **context: Any,
    ) -> Response:
        if "member" not in context:
            context["member"] = await member_of(request)
        who = context["member"]
        context.setdefault("section", "")
        if who is not None:
            if "nav" not in context:
                try:
                    context["nav"] = await call(brain.nav_counts, who)
                except Exception:
                    context["nav"] = {}
            context["me_json"] = {
                "name": who.name,
                "first": who.name.split()[0],
                "slug": who.slug,
                "admin": who.admin,
                "mentor": who.mentor,
                "restricted_mentor": who.restricted_mentor,
                "avatar": str(ui.avatar(who.name)),
            }
        ws = await call(workspace_render_context)
        context.setdefault("brand_name", ws["brand_name"])
        context.setdefault("brand_slug", ws["brand_slug"])
        context.setdefault("brand_tagline", ws["brand_tagline"])
        context.setdefault("brand_mission", ws["brand_mission"])
        context.setdefault("interview_purpose", ws["interview_purpose"])
        context.setdefault("all_groups", ws["all_groups"])
        context.setdefault("papers", ws["papers"])
        context.update(
            settings=settings,
            csrf=csrf(request),
            today=brain.today(),
            team_list=current_team_list(),
        )
        response = templates.TemplateResponse(request, name, context, status_code=status)
        response.headers.update(headers)
        return response

    def reading_twin(path: str) -> str | None:
        """A top-level page's interactive reading page in web/ with the same name, if there is one."""
        if not path.endswith(".md") or "/" in path:
            return None
        twin = f"web/{path[:-3]}.html"
        return twin if brain.repo.exists(twin) else None

    async def message(
        request: Request,
        title: str,
        text: str,
        status: int = 400,
        *,
        member: Member | None = None,
    ) -> Response:
        extra = {"member": member} if member is not None else {}
        return await render(request, "message.html", status, title=title, text=text, **extra)

    async def mentor_blocked(request: Request, who: Member) -> Response:
        return await message(
            request,
            "Team only",
            "This section is only for team members.",
            status=403,
            member=who,
        )

    async def signed_in(request: Request) -> Member | Response:
        member = await member_of(request)
        if member is None:
            return RedirectResponse(f"/login?next={quote(request.url.path)}", status_code=303)
        return member

    async def form_with_csrf(request: Request):
        form = await request.form(max_part_size=MAX_UPLOAD)
        if not secrets.compare_digest(str(form.get("csrf", "")), csrf(request)):
            return None
        return form

    gzipped_pages: dict[str, tuple[str, bytes]] = {}  # reading page -> (revision, its gzipped text)

    # -- sign-in ------------------------------------------------------------------------------

    @mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
    async def health(request: Request) -> Response:
        return PlainTextResponse("ok")

    @mcp.custom_route("/preview/mcp-sign-in", methods=["GET", "POST"], include_in_schema=False)
    async def preview_mcp_sign_in(request: Request) -> Response:
        """A clickable design preview, available only in local development."""
        if not settings.dev_mode:
            return PlainTextResponse("Not found", status_code=404)
        from fastmcp.server.auth.oauth_proxy.ui import create_consent_html
        from starlette.responses import HTMLResponse
        from .auth import theme_consent_response, welcome_response

        try:
            brand_name = (await call(brain.workspace_config))["name"]
        except Exception:
            brand_name = settings.brain_name
        if request.method == "POST":
            form = await request.form()
            if not secrets.compare_digest(str(form.get("csrf_token", "")), csrf(request)):
                return PlainTextResponse("Invalid preview form", status_code=400)
            if form.get("action") == "approve":
                return welcome_response("/connect", preview=True, brand_name=brand_name)
            return RedirectResponse("/preview/mcp-sign-in", status_code=303)
        html = create_consent_html(
            client_id="https://chatgpt.com/oauth/codex/client.json", client_name="Codex",
            redirect_uri="http://127.0.0.1/callback", scopes=["openid", "email"],
            txn_id="design-preview", csrf_token=csrf(request), server_name=brand_name,
            server_website_url="/", is_cimd_client=True, cimd_domain="chatgpt.com",
        )
        response = theme_consent_response(HTMLResponse(html), preview=True, brand_name=brand_name)
        response.headers["cache-control"] = "no-store"
        return response

    @mcp.custom_route("/github/push", methods=["POST"], include_in_schema=False)
    async def github_push(request: Request) -> Response:
        """GitHub's webhook on the brain repo: someone pushed, so catch up now, and reads never wait for
        GitHub. Signed with the shared secret, so only GitHub can call it."""
        secret = settings.github_webhook_secret
        if not secret:
            return PlainTextResponse("Not found", status_code=404)
        raw_length = request.headers.get("content-length")
        if raw_length is not None:
            if not raw_length.isdigit() or int(raw_length) > MAX_WEBHOOK:
                return PlainTextResponse("Too big", status_code=413)
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > MAX_WEBHOOK:
                return PlainTextResponse("Too big", status_code=413)
            chunks.append(chunk)
        body = b"".join(chunks)
        signed = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(request.headers.get("x-hub-signature-256", ""), signed):
            return PlainTextResponse("Wrong signature", status_code=401)
        event = request.headers.get("x-github-event", "")
        if event == "ping":
            return PlainTextResponse("pong")
        try:
            push = json.loads(body) if event == "push" else {}
        except ValueError:
            return PlainTextResponse("Not JSON", status_code=400)
        if push.get("ref") != f"refs/heads/{settings.branch}":
            return PlainTextResponse("Not the brain's branch: nothing to do")
        changed = await call(brain.repo.catch_up, str(push.get("after") or ""))
        return PlainTextResponse("Caught up" if changed else "Already up to date")

    @mcp.custom_route("/login", methods=["GET"], include_in_schema=False)
    async def login(request: Request) -> Response:
        nxt = safe_back(request.query_params.get("next"), "/")
        if settings.dev_mode:
            return RedirectResponse(f"/dev-login?next={quote(nxt)}", status_code=303)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(24)
        request.session["oauth"] = {"state": state, "verifier": verifier, "next": nxt}
        params = {
            "client_id": settings.google_client_id,
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "openid email",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return RedirectResponse(f"{GOOGLE_AUTHORIZE}?{urlencode(params)}", status_code=303)

    @mcp.custom_route("/portal/callback", methods=["GET"], include_in_schema=False)
    async def callback(request: Request) -> Response:
        pending = request.session.pop("oauth", None)
        if request.query_params.get("error"):
            return await message(request, "Sign-in cancelled", "Google didn't sign you in. Try again from the home page.")
        if not pending or not secrets.compare_digest(request.query_params.get("state", ""), pending["state"]):
            return await message(request, "Sign-in expired", "That sign-in link expired. Start again from the home page.")
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                token_response = await client.post(
                    GOOGLE_TOKEN,
                    data={
                        "code": request.query_params.get("code", ""),
                        "client_id": settings.google_client_id,
                        "client_secret": settings.google_client_secret,
                        "redirect_uri": callback_url,
                        "grant_type": "authorization_code",
                        "code_verifier": pending["verifier"],
                    },
                )
            token_data = token_response.json() if token_response.status_code == 200 else {}
        except (ValueError, httpx.HTTPError):
            return await message(
                request,
                "Sign-in unavailable",
                "Could not reach Google to confirm your sign-in. Try again.",
                status=502,
            )
        if token_response.status_code != 200 or not isinstance(token_data, dict) or "id_token" not in token_data:
            return await message(request, "Sign-in failed", "Google didn't confirm the sign-in. Try again.", status=401)
        try:
            claims = await call(
                google_id_token.verify_oauth2_token,
                token_data["id_token"],
                google_requests.Request(),
                settings.google_client_id,
            )
        except (ValueError, httpx.HTTPError, google_exceptions.GoogleAuthError):
            return await message(
                request,
                "Sign-in failed",
                "Google sign-in token could not be verified. Try again.",
                status=401,
            )
        member = settings.team.by_email(claims.get("email"))
        if claims.get("email_verified") not in (True, "true", "True") or member is None:
            return await message(
                request,
                "Not on the team list",
                "This Google account isn't on the team list. Ask the admin to add it.",
                status=403,
            )
        member = await brain.mentors.live_member(member, base_team=settings.team)
        request.session.clear()
        request.session["email"] = member.email
        await call(brain.ensure_person_folder, Actor(member, "the website"))
        return RedirectResponse(safe_back(pending.get("next"), "/"), status_code=303)

    @mcp.custom_route("/mentor-login", methods=["POST"], include_in_schema=False)
    async def mentor_login(request: Request) -> Response:
        if not mentor_login_limiter.allow(client_ip(request)):
            return PlainTextResponse(
                "Too many sign-in attempts. Please wait a few minutes and try again.",
                status_code=429,
                headers=SECURITY_HEADERS,
            )
        form = await request.form()
        session_csrf = str(request.session.get("csrf") or "")
        sent_csrf = str(form.get("csrf") or "")
        if not session_csrf or not sent_csrf or not secrets.compare_digest(sent_csrf, session_csrf):
            return PlainTextResponse(
                "Invalid or missing security token. Reload the sign-in page and try again.",
                status_code=400,
                headers=SECURITY_HEADERS,
            )
        code = str(form.get("code", "")).strip()
        hit = await brain.mentors.claim_web_code(code, base_team=settings.team)
        if hit is None:
            if not settings.dev_mode:
                await asyncio.sleep(0.35)
            return await render(
                request,
                "landing.html",
                status=401,
                member=None,
                mentor_error="That one-time mentor code is invalid or has already been used. Ask the admin for a new code.",
            )
        member, rec = hit
        request.session.clear()
        request.session["mentor_slug"] = rec["slug"]
        request.session["mentor_code_version"] = rec["access_version"]
        csrf(request)
        if not member.restricted_mentor:
            await call(brain.ensure_person_folder, Actor(member, "the website"))
        return RedirectResponse("/", status_code=303)

    @mcp.custom_route("/dev-login", methods=["GET"], include_in_schema=False)
    async def dev_login(request: Request) -> Response:
        if not settings.dev_mode:
            return PlainTextResponse("Not found", status_code=404)
        await brain.mentors.refresh()
        member = brain.team.by_slug(request.query_params.get("as")) or (brain.team.members[0] if brain.team.members else None)
        if member is None:
            return PlainTextResponse("No team members configured", status_code=500)
        request.session.pop("mentor_slug", None)
        request.session.pop("mentor_code_version", None)
        request.session["email"] = member.email
        request.session["dev_slug"] = member.slug
        await call(brain.ensure_person_folder, Actor(member, "the website"))
        nxt = safe_back(request.query_params.get("next"), "/")
        return RedirectResponse(nxt, status_code=303)

    @mcp.custom_route("/logout", methods=["GET"], include_in_schema=False)
    async def logout(request: Request) -> Response:
        request.session.clear()
        return RedirectResponse("/", status_code=303)

    # -- pages ----------------------------------------------------------------------------------

    @mcp.custom_route("/static/{name}", methods=["GET"], include_in_schema=False)
    async def static(request: Request) -> Response:
        name = request.path_params["name"]
        if name not in STATIC_FILES:
            return PlainTextResponse("Not found", status_code=404)
        if settings.dev_mode:
            return FileResponse(STATIC / name, media_type=STATIC_FILES[name], headers={"Cache-Control": "no-store"})
        if name.endswith(".woff2"):
            cache = "public, max-age=2592000"
        elif request.query_params.get("v") == ASSET_VERSION:
            # Pages link to /static/<name>?v=<hash of the files>, so a changed file gets a new address
            # and the browser can keep this one for good.
            cache = "public, max-age=31536000, immutable"
        else:
            cache = "no-cache"
        headers = {"Cache-Control": cache}
        if name in STATIC_GZIP:
            etag = f'"{ASSET_VERSION}-{name}-gz"'
            headers.update({"Vary": "Accept-Encoding", "ETag": etag})
            if accepts_gzip(request):
                if not_modified(request, etag):
                    return Response(status_code=304, headers=headers)
                return Response(STATIC_GZIP[name], media_type=STATIC_FILES[name], headers={**headers, "Content-Encoding": "gzip"})
            del headers["ETag"]  # FileResponse sets its own for the plain file
        return FileResponse(STATIC / name, media_type=STATIC_FILES[name], headers=headers)

    @mcp.custom_route("/favicon.ico", methods=["GET"], include_in_schema=False)
    async def favicon(request: Request) -> Response:
        return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})

    def gather_papers() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        changes = brain.last_changes()
        catalog, _ = paper_catalog()
        starred = set(brain.get_settings().get("starred_papers", []))
        all_papers: list[dict[str, Any]] = []
        for spec in catalog:
            path = spec["path"]
            card = brain.page_card(path, changes)
            about = spec.get("about") or card["summary"]
            all_papers.append(
                {
                    **card,
                    **spec,
                    "path": path,
                    "title": card["title"],
                    "summary": card["summary"],
                    "about": about,
                    "words": card["words"],
                    "when": card["when"],
                    "ts": _iso_timestamp(card["when"]),
                    "by": card["by"],
                    "starred": path in starred,
                    "interactive": bool(reading_twin(path)),
                    "draft": bool(spec.get("draft", False)),
                    "kicker": spec.get("kicker", ""),
                    "in_folder": path.startswith("papers/"),
                }
            )
        all_papers.sort(key=lambda p: (not p["starred"], -p["ts"], p["title"].lower(), p["path"].lower()))
        return all_papers, []

    @mcp.custom_route("/", methods=["GET"], include_in_schema=False)
    async def home(request: Request) -> Response:
        member = await member_of(request)
        if member is None:
            return await render(request, "landing.html", member=None)

        try:  # The first brief_me marks the person's AI as connected.
            ai_connected = bool((await brain.people.get(member.slug)).get("last_brief"))
        except Exception:
            ai_connected = False

        if member.restricted_mentor:
            cards, extras = await call(gather_papers)
            materials = await call(brain.mentor_materials)
            return await render(
                request,
                "mentor_home.html",
                member=member,
                section="home",
                ai_connected=ai_connected,
                papers_count=len(cards) + len(extras),
                materials_count=len(materials),
            )

        def gather():
            stats = brain.stats()
            open_tasks = brain.tasks.open_tasks()
            return {
                "stats": stats,
                "nav": {**stats, **brain.nav_counts(member)},
                "meetings": brain.meetings(member=member),
                "documents": brain.documents(),
                "memory": brain.memory_overview(),
                "changes": brain.whats_new(None, 12),
                "people": brain.people_overview(),
                "tasks": sorted(
                    (task_view(t, member) for t in open_tasks if brain.tasks.visible_to(t, member)),
                    key=lambda v: (not v["mine"] or v["my_part_done"], v.get("due") or "9999"),
                ),
            }

        data = await call(gather)
        return await render(request, "home.html", member=member, section="home", ai_connected=ai_connected, **data)

    @mcp.custom_route("/meetings", methods=["GET"], include_in_schema=False)
    async def meetings(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        return await render(
            request,
            "meetings.html",
            member=who,
            section="meetings",
            meetings=await call(brain.meetings, member=who),
        )

    @mcp.custom_route("/memory", methods=["GET"], include_in_schema=False)
    async def memory_page(request: Request) -> Response:
        """The team memory has no screen of its own: its pages are in All pages, under memory/."""
        return RedirectResponse("/browse/memory", status_code=301)

    @mcp.custom_route("/people", methods=["GET"], include_in_schema=False)
    async def people(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await mentor_blocked(request, who)
        return await render(request, "people.html", member=who, section="people", people=await call(brain.people_overview))

    @mcp.custom_route("/papers", methods=["GET"], include_in_schema=False)
    async def papers(request: Request) -> Response:
        """Shared folder for the team's main papers, with starred papers pinned first."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        all_papers, extras = await call(gather_papers)
        starred_count = sum(1 for p in all_papers if p["starred"])
        return await render(
            request,
            "papers.html",
            member=who,
            section="papers",
            papers_list=all_papers,
            starred_count=starred_count,
            cards=all_papers,
            extras=extras,
        )

    @mcp.custom_route("/papers/new", methods=["POST"], include_in_schema=False)
    async def new_paper(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await failed(
                request,
                "Team only",
                "This section is only for team members.",
                status=403,
                member=who,
            )
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        title = str(form.get("title", "")).strip()
        text = str(form.get("content", ""))
        note = str(form.get("note", ""))
        upload = form.get("file")
        if upload is not None and getattr(upload, "filename", ""):
            fname = upload.filename.strip()
            if not fname.lower().endswith((".md", ".txt")):
                return await failed(
                    request,
                    "Unsupported file",
                    "Only .md and .txt files can be uploaded to Main papers.",
                    member=who,
                )
            raw_bytes = (await upload.read())[:MAX_UPLOAD]
            if raw_bytes.strip():
                text = raw_bytes.decode("utf-8", errors="replace")
                if not title:
                    first_h1 = next(
                        (ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ") and ln[2:].strip()),
                        "",
                    )
                    title = first_h1 or Path(fname).stem.replace("-", " ").replace("_", " ").strip().title()
        try:
            saved = await call(brain.add_paper, Actor(who, "the website"), title, text, note)
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Paper not saved", str(exc), member=who)
        return done(request, f"/page/{quote(saved['saved'])}")

    @mcp.custom_route("/papers/star", methods=["POST"], include_in_schema=False)
    async def star_paper(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await failed(
                request,
                "Team only",
                "This section is only for team members.",
                status=403,
                member=who,
            )
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        path = str(form.get("path", "")).strip()
        back = safe_back(str(form.get("back", "")), "/papers")
        try:
            res = await call(brain.toggle_paper_star, Actor(who, "the website"), path)
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Not saved", str(exc), member=who)
        return done(
            request,
            back,
            ok=True,
            path=res["path"],
            starred=res["starred"],
            starred_papers=res["starred_papers"],
        )

    @mcp.custom_route("/mentor-materials", methods=["GET"], include_in_schema=False)
    async def mentor_materials_page(request: Request) -> Response:
        """Briefs, notes, and files shared directly with mentors."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        materials = await call(brain.mentor_materials)
        return await render(
            request,
            "mentor_materials.html",
            member=who,
            section="mentor-materials",
            materials=materials,
        )

    @mcp.custom_route("/mentor-materials/new", methods=["POST"], include_in_schema=False)
    async def new_mentor_material(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await failed(
                request,
                "Team only",
                "This section is only for team members.",
                status=403,
                member=who,
            )
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        title = str(form.get("title", "")).strip()
        text = str(form.get("content", ""))
        note = str(form.get("note", ""))
        upload = form.get("file")
        if upload is not None and getattr(upload, "filename", ""):
            fname = upload.filename.strip()
            if not fname.lower().endswith((".md", ".txt")):
                return await failed(
                    request,
                    "Unsupported file",
                    "Only .md and .txt files can be uploaded to Mentor materials.",
                    member=who,
                )
            raw_bytes = (await upload.read())[:MAX_UPLOAD]
            if raw_bytes.strip():
                text = raw_bytes.decode("utf-8", errors="replace")
        try:
            saved = await call(brain.add_mentor_material, Actor(who, "the website"), title, text, note)
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Material not saved", str(exc), member=who)
        return done(request, f"/page/{quote(saved['saved'])}")

    @mcp.custom_route("/connect", methods=["GET"], include_in_schema=False)
    async def connect(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        cfg = await call(brain.workspace_config)
        brand_name = cfg["name"]
        server_slug = slug_for_brand(brand_name)
        team_prompt = CONNECT_PROMPT.format(
            url=settings.mcp_url,
            onboarding_command=ONBOARDING_COMMAND,
            brand_name=brand_name,
            server_slug=server_slug,
        )
        if who.mentor:
            rec = await brain.mentors.record_for(who.slug, base_team=settings.team, force=True)
            mentor_mcp_url = f"{settings.base_url}/mentor/mcp"
            code_status = rec["status"] if rec else "revoked"
            mentor_code = rec["code"] if (rec and rec.get("code") and not rec.get("code_ai_used")) else ""
            ai_connected = bool(rec and rec.get("ai_connected"))
            mentor_prompt = (
                MENTOR_CONNECT_PROMPT.format(
                    url=mentor_mcp_url,
                    onboarding_command=ONBOARDING_COMMAND,
                    brand_name=brand_name,
                    server_slug=server_slug,
                )
                if mentor_code
                else (team_prompt if who.email else "")
            )
            return await render(
                request,
                "mentor_connect.html",
                headers=SENSITIVE_HEADERS,
                member=who,
                section="connect",
                mentor_mcp_url=mentor_mcp_url,
                mentor_code=mentor_code,
                code_status=code_status,
                ai_connected=ai_connected,
                mentor_prompt=mentor_prompt,
                prompt=mentor_prompt,
                has_google_email=bool(who.email),
                full_access=bool(who.full_access),
                mcp_url=settings.mcp_url,
                onboarding_command=ONBOARDING_COMMAND,
            )
        return await render(
            request,
            "connect.html",
            headers=SENSITIVE_HEADERS,
            member=who,
            section="connect",
            prompt=team_prompt,
        )

    def enriched_listing(folder: str) -> dict[str, Any]:
        listing = brain.list_pages(folder)
        changes = brain.last_changes()
        pages = []
        for p in listing["pages"]:
            card = brain.page_card(p["path"], changes)
            card["locked"] = area(p["path"]) == "protected"
            pages.append(card)
        listing["pages"] = sorted(pages, key=lambda c: (c["locked"], c["path"].endswith("README.md"), c["title"].lower()))
        order = ["papers", "meetings", "mentor-materials", "memory", "people", "discussion", "materials", "data", "web"]
        listing["folders"].sort(key=lambda f: (order.index(f["path"]) if f["path"] in order else 99, f["path"]))
        return listing

    async def browse_folder(request: Request, folder: str) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await mentor_blocked(request, who)
        try:
            listing = await call(enriched_listing, folder)
        except RuleError as exc:
            return await message(request, "Not found", str(exc), status=404, member=who)
        return await render(request, "browse.html", member=who, section="pages", listing=listing)

    @mcp.custom_route("/browse", methods=["GET"], include_in_schema=False)
    async def browse_root(request: Request) -> Response:
        return await browse_folder(request, "")

    @mcp.custom_route("/browse/{folder:path}", methods=["GET"], include_in_schema=False)
    async def browse(request: Request) -> Response:
        return await browse_folder(request, request.path_params["folder"])

    # -- admin settings -------------------------------------------------------------------------

    @mcp.custom_route("/settings", methods=["GET"], include_in_schema=False)
    async def settings_page(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if not who.admin:
            return await message(request, "Admin only", "Only admins can open brain settings.", status=403, member=who)
        brain_settings = await call(brain.get_settings)
        meetings_list = await call(brain.meetings)
        materials_count = len(await call(brain.mentor_materials))
        mentors = await brain.mentors.list_mentors(settings.team, force=True)
        return await render(
            request,
            "settings.html",
            headers=SENSITIVE_HEADERS,
            member=who,
            section="settings",
            brain_settings=brain_settings,
            meetings=meetings_list,
            materials_count=materials_count,
            mentors=mentors,
            base_url=settings.base_url,
            notice=request.query_params.get("notice", ""),
        )

    @mcp.custom_route("/settings/summary-mode", methods=["POST"], include_in_schema=False)
    async def settings_summary_mode(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if not who.admin:
            return await failed(request, "Admin only", "Only admins can change brain settings.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        mode = str(form.get("mode") or form.get("summary_mode") or "").strip().lower()
        try:
            await call(brain.update_settings, Actor(who, "the website"), meeting_summary_mode=mode)
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Not saved", str(exc), member=who)
        return done(request, "/settings?notice=Summary+mode+updated", ok=True, mode=mode)

    @mcp.custom_route("/settings/meeting-visibility", methods=["POST"], include_in_schema=False)
    async def settings_meeting_visibility(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if not who.admin:
            return await failed(request, "Admin only", "Only admins can change meeting visibility.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        path = str(form.get("path", "")).strip()
        visible = str(form.get("visible", "")).strip().lower() in ("1", "true", "yes", "on")
        back = safe_back(str(form.get("back", "")), "/settings")
        try:
            await call(brain.set_meeting_mentor_visibility, Actor(who, "the website"), path, visible)
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Not saved", str(exc), member=who)
        return done(request, back, ok=True, mentor_visible=visible)

    @mcp.custom_route("/settings/mentors/add", methods=["POST"], include_in_schema=False)
    async def settings_mentors_add(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if not who.admin:
            return await failed(request, "Admin only", "Only admins can manage mentors.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        name = str(form.get("name", ""))
        note = str(form.get("note", ""))
        full_access = str(form.get("full_access", "")).strip().lower() in ("1", "true", "yes", "on", "full")
        try:
            rec = await brain.mentors.add_mentor(name, note, full_access=full_access, base_team=settings.team)
        except RuleError as exc:
            return await failed(request, "Could not add mentor", str(exc), member=who)
        return RedirectResponse(f"/settings?notice=Mentor+added#mentor-{rec['slug']}", status_code=303)

    @mcp.custom_route("/settings/mentors/regenerate", methods=["POST"], include_in_schema=False)
    async def settings_mentors_regenerate(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if not who.admin:
            return await failed(request, "Admin only", "Only admins can manage mentors.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        slug = str(form.get("slug", ""))
        try:
            rec = await brain.mentors.regenerate_code(slug, base_team=settings.team, revoke_existing=False)
        except RuleError as exc:
            return await failed(request, "Could not regenerate code", str(exc), member=who)
        return RedirectResponse(f"/settings?notice=New+one-time+code+generated#mentor-{rec['slug']}", status_code=303)

    @mcp.custom_route("/settings/mentors/revoke", methods=["POST"], include_in_schema=False)
    async def settings_mentors_revoke(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if not who.admin:
            return await failed(request, "Admin only", "Only admins can manage mentors.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        slug = str(form.get("slug", ""))
        try:
            rec = await brain.mentors.revoke_code(slug, base_team=settings.team)
        except RuleError as exc:
            return await failed(request, "Could not revoke code", str(exc), member=who)
        return RedirectResponse(f"/settings?notice=All+access+revoked#mentor-{rec['slug']}", status_code=303)

    @mcp.custom_route("/settings/mentors/access", methods=["POST"], include_in_schema=False)
    async def settings_mentors_access(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if not who.admin:
            return await failed(request, "Admin only", "Only admins can manage mentors.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        slug = str(form.get("slug", ""))
        full_access = str(form.get("full_access", "")).strip().lower() in ("1", "true", "yes", "on", "full")
        try:
            rec = await brain.mentors.set_full_access(slug, full_access, base_team=settings.team)
        except RuleError as exc:
            return await failed(request, "Could not update access", str(exc), member=who)
        return done(request, f"/settings#mentor-{rec['slug']}", ok=True, full_access=rec["full_access"])

    @mcp.custom_route("/settings/mentors/remove", methods=["POST"], include_in_schema=False)
    async def settings_mentors_remove(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if not who.admin:
            return await failed(request, "Admin only", "Only admins can manage mentors.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        slug = str(form.get("slug", ""))
        try:
            await brain.mentors.remove_mentor(slug, base_team=settings.team)
        except RuleError as exc:
            return await failed(request, "Could not remove mentor", str(exc), member=who)
        return RedirectResponse("/settings?notice=Mentor+removed", status_code=303)

    def who_can_edit(path: str) -> tuple[str, bool]:
        kind = area(path)
        if kind == "protected":
            return "Only the admin updates this directly in the repository.", True
        if kind == "people":
            owner = brain.team.by_slug(folder_owner(path))
            return f"Only {owner.name if owner else 'its owner'} can change it, through their own AI.", False
        if kind == "memory":
            return "Anyone adds to its log. The agreed part changes only with who decided and where.", False
        if kind == "discussion":
            return "Grows only through replies.", True
        if kind == "meetings":
            return "Anyone on the team can add meetings and summaries.", False
        if kind == "mentor-materials":
            return "Anyone on the team can add or edit mentor materials.", False
        if kind == "papers":
            return "Anyone on the team can add or edit papers in this folder.", False
        admins = " or ".join(m.name for m in brain.team.members if m.admin) or "the admin"
        needed = brain.comments.approvals_needed()
        unit = "teammate agrees" if needed == 1 else "teammates agree"
        return (
            f"Only {admins} edits this page directly. Anyone on the team can comment or suggest changes "
            f"(applied once {needed} {unit}).",
            True,
        )

    async def render_reading_frame(
        request: Request,
        who: Member,
        doc: dict,
        history: list,
        section: str,
        reading_page: str,
        paper: dict[str, Any] | None,
        dynamic_papers: list[dict[str, Any]],
        *,
        is_main_paper: bool = False,
        paper_starred: bool = False,
    ) -> Response:
        """A page shown as its interactive reading page, with everything the text view has beside it."""
        commentable = doc["id"].endswith(".md") and not doc["id"].startswith("discussion/")
        groups: list[dict[str, Any]] = []
        loose: list[dict[str, Any]] = []
        sources: dict[str, dict[str, Any]] = {}
        open_comments = 0
        if commentable:
            blocks = reading.page_blocks(markdown, doc["text"])
            threads = await call(brain.comments.threads, doc["id"])
            if who.restricted_mentor:
                threads = await call(brain.filter_meeting_comments_for_mentor, doc["id"], threads)
            views = [
                {**brain.comments.view(doc["id"], t, doc["text"], who), "for_you": brain.bell.reasons(who, doc["id"], t)}
                for t in threads
            ]
            open_comments = sum(1 for v in views if v["is_open"])
            placed, loose = comments.place(views, blocks)
            groups = [{"key": b.key, "threads": placed[b.key]} for b in blocks if b.key in placed]
            sources = {b.key: {"text": b.source, "exact": doc["text"].count(b.source) == 1} for b in blocks}
        layout = reading.split_page(doc["text"]) if doc["id"].endswith(".md") else None
        if paper and not paper.get("about"):
            paper = {**paper, "about": summary_of(layout.lead or layout.body) if layout else summary_of(doc["text"])}
        edit_text, locked = who_can_edit(doc["id"])
        return await render(
            request,
            "reading_frame.html",
            headers=FRAME_SHELL_HEADERS,
            member=who,
            section=section,
            doc=doc,
            paper=paper,
            papers=dynamic_papers,
            reading_page=reading_page,
            layout=layout,
            history=history,
            thread=await call(brain.replies_thread, doc["id"]),
            can_reply=not doc["id"].startswith("discussion/"),
            who_can_edit=edit_text,
            locked=locked,
            commentable=commentable,
            can_suggest=area(doc["id"]) in ("doc", "people", "meetings", "mentor-materials", "papers") and not who.restricted_mentor,
            groups=groups,
            loose=[t for t in loose if t["is_open"]],
            sources=sources,
            open_comments=open_comments,
            is_main_paper=is_main_paper,
            paper_starred=paper_starred,
        )

    @mcp.custom_route("/page/{path:path}", methods=["GET"], include_in_schema=False)
    async def page(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        raw_path = request.path_params["path"]
        try:
            path = normalize_path(raw_path)
        except RuleError as exc:
            return await message(request, "Not found", str(exc), status=404, member=who)
        if is_reading_page(path):
            if who.restricted_mentor and not await call(brain.mentor_can_read, path):
                return await mentor_blocked(request, who)
            return RedirectResponse(f"/read/{quote(path)}", status_code=303)
        if comments.is_comments_file(path):
            target = await call(brain.comments_target, path)
            if who.restricted_mentor and (not target or not await call(brain.mentor_can_read, target)):
                return await mentor_blocked(request, who)
            return RedirectResponse(f"/comments?page={quote(target or '')}", status_code=303)
        if who.restricted_mentor and not await call(brain.mentor_can_read, path):
            return await mentor_blocked(request, who)
        try:
            doc = await call(brain.fetch, path, 0, 400_000, member=who)
            history = await call(brain.history, doc["id"], 8)
        except RuleError as exc:
            if not who.restricted_mentor:
                # A link to a folder, such as [data/](data/), opens the folder.
                try:
                    folder = (await call(brain.list_pages, path))["folder"].strip("/")
                    return RedirectResponse(f"/browse/{quote(folder)}" if folder else "/browse", status_code=303)
                except RuleError:
                    pass
            return await message(request, "Not found", str(exc), status=404, member=who)
        dynamic_papers, paper_by_path = await call(paper_catalog)
        paper = paper_by_path.get(doc["id"])
        is_main_paper = (doc["id"] in paper_by_path) or (doc["id"].startswith("papers/") and doc["id"] != "papers/README.md")
        starred_papers = set((await call(brain.get_settings)).get("starred_papers", []))
        paper_starred = doc["id"] in starred_papers
        is_mentor_material = doc["id"].startswith("mentor-materials/")
        if is_mentor_material:
            section = "mentor-materials"
        elif is_main_paper:
            section = "papers"
        elif doc["id"] == "BRAIN.md":
            section = "doc:BRAIN.md"
        else:
            section = "pages"
        # A page with an interactive reading page opens on it, inside the website: the reading page in its
        # sandboxed frame, and beside it the page's comments and edits, its replies and its history, as on
        # any page. It is the page's only view: the old ?view=text link comes back here.
        reading_page = await call(reading_twin, doc["id"])
        if reading_page:
            if request.query_params.get("view") == "text":
                return RedirectResponse(f"/page/{quote(doc['id'])}", status_code=303)
            return await render_reading_frame(
                request,
                who,
                doc,
                history,
                section,
                reading_page,
                paper,
                dynamic_papers,
                is_main_paper=is_main_paper,
                paper_starred=paper_starred,
            )
        doc_text = doc["text"]
        if who.restricted_mentor and doc["id"].startswith("meetings/"):
            doc_text = mentor_meeting_text(doc_text)
            doc = {**doc, "text": doc_text}
        layout, body, lead, toc, numbered, table = None, None, None, [], False, None
        commentable = doc["id"].endswith(".md") and not doc["id"].startswith("discussion/")
        sources: dict[str, dict[str, Any]] = {}
        loose: list[dict[str, Any]] = []
        open_comments = 0
        # A meeting opens on its summary; the transcript is folded away (and never shown to restricted mentors).
        has_transcript = (not who.restricted_mentor) and doc["id"].startswith("meetings/") and bool(reading.transcript_words(doc_text))
        if doc["id"].endswith(".md"):
            layout = reading.split_page(doc_text)
            if commentable:
                blocks = reading.page_blocks(markdown, doc_text)
                threads = await call(brain.comments.threads, doc["id"])
                if who.restricted_mentor:  # suggested edits and transcript comments stay hidden from restricted mentors
                    threads = await call(brain.filter_meeting_comments_for_mentor, doc["id"], threads)
                views = [
                    {**brain.comments.view(doc["id"], t, doc_text, who), "for_you": brain.bell.reasons(who, doc["id"], t)}
                    for t in threads
                ]
                open_comments = sum(1 for v in views if v["is_open"])
                placed, loose = comments.place(views, blocks)
                # Each passage with an open suggestion shows it in the text itself, marked: the one with
                # the most approvals, then the newest. The rest stay in their comment cards.
                variants: dict[str, str] = {}
                by_key = {b.key: b for b in blocks}
                for key, ts in placed.items():
                    source = by_key[key].source
                    candidates = [
                        t for t in ts
                        if t["kind"] == "suggestion" and t["is_open"] and t.get("old") and source.count(t["old"]) == 1
                    ]
                    if candidates:
                        best = max(candidates, key=lambda t: (t["approvals"], t.get("at", "")))
                        best["inline"] = True
                        change = comments.render_change(markdown, source, source.replace(best["old"], best["new"], 1))
                        variants[key] = comments.variant_html(key, change)
                used: dict[str, int] = {}
                if layout.lead.strip():
                    lead = reading.render_blocks(markdown, layout.lead, used, with_toc=False, variants=variants)[0]
                body, toc, numbered, _ = reading.render_blocks(markdown, layout.body, used, variants=variants)
                if has_transcript:
                    body = reading.fold_transcript(body, reading.transcript_words(doc_text))
                lists = templates.env.get_template("_comments.html").make_module({"csrf": csrf(request)})
                html_for = {key: str(lists.thread_list(ts, "page")) for key, ts in placed.items()}
                fill = lambda html: Markup(
                    reading.THREAD_MARK_RE.sub(lambda m: html_for.get(m.group(1), ""), str(html))
                )
                body, lead = fill(body), (fill(lead) if lead is not None else None)
                sources = {b.key: {"text": b.source, "exact": doc_text.count(b.source) == 1} for b in blocks}
            else:
                body, toc, numbered = reading.render(markdown, layout.body)
                if has_transcript:
                    body = reading.fold_transcript(body, reading.transcript_words(doc_text))
        elif doc["id"].endswith(".csv"):
            table = reading.csv_table(doc_text)
        if paper and not paper.get("about"):
            paper = {**paper, "about": summary_of(layout.lead or layout.body) if layout else summary_of(doc_text)}
        thread = await call(brain.replies_thread, doc["id"])
        edit_text, locked = who_can_edit(doc["id"])
        is_meeting_page = doc["id"].startswith("meetings/") and doc["id"].endswith(".md") and doc["id"] != "meetings/README.md"
        meeting_mentor_visible = (await call(brain.is_meeting_visible_to_mentors, doc["id"])) if is_meeting_page else False
        return await render(
            request,
            "page.html",
            member=who,
            reading_page=reading_page,
            section=section,
            doc=doc,
            layout=layout,
            body=body,
            lead=lead,
            toc=toc,
            numbered=numbered,
            table=table,
            history=history,
            thread=thread,
            can_reply=not doc["id"].startswith("discussion/"),
            who_can_edit=edit_text,
            locked=locked,
            commentable=commentable,
            can_suggest=area(doc["id"]) in ("doc", "people", "meetings", "mentor-materials", "papers") and not who.restricted_mentor,
            sources=sources,
            loose=[t for t in loose if t["is_open"]],
            open_comments=open_comments,
            paper=paper,
            papers=dynamic_papers,
            is_main_paper=is_main_paper,
            paper_starred=paper_starred,
            cover_page=False,
            is_meeting_page=is_meeting_page,
            is_mentor_material=is_mentor_material,
            meeting_mentor_visible=meeting_mentor_visible,
        )

    @mcp.custom_route("/read/{path:path}", methods=["GET"], include_in_schema=False)
    async def read(request: Request) -> Response:
        """An interactive reading page from web/, shown whole and sandboxed."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        raw_path = request.path_params["path"]
        try:
            path = normalize_path(raw_path)
        except RuleError:
            return await message(request, "Not found", "Only the reading pages in web/ open here.", status=404, member=who)
        if not is_reading_page(path):
            return await message(request, "Not found", "Only the reading pages in web/ open here.", status=404, member=who)
        if who.restricted_mentor and not await call(brain.mentor_can_read, path):
            return await mentor_blocked(request, who)
        try:
            doc = await call(brain.fetch, path, 0, 400_000, member=who)
        except RuleError as exc:
            return await message(request, "Not found", str(exc), status=404, member=who)
        if doc["metadata"].get("next_offset"):
            return await message(request, "Too big", "This reading page is too big to show.", status=413, member=who)
        packed = accepts_gzip(request)
        rev = f'{doc["metadata"]["revision"]}.{READING_SCRIPT_VERSION}'
        etag = f'W/"{rev}{"-gz" if packed else ""}"'
        headers = {**READING_PAGE_HEADERS, "ETag": etag}
        if not_modified(request, etag):
            return Response(status_code=304, headers=headers)
        page_html = with_reading_script(doc["text"])
        if not packed:
            return Response(page_html, media_type="text/html; charset=utf-8", headers=headers)
        if gzipped_pages.get(path, ("", b""))[0] != rev:
            gzipped_pages[path] = (rev, await call(gzip.compress, page_html.encode("utf-8"), 6))
        return Response(gzipped_pages[path][1], media_type="text/html; charset=utf-8", headers={**headers, "Content-Encoding": "gzip"})

    @mcp.custom_route("/reply", methods=["POST"], include_in_schema=False)
    async def reply(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        path = str(form.get("path", ""))
        if who.restricted_mentor and not await call(brain.mentor_can_read, path):
            return await failed(
                request,
                "Not allowed",
                "Mentors can only reply to main papers, mentor materials, shared meeting summaries, and interviews.",
                status=403,
                member=who,
            )
        try:
            saved = await call(brain.reply, Actor(who, "the website"), path, str(form.get("text", "")))
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Reply not saved", str(exc), member=who)
        target = saved["page"]
        location = f"/page/{quote(target)}#replies"
        if wants_fragments(request):
            thread = await call(brain.replies_thread, target)
            commentable = target.endswith(".md") and not target.startswith("discussion/")
            pp = templates.env.get_template("_page_parts.html").make_module({"csrf": csrf(request)})
            html = str(pp.replies({"id": target}, thread, commentable))
            return done(request, location, fragments={"replies": html})
        return done(request, location)

    def back_to(path: str, thread_id: str | None, back: str, reply: bool = False) -> str:
        """Where to go after a comment form: the comment, on its page or in the comments list. After a
        reply, #r-<id> opens that conversation again."""
        anchor = f"#{'r' if reply else 't'}-{thread_id}" if thread_id else ""
        if back == "comments":
            return f"/comments?page={quote(path)}{anchor}"
        return f"/page/{quote(path)}{anchor}"

    def fetch_version(request: Request) -> str:
        ver = request.headers.get("x-brain-fetch")
        if ver in ("1", "2"):
            return ver
        for key, value in request.headers.items():
            if key.lower().startswith("x-") and key.lower().endswith("-fetch") and value in ("1", "2"):
                return value
        return ""

    def fetched(request: Request) -> bool:
        """The page's script sent this form itself, to update the page without leaving it."""
        return fetch_version(request) in ("1", "2")

    def wants_fragments(request: Request) -> bool:
        return fetch_version(request) == "2"

    def done(
        request: Request,
        location: str,
        *,
        fragments: dict[str, Any] | None = None,
        nav: dict[str, Any] | None = None,
        **extra: Any,
    ) -> Response:
        ver = fetch_version(request)
        if ver == "1":
            return JSONResponse({"location": location})
        if ver == "2":
            payload: dict[str, Any] = {"location": location, "ok": True, **extra}
            if fragments:
                payload["fragments"] = fragments
            if nav is not None:
                payload["nav"] = nav
            return JSONResponse(payload)
        return RedirectResponse(location, status_code=303)

    async def failed(
        request: Request,
        title: str,
        text: str,
        status: int = 400,
        *,
        member: Member | None = None,
    ) -> Response:
        if fetched(request):
            return JSONResponse({"error": text}, status_code=status)
        return await message(request, title, text, status=status, member=member)

    @mcp.custom_route("/comments/new", methods=["POST"], include_in_schema=False)
    async def new_comment(request: Request) -> Response:
        """A comment or a suggested edit on one passage, from the page view."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        path, block = str(form.get("path", "")), str(form.get("block", ""))
        if who.restricted_mentor and not await call(brain.mentor_can_read, path):
            return await failed(
                request,
                "Not allowed",
                "Mentors can only view and comment on main papers, mentor materials, and shared meeting summaries.",
                status=403,
                member=who,
            )
        text, kind = str(form.get("text", "")), str(form.get("kind", "comment"))
        actor = Actor(who, "the website")
        try:
            if not block:
                raise RuleError("Choose a passage to comment on.")
            if kind == "suggestion":
                saved = await call(
                    lambda: brain.comments.suggest(actor, path, None, str(form.get("new_text", "")), text, block=block)
                )
            else:
                saved = await call(lambda: brain.comments.comment(actor, path, text, block=block))
        except (RuleError, ConflictError) as exc:
            typed = f" What you wrote: {text.strip()}" if text.strip() and not fetched(request) else ""
            return await failed(request, "Comment not saved", f"{exc}{typed}", member=who)
        return done(request, await call(back_to, saved["page"], saved["id"], "page"))

    @mcp.custom_route("/comments/act", methods=["POST"], include_in_schema=False)
    async def act_on_comment(request: Request) -> Response:
        """Reply, agree, disagree, revise, accept (or force-accept), decline, resolve or reopen; or edit or
        remove your own comment or reply."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        path, tid = str(form.get("path", "")), str(form.get("id", ""))
        if who.restricted_mentor and not await call(brain.mentor_can_read, path):
            return await failed(
                request,
                "Not allowed",
                "Mentors can only view and comment on main papers, mentor materials, and shared meeting summaries.",
                status=403,
                member=who,
            )
        action = str(form.get("action", ""))
        text = str(form.get("text", ""))
        new_text = form.get("new_text")
        reply = str(form.get("reply") or "") or None
        actor = Actor(who, "the website")
        try:
            saved = await call(
                lambda: brain.comments.act(
                    actor, path, tid, action, text, None if new_text is None else str(new_text), form.get("force") == "1", reply
                )
            )
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Not saved", str(exc), member=who)
        # After a reply, or a change made in the conversation, the conversation opens again. A removed
        # comment has no place to go back to, so the page opens where it was.
        again = action == "reply" or form.get("convo") == "1"
        thread = None if saved.get("removed") else saved["id"]
        return done(request, await call(back_to, saved["page"], thread, str(form.get("back", "page")), again))

    @mcp.custom_route("/comments/passages", methods=["GET"], include_in_schema=False)
    async def passages(request: Request) -> Response:
        """A page's passages and their open comments, for commenting on its interactive reading page:
        each passage's key, its words with no spaces (to find it on the reading page) and its open threads."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        path = request.query_params.get("page", "")
        if not path.endswith(".md") or path.startswith("discussion/"):
            return JSONResponse({"error": "Only a page's text takes comments."}, status_code=400)
        if who.restricted_mentor and not await call(brain.mentor_can_read, path):
            return JSONResponse(
                {"error": "Mentors can only read main papers, mentor materials, shared meeting summaries, and interviews."},
                status_code=403,
            )

        def gather():
            text = brain.fetch(path, 0, 400_000, member=who)["text"]
            blocks = reading.page_blocks(markdown, text)
            threads = [t for t in brain.comments.threads(path) if t.get("status") == comments.OPEN]
            if who.restricted_mentor:
                threads = brain.filter_meeting_comments_for_mentor(path, threads)
            placed, _ = comments.place([dict(t) for t in threads], blocks)
            out = []
            for b in blocks:
                words = reading.passage_words(markdown, b.source)
                if not words:
                    continue
                ts = placed.get(b.key, [])
                out.append({
                    "key": b.key,
                    "kind": b.kind,
                    "words": words,
                    "open": len(ts),
                    "threads": [
                        {
                            "id": t["id"], "kind": t["kind"], "by": t.get("by", ""), "at": t.get("at", ""),
                            "text": t.get("text") or "", "ai": t.get("via") != "the website",
                            "replies": sum(1 for e in t.get("events", []) if e.get("type") == "reply"),
                        }
                        for t in ts
                    ],
                })
            return out

        try:
            found = await call(gather)
        except RuleError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return JSONResponse({"page": path, "passages": found}, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/comments", methods=["GET"], include_in_schema=False)
    async def comments_page(request: Request) -> Response:
        """Every comment and suggestion, page by page, to review together."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        only = request.query_params.get("page", "").strip()
        # It opens on what's for you. A link to one page's comments (from the page itself, or back after
        # a vote) opens on that page's open ones, so the comment you came from is always there.
        default = "open" if only else "foryou"
        status = request.query_params.get("status", default)
        status = status if status in ("open", "closed", "all", "foryou") else default

        def gather():
            pairs = brain.comments.all_threads()
            if who.restricted_mentor:
                by_page: dict[str, list[dict[str, Any]]] = {}
                for p, t in pairs:
                    if brain.mentor_can_read(p):
                        by_page.setdefault(p, []).append(t)
                pairs = [
                    (p, t)
                    for p, ts in by_page.items()
                    for t in brain.filter_meeting_comments_for_mentor(p, ts)
                ]
            mine = {(p, t["id"]): brain.bell.reasons(who, p, t) for p, t in pairs}
            counts = {
                "open": sum(1 for _, t in pairs if t.get("status") == "open"),
                "closed": sum(1 for _, t in pairs if t.get("status") != "open"),
                "foryou": sum(1 for p, t in pairs if t.get("status") == "open" and mine[(p, t["id"])]),
            }
            if only:
                pairs = [(p, t) for p, t in pairs if p == only]
            if status == "open":
                pairs = [(p, t) for p, t in pairs if t.get("status") == "open"]
            elif status == "closed":
                pairs = [(p, t) for p, t in pairs if t.get("status") != "open"]
            elif status == "foryou":
                pairs = [(p, t) for p, t in pairs if t.get("status") == "open" and mine[(p, t["id"])]]
            groups: dict[str, dict[str, Any]] = {}
            texts: dict[str, str | None] = {}
            for page_path, t in pairs:
                if page_path not in texts:
                    raw_text = brain.repo.read(page_path)
                    if who.restricted_mentor and page_path.startswith("meetings/") and raw_text:
                        texts[page_path] = mentor_meeting_text(raw_text)
                    else:
                        texts[page_path] = raw_text
                group = groups.setdefault(
                    page_path,
                    {"path": page_path, "title": title_of(page_path, texts[page_path] or ""), "threads": []},
                )
                group["threads"].append({**brain.comments.view(page_path, t, texts[page_path], who), "for_you": mine[(page_path, t["id"])]})
            return list(groups.values()), counts

        groups, counts = await call(gather)
        return await render(request, "comments.html", member=who, section="comments", groups=groups, counts=counts, which=status, only=only)

    # -- tasks ----------------------------------------------------------------------------------

    def task_view(t: dict[str, Any], member: Member) -> dict[str, Any]:
        """A task for the board and its page: who it's for, how far along, and when it's due."""
        board = brain.tasks
        people = board.people_of(t)
        done_by = [s for s in t.get("done_by", []) if s in people]
        shared = board.shared(t)
        mine = member.slug in people
        mentor = member.restricted_mentor
        due_state, due_label = "", ""
        if t.get("due"):
            from datetime import date as _date

            due = _date.fromisoformat(t["due"])
            days = (due - _date.fromisoformat(brain.today())).days
            closed = t["status"] in ("done", "canceled")
            due_state = "" if closed else ("late" if days < 0 else ("soon" if days <= 2 else ""))
            due_label = "Today" if days == 0 else ("Tomorrow" if days == 1 else f"{due:%a} {due.day} {due:%b}")
            if days < 0 and not closed:
                due_label = f"Overdue · {due.day} {due:%b}"
        notes = plain(t.get("notes") or "")
        return {
            **t,
            "people": [
                {"name": m.name, "slug": m.slug, "done": m.slug in done_by}
                for m in (brain.team.by_slug(s) for s in people) if m is not None
            ],
            "everyone": "everyone" in t.get("for", []),
            "nobody": not people,
            "mine": mine,
            "shared": shared,
            "parts_done": len(done_by),
            "parts_total": len(people),
            "my_part_done": member.slug in done_by,
            "can_part": shared and mine and t["status"] != "canceled" and not mentor,
            "can_take": not mine and t["status"] in ("todo", "doing") and not mentor,
            "can_finish": not shared and t["status"] in ("todo", "doing") and (not mentor or mine),
            "can_edit": not mentor,
            "can_move": not mentor or mine,
            "comment_count": len(t.get("comments", [])),
            "notes_preview": notes if len(notes) <= 140 else notes[:139].rsplit(" ", 1)[0] + "…",
            "status_name": STATUS_NAMES[t["status"]],
            "due_state": due_state,
            "due_label": due_label,
            "for_names": ", ".join(board.names(t.get("for", []))) or "Nobody yet",
        }

    def build_task_board(who: Member, show: str, everything: bool):
        tasks = [t for t in brain.tasks.tasks() if brain.tasks.visible_to(t, who)]
        views = [task_view(t, who) for t in tasks]
        if show == "mine":
            views = [v for v in views if v["mine"]]
        elif show != "all" and brain.team.by_slug(show):
            views = [v for v in views if any(p["slug"] == show for p in v["people"])]
        by_due = lambda v: (v.get("due") or "9999", v.get("at", ""))
        done_list = sorted([v for v in views if v["status"] == "done"], key=lambda v: v.get("done_at") or v.get("updated", ""), reverse=True)
        columns = [
            {"key": "todo", "name": "To do", "tasks": sorted([v for v in views if v["status"] == "todo"], key=by_due)},
            {"key": "doing", "name": "In progress", "tasks": sorted([v for v in views if v["status"] == "doing"], key=by_due)},
            {"key": "done", "name": "Done", "tasks": done_list if everything else done_list[:8], "more": max(0, len(done_list) - 8) if not everything else 0},
        ]
        canceled = [v for v in views if v["status"] == "canceled"]
        mine_open = sum(1 for t in tasks if t["status"] in ("todo", "doing") and brain.tasks.is_for(t, who.slug))
        return columns, canceled, mine_open

    def tasks_referer_filter(request: Request) -> tuple[str, bool]:
        ref = request.headers.get("referer", "")
        if not ref:
            return "all", False
        parsed = urlparse(ref)
        if parsed.path != "/tasks":
            return "all", False
        qs = parse_qs(parsed.query)
        show = (qs.get("who") or ["all"])[0]
        everything = (qs.get("done") or [""])[0] == "all"
        return show, everything

    def render_task_fragments(
        token: str, who: Member, show: str, everything: bool, *, sheet_id: str | None = None
    ) -> tuple[dict[str, Any], dict[str, int]]:
        columns, canceled, mine_open = build_task_board(who, show, everything)
        board_html = task_board_tpl.render(columns=columns, show=show, csrf=token)
        canceled_html = task_canceled_tpl.render(canceled=canceled, csrf=token).strip()
        frags: dict[str, Any] = {
            "task_board": {
                "board": board_html,
                "canceled": canceled_html,
                "mine_open": mine_open,
            }
        }
        if sheet_id:
            try:
                task = brain.tasks.get(sheet_id)
                if brain.tasks.visible_to(task, who):
                    frags["task_sheet"] = task_sheet_tpl.render(
                        t=task_view(task, who),
                        members=brain.team.members,
                        csrf=token,
                    )
            except RuleError:
                pass
        return frags, brain.nav_counts(who)

    @mcp.custom_route("/tasks", methods=["GET"], include_in_schema=False)
    async def tasks_board(request: Request) -> Response:
        """The Tasks board: To do, In progress and Done, for everyone or one person."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await mentor_blocked(request, who)
        show = request.query_params.get("who", "all")
        everything = request.query_params.get("done") == "all"
        columns, canceled, mine_open = await call(build_task_board, who, show, everything)
        return await render(
            request, "tasks.html", member=who, section="tasks", columns=columns, canceled=canceled, show=show,
            mine_open=mine_open, everything=everything, members=brain.team.members,
        )

    @mcp.custom_route("/tasks/{task_id}", methods=["GET"], include_in_schema=False)
    async def task_page(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await mentor_blocked(request, who)
        try:
            task = await call(brain.tasks.get, request.path_params["task_id"])
            if not brain.tasks.visible_to(task, who):
                raise RuleError(f"There's no task {request.path_params['task_id']!r}.")
        except RuleError as exc:
            return await message(request, "Not found", str(exc), status=404, member=who)
        return await render(request, "task.html", member=who, section="tasks", t=task_view(task, who), members=brain.team.members)

    def task_fields(form) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        for name in ("title", "notes", "due", "where", "status", "text"):
            if name in form:
                fields[name] = str(form.get(name, ""))
        if "for-set" in form:  # the form lists who it's for as checkboxes; none ticked means nobody
            fields["for_whom"] = [str(v) for v in form.getlist("for")]
        return fields

    @mcp.custom_route("/tasks/new", methods=["POST"], include_in_schema=False)
    async def new_task(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await failed(request, "Team only", "This section is only for team members.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        f = task_fields(form)
        actor = Actor(who, "the website")
        try:
            saved = await call(
                lambda: brain.tasks.add(
                    actor, f.get("title", ""), f.get("for_whom") or None, due=f.get("due"), notes=f.get("notes"),
                    where=f.get("where"), status=f.get("status") or "todo",
                )
            )
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Task not saved", str(exc), member=who)
        location = f"/tasks#k-{saved['task']['id']}"
        if wants_fragments(request):
            show, everything = tasks_referer_filter(request)
            frags, nav = await call(render_task_fragments, csrf(request), who, show, everything)
            return done(request, location, fragments=frags, nav=nav)
        return done(request, location)

    @mcp.custom_route("/tasks/act", methods=["POST"], include_in_schema=False)
    async def act_on_task(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await failed(request, "Team only", "This section is only for team members.", status=403, member=who)
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        tid, action = str(form.get("id", "")), str(form.get("action", ""))
        f = task_fields(form)
        actor = Actor(who, "the website")
        try:
            await call(
                lambda: brain.tasks.act(
                    actor, tid, action, title=f.get("title"), notes=f.get("notes"), for_whom=f.get("for_whom"),
                    due=f.get("due"), where=f.get("where"), status=f.get("status"), text=f.get("text"),
                )
            )
        except (RuleError, ConflictError) as exc:
            return await failed(request, "Not saved", str(exc), member=who)
        back = str(form.get("back", "board"))
        location = f"/tasks/{tid}" if back == "task" else f"/tasks#k-{tid}"
        if wants_fragments(request):
            show, everything = tasks_referer_filter(request)
            frags, nav = await call(
                render_task_fragments,
                csrf(request),
                who,
                show,
                everything,
                sheet_id=tid if back == "task" else None,
            )
            return done(request, location, fragments=frags, nav=nav)
        return done(request, location)

    # -- interviews, connections and the people in them ----------------------------------------

    def person_href(name: str, interview_id: str | None = None) -> str:
        return f"/person/{quote(name, safe='')}" + (f"?from={interview_id}" if interview_id else "")

    env.globals["person_href"] = person_href

    def brain_page_of(link: str) -> str | None:
        """The brain page an interview links to (its transcript or notes), if it is one."""
        if not link or link.lower().startswith(("http://", "https://")):
            return None
        try:
            norm = normalize_path(link)
        except RuleError:
            return None
        return norm if brain.repo.exists(norm) else None

    def interview_view(
        i: dict[str, Any],
        connections: list[dict[str, Any]],
        with_transcript: bool = False,
        *,
        member: Member | None = None,
    ) -> dict[str, Any]:
        """An interview for its card and its page."""
        restricted = bool(member is not None and member.restricted_mentor)
        raw_link = str(i.get("link") or "").strip()
        is_external = raw_link.lower().startswith(("http://", "https://"))
        norm_page: str | None = None
        if raw_link and not is_external:
            try:
                norm_page = normalize_path(raw_link)
            except RuleError:
                norm_page = None
        can_access_link = True
        if raw_link and not is_external:
            if norm_page is None:
                can_access_link = False
            elif restricted and not brain.mentor_can_read(norm_page):
                can_access_link = False
        if is_external:
            link_href = raw_link
        elif norm_page and can_access_link:
            link_href = f"/page/{quote(norm_page)}"
        else:
            link_href = ""
        view = {
            **i,
            "link": raw_link if can_access_link else "",
            "team_people": [{"name": m.name, "slug": m.slug} for m in (brain.team.by_slug(s) for s in i.get("team", [])) if m],
            "interviewees": [
                {**p, "connection": next((c for c in connections if outreach.same_person(c["name"], p["name"])), None)}
                for p in i.get("interviewees", [])
            ],
            "link_href": link_href,
            "names": ", ".join(p["name"] for p in i.get("interviewees", [])),
        }
        if with_transcript and can_access_link:
            page = brain_page_of(raw_link)
            if page and (not restricted or brain.mentor_can_read(page)):
                raw = brain.repo.read(page)
                if raw:
                    if restricted and page.startswith("meetings/"):
                        text = mentor_meeting_text(raw)
                    else:
                        text = raw
                    parts = re.split(r"^## .+$", text, maxsplit=1, flags=re.M)
                    body = (parts[1] if len(parts) > 1 else text).strip()
                    view["transcript"] = {
                        "path": page,
                        "title": title_of(page, text),
                        "text": body,
                        "words": len(body.split()),
                    }
        return view

    def connection_view(c: dict[str, Any], interviews: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            **c,
            "heat_name": outreach.HEAT_NAMES[c["heat"]],
            "known_people": [{"name": m.name, "slug": m.slug} for m in (brain.team.by_slug(s) for s in c.get("known_by", [])) if m],
            "interviewed": [
                i for i in interviews if any(outreach.same_person(c["name"], p["name"]) for p in i.get("interviewees", []))
            ],
            "links": [{**link, "status": link.get("status", "notasked")} for link in c.get("links", [])],
        }

    def person_view(
        name: str,
        connections: list[dict[str, Any]],
        interviews: list[dict[str, Any]],
        *,
        member: Member | None = None,
    ) -> dict[str, Any] | None:
        """Everything we know about one person, from wherever they appear: as a connection, as someone a
        connection can introduce us to, and in interviews. None if they appear nowhere."""
        same = lambda other: outreach.same_person(other, name)
        conn = next((c for c in connections if same(c["name"])), None)
        interviewed = [i for i in interviews if any(same(p["name"]) for p in i.get("interviewees", []))]
        introducers = [
            {"via": c, "status": link.get("status", "notasked"), "role": link.get("role", ""), "name": link["name"]}
            for c in connections for link in c.get("links", []) if same(link["name"])
        ]
        if conn is None and not interviewed and not introducers:
            return None
        roles = [conn["role"]] if conn and conn.get("role") else []
        roles += [p["role"] for i in interviewed for p in i["interviewees"] if same(p["name"]) and p.get("role")]
        roles += [x["role"] for x in introducers if x["role"]]
        shown_name = conn["name"] if conn else next(
            (p["name"] for i in interviewed for p in i["interviewees"] if same(p["name"])), introducers[0]["name"] if introducers else name
        )
        about = brain.connections.about_of(shown_name)
        return {
            "name": shown_name,
            "about": about,
            "role": roles[0] if roles else "",
            "connection": connection_view(conn, interviews) if conn else None,
            "interviews": [interview_view(i, connections, member=member) for i in interviewed],
            "introducers": introducers,
            "groups": sorted({i["group"] for i in interviewed if i.get("group")}),
        }

    def outreach_fields(form) -> dict[str, Any]:
        """The interview and connection forms: plain fields, people as name/role rows, teammates as checkboxes."""
        given: dict[str, Any] = {}
        for name in ("date", "group", "summary", "insights", "link", "name", "role", "heat", "about"):
            if name in form:
                given[name] = str(form.get(name, ""))
        if "person_name" in form:
            given["interviewees"] = [{"name": n, "role": r} for n, r in zip(form.getlist("person_name"), form.getlist("person_role"))]
        if "link_name" in form:
            names, roles = form.getlist("link_name"), form.getlist("link_role")
            statuses = form.getlist("link_status")
            given["links"] = [
                {"name": n, "role": r, **({"status": statuses[k]} if k < len(statuses) else {})}
                for k, (n, r) in enumerate(zip(names, roles))
            ]
        if "team-set" in form:
            given["team"] = [str(v) for v in form.getlist("team")]
        if "known-set" in form:
            given["known_by"] = [str(v) for v in form.getlist("known_by")]
        if "contacted-set" in form:
            given["contacted"] = form.get("contacted") == "1"
        return given

    async def transcript_of(form) -> str:
        """A transcript pasted into the interview form, or uploaded as a .txt, .md, .vtt or .srt file."""
        text = str(form.get("transcript", "") or "")
        upload = form.get("transcript_file")
        if upload is not None and getattr(upload, "filename", ""):
            raw = (await upload.read())[:MAX_UPLOAD].decode("utf-8", errors="replace")
            text = subtitles_to_text(raw) if upload.filename.lower().endswith((".vtt", ".srt")) else raw
        return text.strip()

    @mcp.custom_route("/interviews", methods=["GET"], include_in_schema=False)
    async def interviews_page(request: Request) -> Response:
        """Every interview the team has done, newest first, and the insights from them all."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        group = request.query_params.get("group", "")
        person = request.query_params.get("who", "")

        def gather():
            cfg = brain.workspace_config()
            all_groups = tuple(cfg["interview_groups"])
            connections = brain.connections.items()
            every = [interview_view(i, connections, member=who) for i in brain.interviews.items()]
            shown = every
            if group:
                shown = [i for i in shown if i.get("group") == group]
            if person and brain.team.by_slug(person):
                shown = [i for i in shown if person in i.get("team", [])]
            groups = sorted(
                {i["group"] for i in every if i.get("group")},
                key=lambda g: all_groups.index(g) if g in all_groups else 99,
            )
            stats = {
                "interviews": len(every),
                "people": len({p["name"].lower() for i in every for p in i["interviewees"]}),
                "insights": sum(len(i.get("insights", [])) for i in every),
            }
            interview_guides = []
            guide_specs = cfg["interview_guides"]
            if any(brain.repo.exists(g["path"]) for g in guide_specs):
                changes = brain.last_changes()
                for spec in guide_specs:
                    path = spec["path"]
                    if brain.repo.exists(path):
                        card = brain.page_card(path, changes)
                        about = spec.get("about") or card["summary"]
                        interview_guides.append({**card, **spec, "about": about})
            return every, shown, groups, stats, interview_guides, all_groups

        every, shown, groups, stats, interview_guides, all_groups = await call(gather)
        return await render(
            request, "interviews.html", member=who, section="interviews", interviews=shown, any_interviews=bool(every), groups=groups,
            group=group, person=person, stats=stats, members=brain.team.members, all_groups=all_groups,
            interview_guides=interview_guides,
        )

    @mcp.custom_route("/interviews/{item_id}", methods=["GET"], include_in_schema=False)
    async def interview_page(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        try:
            item = await call(brain.interviews.get, request.path_params["item_id"])
        except RuleError as exc:
            return await message(request, "Not found", str(exc), status=404, member=who)
        view = await call(lambda: interview_view(item, brain.connections.items(), with_transcript=True, member=who))
        return await render(request, "interview.html", member=who, section="interviews", i=view, members=brain.team.members)

    @mcp.custom_route("/connections", methods=["GET"], include_in_schema=False)
    async def connections_page(request: Request) -> Response:
        """The people we can reach as a table, or everyone they can introduce us to."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        show = request.query_params.get("show", "all")
        show = show if show in ("all", *outreach.HEATS, "waiting", "intros") else "all"
        sort = request.query_params.get("sort", "warm")
        sort = sort if sort in outreach.SORTS else "warm"

        def gather():
            interviews = brain.interviews.items()
            raw = brain.connections.items()
            every = [connection_view(c, interviews) for c in brain.connections.sort(raw, sort)]
            abouts = brain.connections.abouts()
            about_of = lambda n: next((a["text"] for a in abouts if outreach.same_person(a["name"], n)), "")
            for c in every:
                c["about"] = about_of(c["name"])
                for link in c["links"]:
                    link["about"] = about_of(link["name"])
            intros = brain.connections.introductions()
            for x in intros:
                x["about"] = about_of(x["name"])
                x["connection"] = next((c for c in raw if outreach.same_person(c["name"], x["name"])), None)
                x["interviewed"] = any(outreach.same_person(p["name"], x["name"]) for i in interviews for p in i.get("interviewees", []))
            counts = {h: sum(1 for c in every if c["heat"] == h) for h in outreach.HEATS}
            counts["all"] = len(every)
            counts["waiting"] = sum(1 for c in every if not c.get("contacted"))
            counts["contacted"] = counts["all"] - counts["waiting"]
            counts["intros"] = len(intros)
            counts["introduced"] = sum(1 for x in intros if x["status"] in ("introduced", "talked"))
            if show in outreach.HEATS:
                shown = [c for c in every if c["heat"] == show]
            elif show == "waiting":
                shown = [c for c in every if not c.get("contacted")]
            else:
                shown = every
            return shown, intros, counts

        shown, intros, counts = await call(gather)
        return await render(
            request, "connections.html", member=who, section="connections", connections=shown, intros=intros, counts=counts, show=show,
            sort=sort, sorts=outreach.SORTS, members=brain.team.members, heats=outreach.HEAT_NAMES, intro_names=outreach.INTRO_NAMES,
        )

    async def render_person(request: Request, who: Member, name: str) -> Response:
        def gather():
            return person_view(name, brain.connections.items(), brain.interviews.items(), member=who)

        view = await call(gather)
        if view is None:
            return await message(request, "Not found", f"Nobody called {name!r} is in our connections or interviews.", status=404, member=who)
        back = None
        from_id = request.query_params.get("from", "")
        if from_id:
            try:
                came = await call(brain.interviews.get, from_id)
                back = {"href": f"/interviews/{came['id']}", "label": "interview with " + ", ".join(p["name"] for p in came["interviewees"])}
            except RuleError:
                back = None
        return await render(
            request, "person.html", member=who, section="connections", p=view, back=back, here=person_href(view["name"], from_id if back else None),
            members=brain.team.members, heats=outreach.HEAT_NAMES, intro_names=outreach.INTRO_NAMES,
        )

    @mcp.custom_route("/person/{name:path}", methods=["GET"], include_in_schema=False)
    async def person_page(request: Request) -> Response:
        """One person: who they are, their interviews, who can introduce us and who they can link us to."""
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        return await render_person(request, who, request.path_params["name"])

    @mcp.custom_route("/connections/{item_id}", methods=["GET"], include_in_schema=False)
    async def connection_page(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        try:
            item = await call(brain.connections.get, request.path_params["item_id"])
        except RuleError as exc:
            return await message(request, "Not found", str(exc), status=404, member=who)
        return RedirectResponse(person_href(item["name"]), status_code=303)

    def outreach_routes(kind: str, records) -> None:
        """POST /<kind>/new and /<kind>/act: edit, remove, and for connections, contacted and intro."""

        async def new_item(request: Request) -> Response:
            who = await signed_in(request)
            if isinstance(who, Response):
                return who
            form = await form_with_csrf(request)
            if form is None:
                return await failed(request, "Form expired", "Reload the page and try again.", member=who)
            if who.restricted_mentor:
                return await failed(request, "Not saved", MENTOR_NO, status=400, member=who)
            given = outreach_fields(form)
            about = given.pop("about", "")
            actor = Actor(who, "the website")
            try:
                if kind == "interviews":
                    transcript = await transcript_of(form)
                    saved = await call(records.add, actor, given, transcript=transcript or None)
                else:
                    saved = await call(records.add, actor, given, about=about or None)
            except (RuleError, ConflictError) as exc:
                return await failed(request, "Not saved", str(exc), member=who)
            if kind == "interviews":
                return done(request, f"/interviews/{quote(saved['id'], safe='')}")
            return done(request, safe_back(str(form.get("back", "")), f"/connections#c-{quote(saved['id'], safe='')}"))

        async def act(request: Request) -> Response:
            who = await signed_in(request)
            if isinstance(who, Response):
                return who
            form = await form_with_csrf(request)
            if form is None:
                return await failed(request, "Form expired", "Reload the page and try again.", member=who)
            if who.restricted_mentor:
                return await failed(request, "Not saved", MENTOR_NO, status=400, member=who)
            iid, action = str(form.get("id", "")), str(form.get("action", ""))
            actor = Actor(who, "the website")
            try:
                if action == "remove":
                    await call(records.remove, actor, iid)
                    return done(request, f"/{kind}")
                if action == "contacted" and kind == "connections":
                    await call(records.toggle_contacted, actor, iid)
                elif action == "about" and kind == "connections":
                    await call(records.set_about, actor, str(form.get("name", "")), str(form.get("about", "")))
                elif action == "intro" and kind == "connections":
                    await call(records.set_intro, actor, iid, str(form.get("name", "")), str(form.get("status", "")))
                elif action == "edit":
                    given = outreach_fields(form)
                    if kind == "interviews":
                        transcript = await transcript_of(form)
                        await call(records.edit, actor, iid, given, transcript=transcript or None)
                    else:
                        await call(records.edit, actor, iid, given)
                else:
                    raise RuleError("Unknown action.")
            except (RuleError, ConflictError) as exc:
                return await failed(request, "Not saved", str(exc), member=who)
            back = str(form.get("back", "list"))
            safe_iid = quote(iid, safe="")
            if back == "item":
                return done(request, f"/{kind}/{safe_iid}")
            query = re.sub(r"[\r\n]", "", str(form.get("query", "")).strip().lstrip("?"))
            if kind == "connections" and back == "list" and query:
                return done(request, f"/connections?{query}#c-{safe_iid}")
            target = safe_back(back, f"/{kind}#{kind[0]}-{safe_iid}")
            if kind == "connections" and query and target.startswith("/connections") and "?" not in target:
                base, hash_sep, frag = target.partition("#")
                target = f"{base}?{query}{hash_sep}{frag}"
            return done(request, target)

        mcp.custom_route(f"/{kind}/new", methods=["POST"], include_in_schema=False)(new_item)
        mcp.custom_route(f"/{kind}/act", methods=["POST"], include_in_schema=False)(act)

    outreach_routes("interviews", brain.interviews)
    outreach_routes("connections", brain.connections)

    # -- the bell -------------------------------------------------------------------------------

    def comments_for_you(member: Member) -> int:
        """How many open comments and suggestions concern this person: the Comments screen opens on them."""
        pairs = brain.comments.all_threads()
        if member.restricted_mentor:
            by_page: dict[str, list[dict[str, Any]]] = {}
            for p, t in pairs:
                if brain.mentor_can_read(p):
                    by_page.setdefault(p, []).append(t)
            pairs = [
                (p, t)
                for p, ts in by_page.items()
                for t in brain.filter_meeting_comments_for_mentor(p, ts)
            ]
        return sum(1 for p, t in pairs if t.get("status") == "open" and brain.bell.reasons(member, p, t))

    async def bell_for(member: Member) -> dict[str, Any]:
        state = await brain.people.get(member.slug)
        bell = await call(brain.bell.for_member, member, state.get("notes_seen"))
        try:
            bell["comments_for_you"] = await call(comments_for_you, member)
        except Exception:
            bell["comments_for_you"] = 0
        return bell

    @mcp.custom_route("/notifications", methods=["GET"], include_in_schema=False)
    async def notifications(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        return await render(request, "notifications.html", member=who, section="notifications", bell=await bell_for(who))

    @mcp.custom_route("/notifications/panel", methods=["GET"], include_in_schema=False)
    async def notifications_panel(request: Request) -> Response:
        """The bell's drop-down, for the page's script: how many are new, and the list."""
        who = await member_of(request)
        if who is None:
            return JSONResponse({"error": "Sign in first."}, status_code=401)
        bell = await bell_for(who)
        html = templates.env.get_template("_bell.html").make_module({"csrf": csrf(request)}).panel(bell)
        return JSONResponse({"unread": bell["unread"], "html": str(html)}, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/notifications/seen", methods=["POST"], include_in_schema=False)
    async def notifications_seen(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        form = await form_with_csrf(request)
        if form is None:
            return await failed(request, "Form expired", "Reload the page and try again.", member=who)
        state = await brain.people.get(who.slug)
        await brain.people.set(who.slug, {**state, "notes_seen": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        return done(request, "/notifications", fragments={"bell_unread": 0})

    @mcp.custom_route("/search", methods=["GET"], include_in_schema=False)
    async def search(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        query = request.query_params.get("q", "").strip()
        results = await call(brain.search, query, 20, member=who) if query else []
        return await render(request, "search.html", member=who, section="search", query=query, results=results)

    @mcp.custom_route("/meetings/new", methods=["GET", "POST"], include_in_schema=False)
    async def new_meeting(request: Request) -> Response:
        who = await signed_in(request)
        if isinstance(who, Response):
            return who
        if who.restricted_mentor:
            return await mentor_blocked(request, who)
        summary_mode = await call(lambda: brain.get_settings()["meeting_summary_mode"])
        if request.method == "GET":
            return await render(
                request,
                "meeting_new.html",
                member=who,
                section="meetings",
                error=None,
                values={},
                summary_mode=summary_mode,
            )
        form = await form_with_csrf(request)
        if form is None:
            return await message(request, "Form expired", "Reload the page and try again.", member=who)
        values = {k: str(form.get(k, "")) for k in ("title", "date", "kind", "text", "summary", "mentor_summary")}
        text = values["text"]
        upload = form.get("file")
        if upload is not None and getattr(upload, "filename", ""):
            raw = (await upload.read())[:MAX_UPLOAD].decode("utf-8", errors="replace")
            name = upload.filename.lower()
            text = subtitles_to_text(raw) if name.endswith((".vtt", ".srt")) else raw
        mentor_summary = values["mentor_summary"].strip() or None
        try:
            saved = await call(
                brain.add_meeting,
                Actor(who, "the website"),
                values["title"],
                text,
                values["date"],
                values["kind"] or "transcript",
                values["summary"],
                mentor_summary=mentor_summary,
            )
        except (RuleError, ConflictError) as exc:
            return await render(
                request,
                "meeting_new.html",
                400,
                member=who,
                section="meetings",
                error=str(exc),
                values=values,
                summary_mode=summary_mode,
            )
        return RedirectResponse(f"/page/{quote(saved['saved'])}", status_code=303)
