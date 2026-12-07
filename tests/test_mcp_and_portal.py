import asyncio
import hashlib
import hmac
import json
import re
from dataclasses import replace

import pytest
from fastmcp import Client, FastMCP
from starlette.testclient import TestClient

from app.main import create_app
from app.mcp_server import build_mcp, client_label
from app.portal import ASSET_VERSION, STATIC, register_portal
from tests.conftest import git, origin_file
from tests.test_brain import push_from_elsewhere

TOOLS = {
    "brain_rules", "brief_me", "search", "fetch", "list_pages", "whats_new", "page_history",
    "write_page", "edit_page", "append_memory", "record_decision", "reply", "add_meeting_notes",
    "list_comments", "comment", "suggest_edit", "review_comment", "list_tasks", "add_task", "update_task",
    "list_interviews", "list_connections", "get_person", "add_interview", "update_interview",
    "add_connection", "update_connection", "describe_person",
}


def test_client_labels():
    assert client_label("https://claude.ai/oauth/mcp-oauth-client-metadata", None) == "Claude"
    assert client_label("https://chatgpt.com/oauth/client.json", None) == "ChatGPT"
    assert client_label("3f2a-uuid", "claude-code/2.1.0") == "Claude Code"
    assert client_label(None, None) == "an AI"


async def test_tools_over_mcp(brain, settings, origin):
    mcp = build_mcp(settings, brain, store=None)
    async with Client(mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
        assert set(tools) == TOOLS
        assert tools["fetch"].annotations.read_only_hint is True
        assert tools["write_page"].annotations.read_only_hint is False

        brief = (await client.call_tool("brief_me", {})).data
        assert brief["first_time"] is True and brief["your_folder"] == "people/ethan/"

        hits = (await client.call_tool("search", {"query": "smoke alarm"})).data["results"]
        assert hits[0]["id"] == "paradigm.md"

        page = (await client.call_tool("fetch", {"id": "paradigm.md"})).data
        saved = (
            await client.call_tool(
                "edit_page",
                {"path": "paradigm.md", "old_text": "free people", "new_text": "free people (בני חורין)",
                 "note": "Add the Hebrew", "base_revision": page["metadata"]["revision"]},
            )
        ).data
        assert saved["saved"] == "paradigm.md"
        assert "בני חורין" in origin_file(origin, "paradigm.md")

        refused = await client.call_tool(
            "write_page", {"path": "BRAIN.md", "content": "x", "note": "x"}, raise_on_error=False
        )
        assert refused.is_error and "Nobody can change BRAIN.md" in refused.content[0].text

        second = (await client.call_tool("brief_me", {})).data
        assert second["first_time"] is False


@pytest.fixture
def web(settings, monkeypatch):
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    with TestClient(create_app(settings)) as client:
        yield client


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_website_needs_sign_in(web):
    assert web.get("/health").text == "ok"
    landing = web.get("/")
    assert "Sign in with Google" in landing.text
    assert landing.headers["content-security-policy"].startswith("default-src 'none'")
    assert web.get("/page/thesis.md", follow_redirects=False).status_code == 303


def test_website_pages(web, origin):
    web.get("/dev-login?as=dana")
    home = web.get("/")
    assert "Hi Dana" in home.text and "Draft the deck" in home.text
    assert origin_file(origin, "people/dana/README.md")  # created at first sign-in
    hero_connect = 'class="btn chalk" href="/connect"'
    assert 'href="/meetings/new"' not in home.text  # meetings are added on the Meetings page
    assert hero_connect in home.text  # no AI connected yet
    asyncio.run(web.app.state.brain.people.set("dana", {"last_brief": "2026-11-09"}))
    assert hero_connect not in web.get("/").text  # gone after her AI's first brief_me
    assert 'href="/static/favicon.svg?v=' in home.text

    page = web.get("/page/thesis.md")
    assert page.status_code == 200 and '<h1 id="doc-title" dir="auto">Working thesis</h1>' in page.text
    assert "בני חורין" in page.text

    # A dated status note at the top of a page is shown at the end, in "Evolution of this page".
    draft = web.get("/page/no-scores.md").text
    note, evolution = draft.index("Discussion draft, updated 4 Nov 2026."), draft.index("Evolution of this page")
    assert draft.count("Discussion draft, updated 4 Nov 2026.") == 1 and note > evolution
    assert draft.index("A score is three things") < evolution
    assert 'id="what-a-score-really-is"' in draft
    assert "&lt;!--" not in web.get("/page/memory/decisions.md").text  # markers like <!-- timeline --> stay hidden
    assert web.get("/page/data/", follow_redirects=False).headers["location"] == "/browse/data"

    found = web.get("/search", params={"q": "חינוך"})
    assert "thesis.md" in found.text

    connect = web.get("/connect").text
    assert "Copy the prompt" in connect and "http://testserver/mcp" in connect and "claude mcp add" in connect
    assert 'href="/browse/memory"' in web.get("/browse").text
    assert web.get("/page/nope.md").status_code == 404

    # The team memory has no screen of its own: its pages are in All pages, under memory/.
    assert web.get("/memory", follow_redirects=False).headers["location"] == "/browse/memory"
    people = web.get("/people").text
    assert "Dana Test" in people and ">Team memory<" not in people and 'href="/memory"' not in people
    assert "Admin</span>" not in people  # no rank on the team page
    # The name tags there are just name tags: no link, and nothing about an empty status.
    assert '<div class="nametag big' in people and '<a class="nametag big' not in people
    assert "Hasn't written" not in people and "Three more teammates" not in people  # the whole team is in
    assert "<span>Networking</span>" in people and "<span>Connections</span>" not in people
    # All pages is a small button right of the search bar, not in the side menu; Comments is in the bell.
    assert '<span>All pages</span>' not in people and '<span>Comments</span>' not in people
    assert people.index('class="searchbar"') < people.index('class="btn ghost small all-pages"') < people.index('class="actions"')
    assert 'class="btn ghost small all-pages on" href="/browse" aria-current="page"' in web.get("/browse").text
    assert "No meetings yet" in web.get("/meetings").text

    css = web.get("/static/brain.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    font = web.get("/static/rubik.woff2")
    assert font.status_code == 200 and font.headers["content-type"] == "font/woff2"
    assert "font-src 'self'" in page.headers["content-security-policy"]
    assert web.get("/static/secrets.txt").status_code == 404
    assert "script-src 'self'" in page.headers["content-security-policy"]

    token = csrf_of(page.text)
    replied = web.post("/reply", data={"csrf": token, "path": "thesis.md", "text": "Reply from the website"})
    assert replied.status_code == 200 and "Reply from the website" in replied.text
    assert web.post("/reply", data={"csrf": "wrong", "path": "thesis.md", "text": "x"}).status_code == 400

    form = web.get("/meetings/new")
    created = web.post(
        "/meetings/new",
        data={"csrf": csrf_of(form.text), "title": "Weekly sync", "date": "2026-11-07", "kind": "transcript"},
        files={"file": ("call.vtt", b"WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\nHello team\n", "text/vtt")},
    )
    assert created.status_code == 200 and "Hello team" in created.text and "00:00:01" not in created.text
    assert "Weekly sync" in origin_file(origin, "meetings/2026-11-07-weekly-sync.md")
    listed = web.get("/meetings").text
    assert "Weekly sync" in listed and "Hello team" in listed
    assert "Weekly sync" in web.get("/").text


FRAME_SANDBOX = 'sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"'


def test_reading_pages(web):
    # Interactive reading pages in web/ open whole, for the team only, sandboxed in an origin of their own.
    assert web.get("/read/web/futures.html", follow_redirects=False).status_code == 303
    web.get("/dev-login?as=dana")
    page = web.get("/read/web/futures.html")
    assert page.status_code == 200 and "Interactive futures" in page.text
    assert page.headers["content-type"].startswith("text/html")
    csp = page.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts") and "allow-same-origin" not in csp
    assert "frame-ancestors 'self'" in csp  # only the website itself may frame it
    opened = web.get("/page/web/futures.html", follow_redirects=False)
    assert opened.status_code == 303 and opened.headers["location"] == "/read/web/futures.html"
    assert "/read/" not in web.get("/page/paradigm.md").text  # no reading page, no link
    assert web.get("/read/futures.md").status_code == 404
    assert web.get("/read/web/nope.html").status_code == 404


def test_reading_pages_are_packed_and_checked_each_time(web, origin, tmp_path):
    web.get("/dev-login?as=dana")
    page = web.get("/read/web/futures.html", headers={"Accept-Encoding": "gzip"})
    assert page.headers["content-encoding"] == "gzip" and "Interactive futures" in page.text
    assert page.headers["cache-control"] == "private, no-cache"  # the browser asks every time
    same = web.get("/read/web/futures.html", headers={"Accept-Encoding": "gzip", "If-None-Match": page.headers["etag"]})
    assert same.status_code == 304 and same.headers["content-security-policy"].startswith("sandbox allow-scripts")
    plain = web.get("/read/web/futures.html", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.text == page.text
    # Once the page changes, the old copy no longer counts.
    push_from_elsewhere(origin, tmp_path, "web/futures.html", "<!doctype html><p>Version two</p>\n")
    web.app.state.brain.repo.fetch_interval = 0
    changed = web.get("/read/web/futures.html", headers={"Accept-Encoding": "gzip", "If-None-Match": page.headers["etag"]})
    assert changed.status_code == 200 and "Version two" in changed.text


def test_static_files_are_packed_and_kept(brain, settings):
    mcp = FastMCP("test")
    register_portal(mcp, brain, replace(settings, dev_mode=False))
    with TestClient(mcp.http_app()) as web:
        css = web.get(f"/static/brain.css?v={ASSET_VERSION}", headers={"Accept-Encoding": "gzip"})
        assert css.status_code == 200 and css.headers["content-encoding"] == "gzip"
        assert css.headers["content-type"].startswith("text/css") and css.text == (STATIC / "brain.css").read_text()
        assert css.headers["cache-control"] == "public, max-age=31536000, immutable"  # a changed file gets a new ?v=
        again = web.get(f"/static/brain.css?v={ASSET_VERSION}", headers={"Accept-Encoding": "gzip", "If-None-Match": css.headers["etag"]})
        assert again.status_code == 304
        js = web.get(f"/static/brain.js?v={ASSET_VERSION}", headers={"Accept-Encoding": "gzip, deflate, br"})
        assert js.headers["content-encoding"] == "gzip" and js.text == (STATIC / "brain.js").read_text()
        plain = web.get("/static/brain.css", headers={"Accept-Encoding": "gzip;q=0"})
        assert "content-encoding" not in plain.headers and plain.text == css.text
        assert plain.headers["cache-control"] == "no-cache"  # no version, or an old one: ask again
        font = web.get("/static/rubik.woff2")
        assert font.headers["cache-control"] == "public, max-age=2592000" and "content-encoding" not in font.headers


def test_main_papers_open_directly_with_star_control(web):
    web.get("/dev-login?as=dana")
    page = web.get("/page/thesis.md").text
    assert "has-cover" not in page and '<section class="cover' not in page
    assert '<h1 id="doc-title" dir="auto">Working thesis</h1>' in page
    assert '<div class="prose' in page and "בני חורין" in page
    assert '<form class="star-form doc-star-form" method="post" action="/papers/star">' in page
    assert '<input type="hidden" name="path" value="thesis.md">' in page
    assert 'class="star-btn star-btn-labeled' in page

    # Non-main pages open directly too, without a star control.
    for other in ("/page/paradigm.md", "/page/BRAIN.md"):
        other_page = web.get(other).text
        assert "has-cover" not in other_page and 'action="/papers/star"' not in other_page

    # Restricted mentors also open main papers directly, without a star control.
    web.get("/dev-login?as=ilan")
    mentor_page = web.get("/page/thesis.md")
    assert mentor_page.status_code == 200
    assert "has-cover" not in mentor_page.text and '<section class="cover' not in mentor_page.text
    assert '<h1 id="doc-title" dir="auto">Working thesis</h1>' in mentor_page.text
    assert "בני חורין" in mentor_page.text
    assert 'action="/papers/star"' not in mentor_page.text and 'class="star-form' not in mentor_page.text


def test_interactive_view_is_the_default(web, ethan):
    web.app.state.brain.repo.apply(
        {
            "brain.config.json": json.dumps(
                {
                    "papers": [
                        {"path": "thesis.md", "colour": "blue", "art": "summit"},
                        {"path": "strategy.md", "colour": "cyan", "art": "kite"},
                        {"path": "futures.md", "colour": "violet", "art": "signpost", "draft": True},
                    ]
                }
            )
            + "\n"
        },
        author=ethan.member,
        message="Configure futures.md as interactive main paper",
        expected=None,
    )
    web.get("/dev-login?as=dana")
    page = web.get("/page/futures.md")
    assert page.status_code == 200
    # The reading page opens inside the website, in a sandboxed frame without allow-same-origin.
    frame = re.search(r"<iframe[^>]*>", page.text).group(0)
    assert 'src="/read/web/futures.html"' in frame and FRAME_SANDBOX in frame
    assert "allow-same-origin" not in page.text
    assert 'class="has-frame has-cover"' in page.text
    # An interactive main paper opens on a clean architectural cover before full screen.
    cover = page.text[page.text.index('<section class="cover violet"') : page.text.index("</section>")]
    assert '<h1 id="cover-title" dir="auto">Three futures, one school</h1>' in cover
    assert '<span class="tag">Draft</span>' in cover and '<span class="tag blue">Interactive</span>' in cover
    assert "data-open-article" in cover and "Open article" in cover
    assert "art-signpost" not in cover and "Main paper 3" not in cover and "Interactive, with charts" not in cover
    # It is the page's only view: no text version. Replies and history open over it, and Full screen is the
    # website's own, which keeps the comments beside the page.
    assert "?view=text" not in page.text and 'href="/read/web/futures.html"' not in page.text
    assert 'data-open-dialog="frame-replies"' in page.text and 'data-open-dialog="frame-history"' in page.text
    assert 'class="btn small fullscreen-toggle"' in page.text and 'id="frame-history"' in page.text
    assert 'class="zoom-tools"' not in page.text  # the reading page keeps its own size
    assert 'id="doc-title"' not in page.text and 'action="/reply"' in page.text
    csp = page.headers["content-security-policy"]
    assert "frame-src 'self'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp

    # Old links to the text view come to this page.
    old = web.get("/page/futures.md?view=text", follow_redirects=False)
    assert old.status_code == 303 and old.headers["location"] == "/page/futures.md"

    # A reply comes back to the page, which opens its replies.
    replied = web.post(
        "/reply", data={"csrf": csrf_of(page.text), "path": "futures.md", "text": "Love the signpost"}, follow_redirects=False
    )
    assert replied.headers["location"] == "/page/futures.md#replies"
    again = web.get("/page/futures.md").text
    assert "Love the signpost" in again and "Replies (1)" in again

    # Pages without a reading page are unchanged, and no other page may frame anything.
    plain = web.get("/page/paradigm.md")
    assert "<iframe" not in plain.text and "frame-src" not in plain.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in plain.headers["content-security-policy"]


def test_sidebar_has_main_papers_and_tasks(web):
    web.get("/dev-login?as=dana")
    home = web.get("/").text
    links = re.findall(r'class="nav-item[^"]*" href="([^"]+)"', home)
    assert "/papers" in links and "/tasks" in links and "/search" not in links
    assert links.index("/tasks") == links.index("/") + 1  # right under the dashboard
    assert links.index("/papers") == links.index("/tasks") + 1
    assert "<span>Main papers</span>" in home and "The plan</div>" not in home
    # Main papers is lit on the papers page and on each paper.
    for url in ("/papers", "/page/strategy.md", "/page/thesis.md"):
        active = re.findall(r'class="nav-item active" href="([^"]+)"', web.get(url).text)
        assert active == ["/papers"], url
    # Any other page lights the All pages button beside the search bar; nothing in the side menu.
    other = web.get("/page/no-scores.md").text
    assert re.findall(r'class="nav-item active" href="([^"]+)"', other) == [] and 'class="btn ghost small all-pages on"' in other


def test_papers_page(web, ethan):
    assert web.get("/papers", follow_redirects=False).status_code == 303
    web.app.state.brain.write(
        ethan,
        "hypotheses.md",
        "# Core hypotheses\n\nTestable assumptions our plan stands on.\n",
        "Add hypotheses",
    )
    web.get("/dev-login?as=dana")
    home = web.get("/").text
    assert 'class="btn" href="/papers"' in home and "Read the thesis" not in home  # the hero's button
    page = web.get("/papers")
    assert page.status_code == 200 and "<h1>Main papers</h1>" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert 'class="papers-grid"' in page.text
    assert 'id="new-paper"' in page.text and 'action="/papers/new"' in page.text and "Add paper" in page.text

    # All four default papers appear as independent blocks with star buttons and no reading-order badges or arrows.
    blocks = re.findall(r'<article class="paper-block[^"]*" data-paper-path="([^"]+)"', page.text)
    assert set(blocks) == {"thesis.md", "strategy.md", "hypotheses.md", "evidence-log.md"}
    assert len(blocks) == 4
    assert page.text.count('action="/papers/star"') == 4
    assert page.text.count('class="star-btn') == 4
    assert "Working thesis" in page.text and "Strategy" in page.text
    assert "Core hypotheses" in page.text and "Evidence log" in page.text
    assert '<span class="tag">Draft</span>' in page.text and "min read" in page.text
    assert "paper-card" not in page.text and "pc-num" not in page.text
    assert "in reading order" not in page.text and 'class="dig"' not in page.text
    assert 'class="art art-' not in page.text and "→" not in page.text


def signed(body: bytes, secret: str = "hook-secret") -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_push_notices_from_github(settings, origin, tmp_path, monkeypatch):
    hooked = replace(settings, github_webhook_secret="hook-secret")
    monkeypatch.setattr("app.main.load_settings", lambda: hooked)
    with TestClient(create_app(hooked)) as web:
        assert web.app.state.brain.repo.wait_for_github is False  # with notices, reads don't wait
        web.get("/dev-login?as=dana")
        assert "Changed elsewhere." not in web.get("/page/paradigm.md").text

        ping = b'{"zen": "Design for failure."}'
        assert web.post("/github/push", content=ping, headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": signed(ping, "guess")}).status_code == 401
        assert web.post("/github/push", content=ping, headers={"X-GitHub-Event": "ping"}).status_code == 401
        assert web.post("/github/push", content=ping, headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": signed(ping)}).text == "pong"

        # Ethan pushes from his computer; GitHub's notice makes the copy catch up at once.
        push_from_elsewhere(origin, tmp_path, "paradigm.md", "# Paradigm\n\nChanged elsewhere.\n")
        body = json.dumps({"ref": "refs/heads/main", "after": git("rev-parse", "main", cwd=origin).strip()}).encode()
        headers = {"X-GitHub-Event": "push", "X-Hub-Signature-256": signed(body), "Content-Type": "application/json"}
        caught = web.post("/github/push", content=body, headers=headers)
        assert caught.status_code == 200 and caught.text == "Caught up"
        assert "Changed elsewhere." in web.get("/page/paradigm.md").text
        assert web.post("/github/push", content=body, headers=headers).text == "Already up to date"

        other = json.dumps({"ref": "refs/heads/drafts", "after": "0" * 40}).encode()
        assert "nothing to do" in web.post("/github/push", content=other, headers={**headers, "X-Hub-Signature-256": signed(other)}).text


def test_push_notices_are_off_without_a_secret(web):
    assert web.app.state.brain.repo.wait_for_github is True
    assert web.post("/github/push", content=b"{}", headers={"X-GitHub-Event": "ping"}).status_code == 404
