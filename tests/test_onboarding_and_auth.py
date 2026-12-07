import re
from contextlib import asynccontextmanager
from dataclasses import replace
from html import unescape
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastmcp import Client
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from app.mcp_server import build_mcp, client_label
from app.main import create_app
from app.onboarding import ONBOARDING_COMMAND, ONBOARDING_PROMPT
from app.portal import ASSET_VERSION, register_portal
from app.state import KeyValuePersonState
from tests.conftest import origin_file


async def test_first_visit_is_personal_and_survives_reconnection(brain, settings, origin):
    store = MemoryStore()
    brain.people = KeyValuePersonState(store)
    # Visiting the website or opening its bell does not consume the MCP welcome.
    await brain.people.set("dana", {"notes_seen": "2026-11-17T09:00:00+00:00"})
    dana_settings = replace(settings, dev_user="dana")
    async with Client(build_mcp(dana_settings, brain, None)) as client:
        first = (await client.call_tool("brief_me", {})).data
        assert first["first_time"] is True
        assert first["name"] == "Dana Test"
        assert first["onboarding"]["greeting"] == "Hi Dana, welcome to Team Brain!"
        assert first["onboarding"]["your_space"] == "people/dana/"
        assert "Dana Test" in origin_file(origin, "people/dana/README.md")
        assert "start_with" not in first["onboarding"]
        assert first["onboarding"]["features"][0]["feature"] == "Meeting summaries on autopilot"
        assert isinstance(first["onboarding"]["try_first"], list) and len(first["onboarding"]["try_first"]) > 0
        guide = first["onboarding"]["present_to_user"].lower()
        assert "do not fetch or summarize thesis.md" in guide
        assert "already know" in guide
        assert first["onboarding"]["website"] == settings.base_url
        available = {t.name for t in await client.list_tools()}
        for feature in first["onboarding"]["features"]:
            assert set(feature["tools"]) <= available
            assert feature["example"]

    # A new server instance uses the same stored state, regardless of AI app.
    brain.people = KeyValuePersonState(store)
    async with Client(build_mcp(dana_settings, brain, None)) as client:
        returning = (await client.call_tool("brief_me", {})).data
        assert returning["first_time"] is False
        assert "onboarding" not in returning
        assert returning["last_briefing"]
        assert returning["name"] == "Dana Test"
    assert (await brain.people.get("dana"))["notes_seen"] == "2026-11-17T09:00:00+00:00"

    # Another person still receives their own first-time tour.
    async with Client(build_mcp(settings, brain, None)) as client:
        other = (await client.call_tool("brief_me", {})).data
        assert other["first_time"] is True
        assert other["onboarding"]["greeting"] == "Hi Ethan, welcome to Team Brain!"


async def test_mentor_welcome_offers_only_their_features(brain, settings):
    async with Client(build_mcp(replace(settings, dev_user="ilan"), brain, None)) as client:
        brief = (await client.call_tool("brief_me", {})).data
        welcome = brief["onboarding"]
        assert welcome["greeting"] == "Hi Ilan, welcome to Team Brain!"
        assert welcome["role"] == "mentor"
        assert welcome["your_space"] is None and brief["your_folder"] is None
        feature_names = [f["feature"] for f in welcome["features"]]
        assert "Read Mentor materials" in feature_names
        feature_pages = {p for f in welcome["features"] for p in f.get("pages", [])}
        assert "mentor-materials/" in feature_pages
        assert "Mentor materials" in welcome["purpose"]
        assert "mentor-materials" in welcome["present_to_user"]
        offered = {tool for feature in welcome["features"] for tool in feature["tools"]}
        assert {
            "fetch",
            "search",
            "list_pages",
            "brief_me",
            "list_comments",
            "comment",
            "reply",
            "list_interviews",
            "list_connections",
            "get_person",
        } <= offered
        assert not offered & {
            "brain_rules",
            "whats_new",
            "list_tasks",
            "update_task",
            "write_page",
            "suggest_edit",
            "add_meeting_notes",
            "review_comment",
            "record_decision",
            "add_task",
        }
        assert not brain.repo.exists("people/ilan/README.md")


async def test_welcome_can_be_replayed_without_resetting_first_visit(brain, settings):
    async with Client(build_mcp(settings, brain, None)) as client:
        first = (await client.call_tool("brief_me", {})).data
        before = brain.repo.head()
        replay = (await client.call_tool("brief_me", {"show_intro": True})).data
        assert replay["first_time"] is False
        assert replay["onboarding"] == first["onboarding"]
        assert replay["name"] == "Ethan Lang"
        assert brain.repo.head() == before
        returning = (await client.call_tool("brief_me", {})).data
        assert returning["first_time"] is False
        assert "onboarding" not in returning


async def test_onboarding_prompt_is_available_without_consuming_first_visit(brain, settings):
    async with Client(build_mcp(settings, brain, None)) as client:
        prompts = await client.list_prompts()
        assert "onboarding" in {prompt.name for prompt in prompts}
        result = await client.get_prompt("onboarding")
        assert result.messages[0].content.text == ONBOARDING_PROMPT
        assert await brain.people.get("ethan") == {}
        brief = (await client.call_tool("brief_me", {"show_intro": True})).data
        assert brief["first_time"] is True and brief["onboarding"]["name"] == "Ethan Lang"


def test_codex_is_identified_from_its_client_url():
    assert client_label("https://chatgpt.com/oauth/codex/client.json", None) == "Codex"


@pytest.fixture
def oauth_web(brain, settings):
    production = replace(
        settings, dev_mode=False, base_url="http://localhost",
        jwt_signing_key="test-signing-key-at-least-32-characters",
        storage_encryption_key=Fernet.generate_key().decode(),
    )
    mcp = build_mcp(production, brain, MemoryStore())
    register_portal(mcp, brain, production)
    app = mcp.http_app()
    app.state.oauth_provider = mcp.auth
    with TestClient(app, base_url="http://localhost") as web:
        yield web


def consent_page(web, name="Codex", redirect="http://127.0.0.1:50422/callback"):
    registered = web.post("/register", json={
        "client_name": name,
        "redirect_uris": [redirect],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    })
    assert registered.status_code == 201, registered.text
    response = web.get("/authorize", params={
        "client_id": registered.json()["client_id"],
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": "openid https://www.googleapis.com/auth/userinfo.email",
        "state": "client-state",
        "code_challenge": "a" * 43,
        "code_challenge_method": "S256",
    }, follow_redirects=False)
    assert response.status_code == 302, response.text
    page = web.get(response.headers["location"])
    assert page.status_code == 200, page.text
    return page


def consent_form(page, action):
    return {
        "txn_id": re.search(r'name="txn_id" value="([^"]+)"', page.text).group(1),
        "csrf_token": re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1),
        "submit": "true",
        "action": action,
    }


def test_consent_uses_website_theme_and_preserves_google_redirect(oauth_web):
    page = consent_page(oauth_web)
    assert 'class="oauth-consent"' in page.text
    assert f'/static/brain.css?v={ASSET_VERSION}' in page.text
    assert "Connect your AI" in page.text and "Team Brain" in page.text
    assert "Codex" in page.text and "http://127.0.0.1:50422/callback" in page.text
    assert "gofastmcp.com/assets" not in page.text and "<style>" not in page.text
    assert "font-src 'self'" in page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "unsafe-inline" not in page.headers["content-security-policy"]
    assert len(page.content) == int(page.headers["content-length"])
    assert "set-cookie" in page.headers
    assert oauth_web.get(f"/static/brain.css?v={ASSET_VERSION}").status_code == 200
    approved = oauth_web.post("/consent", data=consent_form(page, "approve"), follow_redirects=False)
    assert approved.status_code == 302, approved.text
    target = urlparse(approved.headers["location"])
    assert target.hostname == "accounts.google.com"
    query = parse_qs(target.query)
    assert query["client_id"] == ["id"]
    assert query["redirect_uri"] == ["http://localhost/auth/callback"]
    assert "set-cookie" in approved.headers


def test_cancel_returns_denial_to_the_client(oauth_web):
    page = consent_page(oauth_web)
    canceled = oauth_web.post("/consent", data=consent_form(page, "deny"), follow_redirects=False)
    assert canceled.status_code == 302
    callback = urlparse(canceled.headers["location"])
    assert callback.hostname == "127.0.0.1"
    assert parse_qs(callback.query)["error"] == ["access_denied"]
    assert parse_qs(callback.query)["state"] == ["client-state"]


def test_consent_keeps_csrf_validation_and_browser_binding(oauth_web):
    page = consent_page(oauth_web)
    form = consent_form(page, "approve")
    invalid = oauth_web.post("/consent", data={**form, "csrf_token": "wrong"}, follow_redirects=False)
    assert invalid.status_code == 400
    oauth_web.cookies.clear()
    other_browser = oauth_web.post("/consent", data=form, follow_redirects=False)
    assert other_browser.status_code == 403
    assert oauth_web.get("/consent?txn_id=missing").status_code == 400


def test_client_names_remain_escaped(oauth_web):
    page = consent_page(oauth_web, name='<script>alert("client")</script>')
    assert '<script>alert("client")</script>' not in page.text
    assert "&lt;script&gt;" in page.text


def test_google_callback_shows_welcome_and_preserves_client_handoff(oauth_web, monkeypatch):
    provider = oauth_web.app.state.oauth_provider

    class TokenClient:
        async def fetch_token(self, **kwargs):
            return {"access_token": "private-upstream-token", "refresh_token": "private-refresh-token", "expires_in": 3600}

    @asynccontextmanager
    async def upstream():
        yield TokenClient()

    monkeypatch.setattr(provider, "_upstream_oauth_client", upstream)
    page = consent_page(oauth_web)
    approved = oauth_web.post("/consent", data=consent_form(page, "approve"), follow_redirects=False)
    google_state = parse_qs(urlparse(approved.headers["location"]).query)["state"][0]
    complete = oauth_web.get("/auth/callback", params={"code": "google-test-code", "state": google_state}, follow_redirects=False)
    assert complete.status_code == 200, complete.text
    assert "Copy this to a new chat and you're done." in complete.text
    assert "Copy onboarding prompt" in complete.text
    assert f'data-onboarding="{ONBOARDING_COMMAND}"' in complete.text
    assert "Finish connecting" not in complete.text
    assert '/static/onboarding.js?v=' in complete.text
    assert oauth_web.get('/static/onboarding.js').status_code == 200
    assert "private-upstream-token" not in complete.text and "private-refresh-token" not in complete.text
    assert complete.headers["cache-control"] == "no-store"
    assert complete.headers["referrer-policy"] == "no-referrer"
    assert "Max-Age=0" in complete.headers["set-cookie"]
    handoff = re.search(r'<button[^>]+id="copy-onboarding"[^>]*>', complete.text).group(0)
    target = re.search(r'data-callback="([^"]+)"', handoff).group(1)
    callback = urlparse(unescape(target))
    query = parse_qs(callback.query)
    assert callback.hostname == "127.0.0.1" and callback.port == 50422
    assert callback.path == "/callback" and query["state"] == ["client-state"]
    assert query["iss"] == ["http://localhost/"]
    stored = oauth_web.portal.call(lambda: provider._code_store.get(key=query["code"][0]))
    assert stored.code_challenge == "a" * 43 and stored.code_challenge_method == "S256"
    assert stored.redirect_uri == "http://127.0.0.1:50422/callback"


def test_failed_google_sign_in_does_not_show_a_welcome(oauth_web):
    page = consent_page(oauth_web)
    approved = oauth_web.post("/consent", data=consent_form(page, "approve"), follow_redirects=False)
    state = parse_qs(urlparse(approved.headers["location"]).query)["state"][0]
    refused = oauth_web.get("/auth/callback", params={"error": "access_denied", "state": state}, follow_redirects=False)
    assert refused.status_code == 302
    assert parse_qs(urlparse(refused.headers["location"]).query)["error"] == ["access_denied"]
    assert "welcome tour" not in refused.text
    invalid = oauth_web.get("/auth/callback?code=unknown&state=unknown")
    assert invalid.status_code == 400 and "welcome tour" not in invalid.text
    assert oauth_web.get("/preview/mcp-sign-in").status_code == 404
    assert oauth_web.post("/preview/mcp-sign-in", data={"action": "approve"}).status_code == 404


def test_design_preview_allows_clicking_through_without_google(settings):
    with TestClient(create_app(settings)) as web:
        page = web.get("/preview/mcp-sign-in")
        assert page.status_code == 200
        assert "Design preview only" in page.text
        invalid = web.post("/preview/mcp-sign-in", data={"action": "approve", "csrf_token": "wrong"})
        assert invalid.status_code == 400
        welcome = web.post("/preview/mcp-sign-in", data=consent_form(page, "approve"))
        assert welcome.status_code == 200 and "Copy this to a new chat and you're done." in welcome.text
        assert 'data-callback=""' in welcome.text
        assert f'data-onboarding="{ONBOARDING_COMMAND}"' in welcome.text
        assert welcome.text.count('<button') == 1 and welcome.text.count('<p ') == 1
        assert 'Window too small?' not in page.text and 'Open in a new tab' not in page.text
        assert "code=" not in welcome.text
