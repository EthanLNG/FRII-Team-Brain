"""Security regression tests for Team Brain hardening fixes."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from fastmcp import Client
from fastmcp.exceptions import AuthorizationError
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from app.brain import Actor
from app.comments import comments_path
from app.config import parse_team
from app.main import create_app
from app.mcp_server import build_mcp, team_check
from app.mentor_oauth import MentorOAuthProvider
from app.portal import MAX_WEBHOOK, safe_back
from app.repo import GitError, GitRepo
from app.rules import RuleError
from app.state import MentorStore


@pytest.fixture
def web(settings, monkeypatch):
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    with TestClient(create_app(settings)) as client:
        yield client


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html) or re.search(
        r'name="csrf-token" content="([^"]+)"', html
    )
    assert match is not None
    return match.group(1)


# ---------------------------------------------------------------------------
# High #1: Non-admin meeting mentor visibility & mentor summary protection
# ---------------------------------------------------------------------------


def test_non_admin_cannot_bypass_meeting_mentor_visibility_or_summary(brain, ethan, dana, noa):
    # Non-admin cannot create a new meeting marked visible to mentors via write().
    with pytest.raises(RuleError, match="Only an admin can change whether a meeting is visible"):
        brain.write(
            dana,
            "meetings/2026-12-01-sneaky.md",
            "# Sneaky\n\n- Date: 2026-12-01\n- Mentors: visible\n\n## Summary\n\nHi.\n",
            "Try to share meeting",
        )

    # Non-admin creates a private meeting normally.
    private_path = brain.add_meeting(
        dana,
        "Internal Sync",
        "SECRET_TRANSCRIPT_LINE",
        date="2026-12-01",
        summary="Team internal summary.",
        mentor_summary="Mentor safe summary.",
        mentor_visible=True,  # ignored for non-admin
    )["saved"]
    assert not brain.is_meeting_visible_to_mentors(private_path)

    # Non-admin cannot add "- Mentors: visible" via edit().
    with pytest.raises(RuleError, match="Only an admin can change whether a meeting is visible"):
        brain.edit(
            dana,
            private_path,
            "- Kind: transcript",
            "- Kind: transcript\n- Mentors: visible",
            "Try to flip visibility",
        )

    # Non-admin cannot add "- Mentors: visible" via write() with base_revision.
    raw, rev = brain.repo.read_with_revision(private_path)
    assert raw is not None and rev is not None
    with pytest.raises(RuleError, match="Only an admin can change whether a meeting is visible"):
        brain.write(
            dana,
            private_path,
            raw.replace("- Kind: transcript", "- Kind: transcript\n- Mentors: visible", 1),
            "Try to overwrite visibility",
            base_revision=rev,
        )

    # Non-admin cannot add "- Mentors: visible" via an approved suggestion!
    sug_vis = brain.comments.suggest(
        dana,
        private_path,
        "- Kind: transcript",
        "- Kind: transcript\n- Mentors: visible",
        "Share with mentors",
        approve=True,
    )
    brain.comments.act(noa, private_path, sug_vis["id"], "agree")
    brain.comments.act(ethan, private_path, sug_vis["id"], "agree")
    with pytest.raises(RuleError, match="Only an admin can change whether a meeting is visible"):
        brain.comments.act(dana, private_path, sug_vis["id"], "accept")

    # Admin shares the dual-summary meeting.
    brain.set_meeting_mentor_visibility(ethan, private_path, True)
    assert brain.is_meeting_visible_to_mentors(private_path)

    # Non-admin cannot hide a shared meeting via edit().
    with pytest.raises(RuleError, match="Only an admin can change whether a meeting is visible"):
        brain.edit(dana, private_path, "- Mentors: visible\n", "", "Try to unshare")

    # Non-admin cannot remove or empty "## Mentor summary" on a shared meeting via edit() or write().
    with pytest.raises(RuleError, match="Only an admin can remove a mentor summary"):
        brain.edit(
            dana,
            private_path,
            "## Mentor summary\n\nMentor safe summary.\n",
            "",
            "Strip mentor summary",
        )
    with pytest.raises(RuleError, match="Only an admin can remove a mentor summary"):
        brain.edit(
            dana,
            private_path,
            "Mentor safe summary.",
            "   ",
            "Empty mentor summary",
        )

    raw_shared, rev_shared = brain.repo.read_with_revision(private_path)
    assert raw_shared is not None and rev_shared is not None
    with pytest.raises(RuleError, match="Only an admin can remove a mentor summary"):
        brain.write(
            dana,
            private_path,
            raw_shared.replace("## Mentor summary\n\nMentor safe summary.\n\n", ""),
            "Overwrite without mentor summary",
            base_revision=rev_shared,
        )

    # Non-admin cannot remove "## Mentor summary" via an approved suggestion!
    sug_strip = brain.comments.suggest(
        dana,
        private_path,
        "Mentor safe summary.",
        "",
        "Remove mentor summary text",
        approve=True,
    )
    brain.comments.act(noa, private_path, sug_strip["id"], "agree")
    brain.comments.act(ethan, private_path, sug_strip["id"], "agree")
    with pytest.raises(RuleError, match="Only an admin can remove a mentor summary"):
        brain.comments.act(dana, private_path, sug_strip["id"], "accept")

    # Non-admin CAN still make normal edits that preserve visibility and mentor summary.
    edited = brain.edit(
        dana,
        private_path,
        "Team internal summary.",
        "Updated team internal summary.",
        "Refine team summary",
    )
    assert edited["saved"] == private_path

    # Admin CAN remove mentor summary and hide the meeting.
    brain.edit(
        ethan,
        private_path,
        "## Mentor summary\n\nMentor safe summary.\n",
        "",
        "Admin removes mentor summary",
    )
    brain.set_meeting_mentor_visibility(ethan, private_path, False)
    assert not brain.is_meeting_visible_to_mentors(private_path)


# ---------------------------------------------------------------------------
# High #2: Interview linked file restrictions & path normalization
# ---------------------------------------------------------------------------


async def test_interview_links_normalized_and_restricted_for_mentors(web, settings, ethan):
    brain = web.app.state.brain

    # Path traversal and hidden files rejected in Interviews.fields().
    for bad_link in (
        "../thesis.md",
        "interviews/../people/ethan/README.md",
        ".git/config.md",
        "javascript:alert(1)",
    ):
        with pytest.raises(RuleError):
            brain.interviews.add(
                ethan,
                {
                    "date": "2026-12-01",
                    "interviewees": [{"name": "Test User", "role": "Role"}],
                    "link": bad_link,
                },
            )

    # Relative path is canonicalized via normalize_path, and HTTP/HTTPS case-insensitively accepted.
    canon = brain.interviews.add(
        ethan,
        {
            "date": "2026-12-01",
            "interviewees": [{"name": "Canon Person", "role": "Principal"}],
            "link": "./interviews/sample.md",
        },
    )
    assert brain.interviews.get(canon["id"])["link"] == "interviews/sample.md"

    ext = brain.interviews.add(
        ethan,
        {
            "date": "2026-12-01",
            "interviewees": [{"name": "External Person", "role": "Director"}],
            "link": "HTTPS://example.com/notes",
        },
    )
    assert brain.interviews.get(ext["id"])["link"] == "HTTPS://example.com/notes"

    # Seed team-only files, private meeting, shared dual-summary meeting, and "http..."-named file.
    brain.write(
        ethan,
        "people/ethan/secret.md",
        "# Ethan Secret\n\n## Notes\n\nSECRET_PERSONAL_NOTE\n",
        "Add personal note",
    )
    brain.write(
        ethan,
        "http-secret.md",
        "# HTTP Named File\n\n## Notes\n\nHTTP_PREFIX_SECRET_CONTENT\n",
        "Add file starting with http",
    )
    private_meeting = brain.add_meeting(
        ethan,
        "Private Strategy",
        "PRIVATE_MEETING_TRANSCRIPT",
        date="2026-12-02",
        summary="PRIVATE_MEETING_SUMMARY",
        mentor_visible=False,
    )["saved"]
    shared_meeting = brain.add_meeting(
        ethan,
        "Shared Advisory",
        "SHARED_RAW_TRANSCRIPT_SECRET",
        date="2026-12-03",
        summary="SHARED_TEAM_ONLY_SUMMARY",
        mentor_summary="SHARED_MENTOR_SAFE_SUMMARY",
        mentor_visible=True,
    )["saved"]

    iv_personal = brain.interviews.add(
        ethan,
        {
            "date": "2026-12-02",
            "interviewees": [{"name": "Personal Linker", "role": "VP"}],
            "link": "people/ethan/secret.md",
        },
    )["id"]
    iv_private_mtg = brain.interviews.add(
        ethan,
        {
            "date": "2026-12-02",
            "interviewees": [{"name": "Private Meeting Linker", "role": "VP"}],
            "link": private_meeting,
        },
    )["id"]
    iv_shared_mtg = brain.interviews.add(
        ethan,
        {
            "date": "2026-12-03",
            "interviewees": [{"name": "Shared Meeting Linker", "role": "Dean"}],
            "link": shared_meeting,
        },
    )["id"]
    iv_http_name = brain.interviews.add(
        ethan,
        {
            "date": "2026-12-03",
            "interviewees": [{"name": "Http Name Linker", "role": "Lead"}],
            "link": "http-secret.md",
        },
    )["id"]
    iv_normal = brain.interviews.add(
        ethan,
        {
            "date": "2026-12-04",
            "interviewees": [{"name": "Normal Guest", "role": "Teacher"}],
            "summary": "Great conversation.",
        },
        transcript="NORMAL_INTERVIEW_TRANSCRIPT_LINE",
    )["id"]

    # Sign in as restricted mentor Ilan.
    web.get("/dev-login?as=ilan")

    # 1. Personal file link: no content leak and no /page/ link.
    r_personal = web.get(f"/interviews/{iv_personal}")
    assert r_personal.status_code == 200
    assert "SECRET_PERSONAL_NOTE" not in r_personal.text
    assert "people/ethan/secret.md" not in r_personal.text

    # 2. Private meeting link: no content leak and no /page/ link.
    r_priv = web.get(f"/interviews/{iv_private_mtg}")
    assert r_priv.status_code == 200
    assert "PRIVATE_MEETING_TRANSCRIPT" not in r_priv.text
    assert "PRIVATE_MEETING_SUMMARY" not in r_priv.text
    assert private_meeting not in r_priv.text

    # 3. Shared meeting link: ONLY mentor-safe summary shown, NEVER raw transcript or team summary.
    r_shared = web.get(f"/interviews/{iv_shared_mtg}")
    assert r_shared.status_code == 200
    assert "SHARED_MENTOR_SAFE_SUMMARY" in r_shared.text
    assert "SHARED_RAW_TRANSCRIPT_SECRET" not in r_shared.text
    assert "SHARED_TEAM_ONLY_SUMMARY" not in r_shared.text

    # 4. File starting with "http" (not "http://"): never treated as external link or leaked.
    r_http = web.get(f"/interviews/{iv_http_name}")
    assert r_http.status_code == 200
    assert "HTTP_PREFIX_SECRET_CONTENT" not in r_http.text
    assert 'href="http-secret.md"' not in r_http.text

    # 5. Normal interview transcript in interviews/ still readable.
    r_normal = web.get(f"/interviews/{iv_normal}")
    assert r_normal.status_code == 200
    assert "NORMAL_INTERVIEW_TRANSCRIPT_LINE" in r_normal.text

    # 6. External https:// link still opens with target="_blank".
    r_ext = web.get(f"/interviews/{ext['id']}")
    assert r_ext.status_code == 200
    assert 'href="HTTPS://example.com/notes"' in r_ext.text
    assert 'target="_blank"' in r_ext.text

    # 7. MCP list_interviews and get_person also redact unreadable internal links for restricted mentor.
    mentor_mcp = build_mcp(replace(settings, dev_user="ilan"), brain, store=None)
    async with Client(mentor_mcp) as client:
        listed = (await client.call_tool("list_interviews", {})).data["interviews"]
        by_id = {item["id"]: item for item in listed}
        assert by_id[iv_personal]["transcript"] is None
        assert by_id[iv_private_mtg]["transcript"] is None
        assert by_id[iv_http_name]["transcript"] is None
        assert by_id[iv_shared_mtg]["transcript"] == shared_meeting
        assert by_id[ext["id"]]["transcript"] == "HTTPS://example.com/notes"

        person = (await client.call_tool("get_person", {"name": "Personal Linker"})).data
        assert person["interviews"][0]["transcript"] is None


# ---------------------------------------------------------------------------
# High #3: Restricted mentor comment / notification / based_on isolation
# ---------------------------------------------------------------------------


def test_mentor_comment_notification_and_based_on_isolation(web, ethan, dana, ilan):
    brain = web.app.state.brain
    meeting = brain.add_meeting(
        ethan,
        "Curriculum Advisory",
        "We agreed. RAW_TRANSCRIPT_LEAK_MARKER mentioned @Ilan here.",
        date="2026-12-05",
        summary="Internal team recap.",
        mentor_summary="We agreed on the curriculum pilot.",
        mentor_visible=True,
    )["saved"]

    # 1. Comment on raw transcript with a short passage ("We agreed.") that ALSO appears in mentor summary!
    c_transcript = brain.comments.comment(
        dana,
        meeting,
        "@Ilan secret transcript comment",
        passage="We agreed.",
    )
    # 2. Legitimate comment on mentor summary.
    c_safe = brain.comments.comment(
        dana,
        meeting,
        "@Ilan legitimate summary question",
        passage="We agreed on the curriculum pilot.",
    )
    # 3. Inject an empty-anchor thread directly in the meeting comments JSON (fail-closed check).
    cfile = comments_path(meeting)
    raw_json = json.loads(brain.repo.read(cfile) or "{}")
    raw_json["threads"].append(
        {
            "id": "e0e0e0",
            "kind": "comment",
            "status": "open",
            "by": "Dana Test",
            "slug": "dana",
            "via": "the website",
            "at": "2026-12-05T12:00:00+00:00",
            "anchor": None,
            "quote": "",
            "passage": None,
            "text": "@Ilan empty anchor leak attempt",
            "based_on": None,
            "votes": {},
            "events": [],
        }
    )
    brain.repo.apply(
        {cfile: json.dumps(raw_json, indent=1) + "\n"},
        author=ethan.member,
        message="Inject empty-anchor thread for security test",
        expected=None,
    )

    # 4. Comment on thesis.md with private based_on.
    c_thesis = brain.comments.comment(
        dana,
        "thesis.md",
        "Checking alignment with internal notes.",
        passage="We will make Israel's education system the best in the world.",
        based_on="people/ethan/README.md",
    )

    # filter_meeting_comments_for_mentor keeps ONLY the legitimate mentor-summary comment.
    kept = brain.filter_meeting_comments_for_mentor(meeting, brain.comments.threads(meeting))
    assert [t["id"] for t in kept] == [c_safe["id"]]

    # Bell notifications for mentor exclude both transcript and empty-anchor mentions.
    bell = brain.bell.gather(ilan.member)
    quotes = [n.get("quote") or "" for n in bell["notes"]]
    assert any("legitimate summary question" in q for q in quotes)
    assert not any("secret transcript comment" in q for q in quotes)
    assert not any("empty anchor leak attempt" in q for q in quotes)

    # CommentBoard.list() filters meeting threads and strips unreadable based_on for mentor.
    all_list = brain.comments.list(member=ilan.member)["comments"]
    all_ids = {c["id"] for c in all_list}
    assert c_safe["id"] in all_ids
    assert c_transcript["id"] not in all_ids
    assert "e0e0e0" not in all_ids
    thesis_item = next(c for c in all_list if c["id"] == c_thesis["id"])
    assert "based_on" not in thesis_item

    mtg_list = brain.comments.list(path=meeting, member=ilan.member)["comments"]
    assert [c["id"] for c in mtg_list] == [c_safe["id"]]

    # Mentor cannot act (reply/resolve) on a hidden transcript comment.
    with pytest.raises(RuleError, match="no comment"):
        brain.comments.act(ilan, meeting, c_transcript["id"], "reply", "Sneaky reply")

    # Mentor commenting on a meeting anchors strictly against mentor_meeting_text.
    with pytest.raises(RuleError, match="isn't in the page"):
        brain.comments.comment(ilan, meeting, "Probing transcript", passage="RAW_TRANSCRIPT_LEAK_MARKER")

    # based_on existence oracle closed: existing vs non-existent private file return identical error.
    with pytest.raises(RuleError) as exc_exists:
        brain.comments.comment(
            ilan,
            "thesis.md",
            "Probing existing file",
            passage="best in the world",
            based_on="people/ethan/README.md",
        )
    with pytest.raises(RuleError) as exc_missing:
        brain.comments.comment(
            ilan,
            "thesis.md",
            "Probing missing file",
            passage="best in the world",
            based_on="people/ethan/nonexistent-secret.md",
        )
    assert str(exc_exists.value) == str(exc_missing.value)
    assert "no page at" not in str(exc_missing.value)

    # Website checks as restricted mentor Ilan.
    web.get("/dev-login?as=ilan")
    notif_html = web.get("/notifications").text
    assert "legitimate summary question" in notif_html
    assert "secret transcript comment" not in notif_html
    assert "empty anchor leak attempt" not in notif_html

    thesis_html = web.get("/page/thesis.md").text
    assert "Checking alignment with internal notes." in thesis_html
    assert "people/ethan/README.md" not in thesis_html

    mtg_html = web.get(f"/page/{meeting}").text
    assert "legitimate summary question" in mtg_html
    assert "secret transcript comment" not in mtg_html
    assert "empty anchor leak attempt" not in mtg_html

    mentor_csrf = csrf_of(mtg_html)
    blocked_act = web.post(
        "/comments/act",
        data={
            "csrf": mentor_csrf,
            "path": meeting,
            "id": c_transcript["id"],
            "action": "reply",
            "text": "Should fail",
        },
        headers={"X-Brain-Fetch": "1"},
    )
    assert blocked_act.status_code == 400


# ---------------------------------------------------------------------------
# High #4: Open redirect hardening
# ---------------------------------------------------------------------------


def test_open_redirects_blocked(web):
    for evil in (
        r"/\evil.com",
        "/\t/evil.com",
        "/\r\nLocation: https://evil.com",
        "//evil.com",
        "https://evil.com/path",
        "http://evil.com",
        "javascript:alert(1)",
        "",
        None,
    ):
        assert safe_back(evil, "/") == "/", evil

    assert safe_back("/papers?tab=all#top", "/") == "/papers?tab=all#top"

    # /login and /dev-login reject backslash and control-char redirects.
    for payload in (r"/\evil.com", "/%09/evil.com", "//evil.com", "https://evil.com"):
        r_login = web.get(f"/login?next={payload}", follow_redirects=False)
        assert r_login.status_code == 303
        assert "evil.com" not in r_login.headers["location"]
        assert r_login.headers["location"] == "/dev-login?next=/"

        r_dev = web.get(f"/dev-login?as=ethan&next={payload}", follow_redirects=False)
        assert r_dev.status_code == 303
        assert r_dev.headers["location"] == "/"

    # Form back parameter also rejects backslash redirects.
    web.get("/dev-login?as=ethan")
    token = csrf_of(web.get("/papers").text)
    starred = web.post(
        "/papers/star",
        data={"csrf": token, "path": "thesis.md", "back": r"/\evil.com"},
        follow_redirects=False,
    )
    assert starred.status_code == 303
    assert starred.headers["location"] == "/papers"


# ---------------------------------------------------------------------------
# Medium #5: CSRF protection on POST /mentor-login
# ---------------------------------------------------------------------------


def test_mentor_login_csrf_and_session_preservation(web, settings):
    rec = asyncio.run(web.app.state.mentors.regenerate_code("ilan", base_team=settings.team))
    code = rec["code"]

    # 1. Missing CSRF on unauthenticated session -> 400 and no session cookie set.
    web.cookies.clear()
    no_csrf = web.post("/mentor-login", data={"code": code}, follow_redirects=False)
    assert no_csrf.status_code == 400
    assert "set-cookie" not in no_csrf.headers

    # 2. Signed-in teammate is NOT logged out or clobbered by a cross-site POST /mentor-login!
    web.get("/dev-login?as=ethan")
    assert "Hi Ethan" in web.get("/").text
    csrf_fail = web.post(
        "/mentor-login",
        data={"csrf": "wrong-csrf-token", "code": code},
        follow_redirects=False,
    )
    assert csrf_fail.status_code == 400
    assert "set-cookie" not in csrf_fail.headers
    # Ethan is STILL signed in!
    assert "Hi Ethan" in web.get("/").text
    # Mentor code was NOT consumed!
    still_unused = asyncio.run(
        web.app.state.mentors.record_for("ilan", base_team=settings.team, force=True)
    )
    assert still_unused is not None and still_unused["code_web_used"] is False

    # 3. Valid CSRF fetched from GET / allows mentor login.
    web.cookies.clear()
    landing = web.get("/")
    assert landing.status_code == 200
    token = csrf_of(landing.text)
    ok = web.post("/mentor-login", data={"csrf": token, "code": code}, follow_redirects=False)
    assert ok.status_code == 303 and ok.headers["location"] == "/"


# ---------------------------------------------------------------------------
# Medium #6: Clear prior session on /mentor-oauth/login
# ---------------------------------------------------------------------------


def test_mentor_oauth_login_clears_prior_session(web, settings):
    rec = asyncio.run(web.app.state.mentors.regenerate_code("ilan", base_team=settings.team))
    code = rec["code"]

    # Browser starts signed in as admin teammate Ethan.
    web.get("/dev-login?as=ethan")
    assert "Hi Ethan" in web.get("/").text

    # Register an OAuth client and begin mentor OAuth flow in the same browser.
    reg = web.post(
        "/mentor-oauth/register",
        json={
            "client_name": "Claude",
            "redirect_uris": ["http://127.0.0.1:50555/callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert reg.status_code == 201
    client_id = reg.json()["client_id"]

    verifier = "v" * 48
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    authz = web.get(
        "/mentor-oauth/authorize",
        params={
            "client_id": client_id,
            "redirect_uri": "http://127.0.0.1:50555/callback",
            "response_type": "code",
            "scope": "mentor",
            "state": "st-1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )
    assert authz.status_code == 302
    login_page = web.get(authz.headers["location"])
    txn = re.search(r'name="txn" value="([^"]+)"', login_page.text).group(1)
    csrf_tok = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)

    approved = web.post(
        "/mentor-oauth/login",
        data={"txn": txn, "csrf_token": csrf_tok, "action": "approve", "code": code},
        follow_redirects=False,
    )
    assert approved.status_code == 200

    # Prior Ethan session must be completely cleared: browser is now restricted mentor Ilan!
    home = web.get("/")
    assert "Hi, Ilan" in home.text
    assert "Hi Ethan" not in home.text
    assert web.get("/tasks").status_code == 403


# ---------------------------------------------------------------------------
# Medium #7: Fail-closed email_verified in /mcp team_check
# ---------------------------------------------------------------------------


def test_mcp_team_check_email_verified_fail_closed(settings):
    check = team_check(settings.team)

    for bad_verified in (None, False, "false", "False", 0, ""):
        claims = {"email": "ethan@example.com"}
        if bad_verified is not None:
            claims["email_verified"] = bad_verified
        ctx = SimpleNamespace(token=SimpleNamespace(claims=claims))
        with pytest.raises(AuthorizationError, match="Verify"):
            check(ctx)

    for ok_verified in (True, "true", "True"):
        ctx = SimpleNamespace(
            token=SimpleNamespace(claims={"email": "ethan@example.com", "email_verified": ok_verified})
        )
        assert check(ctx) is True


# ---------------------------------------------------------------------------
# Medium #8: Cache-Control: no-store & Referrer-Policy: no-referrer
# ---------------------------------------------------------------------------


def test_cache_control_and_referrer_policy_headers(web, settings):
    web.get("/dev-login?as=ethan")

    for url in ("/", "/papers", "/meetings"):
        res = web.get(url)
        assert res.status_code == 200
        assert res.headers.get("cache-control") == "no-store", url

    for sensitive in ("/settings", "/connect"):
        res = web.get(sensitive)
        assert res.status_code == 200
        assert res.headers.get("cache-control") == "no-store", sensitive
        assert res.headers.get("referrer-policy") == "no-referrer", sensitive

    # Mentor /connect also carries Cache-Control: no-store and Referrer-Policy: no-referrer.
    web.get("/dev-login?as=ilan")
    mentor_connect = web.get("/connect")
    assert mentor_connect.status_code == 200
    assert mentor_connect.headers.get("cache-control") == "no-store"
    assert mentor_connect.headers.get("referrer-policy") == "no-referrer"


# ---------------------------------------------------------------------------
# Medium #9: Pre-lock code format check, name validation, lockout, TTL, rate limit
# ---------------------------------------------------------------------------


def test_mentor_code_format_lockout_ttl_and_rate_limiting(web, settings):
    # 1. Pre-lock format validation: malformed code never touches backing store.
    calls: list[str] = []

    class SpyStore(MemoryStore):
        async def get(self, key, *, collection=None):
            calls.append(f"get:{collection}:{key}")
            return await super().get(key, collection=collection)

    spy = SpyStore()
    store = MentorStore(spy)
    for bad in ("", "hello", "MNT-0000-1111-IIII", "MNT-ABCD-EFGH", "MNT-ABCD-EFGH-IJKL"):
        assert asyncio.run(store.claim_web_code(bad, base_team=settings.team)) is None
        assert asyncio.run(store.consume_ai_code(bad, base_team=settings.team)) is None
    assert calls == []

    # 2. Mentor name disallows < and >.
    with pytest.raises(RuleError, match="'<' or '>'"):
        asyncio.run(store.add_mentor("<script>alert(1)</script>", base_team=settings.team))

    # 3. Client registration passes 30-day TTL to backing store.
    put_ttls: list[tuple[str | None, float | None]] = []

    class TTLStore(MemoryStore):
        async def put(self, key, value, *, collection=None, ttl=None):
            put_ttls.append((collection, ttl))
            return await super().put(key, value, collection=collection, ttl=ttl)

    ttl_store = TTLStore()
    provider = MentorOAuthProvider(settings, store, ttl_store)
    from mcp.shared.auth import OAuthClientInformationFull

    client_info = OAuthClientInformationFull(
        client_id="cid-ttl-test",
        redirect_uris=["http://127.0.0.1:9999/cb"],
    )
    asyncio.run(provider.register_client(client_info))
    assert (MentorOAuthProvider.CLIENTS_COLLECTION, 90 * 24 * 3600) in put_ttls
    assert MentorOAuthProvider.TOKEN_TTL == 90 * 24 * 3600
    assert MentorOAuthProvider.REFRESH_TTL == 90 * 24 * 3600

    # Verify team Google OAuth provider is also configured for 90-day (3-month) tokens.
    from cryptography.fernet import Fernet
    from dataclasses import replace as dc_replace
    from app.mcp_server import OAUTH_SESSION_TTL, build_auth
    prod_settings = dc_replace(settings, storage_encryption_key=Fernet.generate_key().decode())
    google_auth = build_auth(prod_settings, MemoryStore())
    assert OAUTH_SESSION_TTL == 90 * 24 * 3600
    assert google_auth._fastmcp_access_token_expiry_seconds == 90 * 24 * 3600
    assert google_auth._fallback_refresh_token_expiry_seconds == 90 * 24 * 3600

    # 4. Per-txn 5-attempt lockout on /mentor-oauth/login.
    rec = asyncio.run(web.app.state.mentors.regenerate_code("ilan", base_team=settings.team))
    valid_code = rec["code"]

    reg = web.post(
        "/mentor-oauth/register",
        json={
            "client_name": "Cursor",
            "redirect_uris": ["http://127.0.0.1:50666/cb"],
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        headers={"X-Forwarded-For": "198.51.100.10"},
    )
    assert reg.status_code == 201
    cid = reg.json()["client_id"]
    authz = web.get(
        "/mentor-oauth/authorize",
        params={
            "client_id": cid,
            "redirect_uri": "http://127.0.0.1:50666/cb",
            "response_type": "code",
            "scope": "mentor",
            "state": "lockout-state",
            "code_challenge": "a" * 43,
            "code_challenge_method": "S256",
        },
        headers={"X-Forwarded-For": "198.51.100.10"},
        follow_redirects=False,
    )
    login_page = web.get(authz.headers["location"])
    txn = re.search(r'name="txn" value="([^"]+)"', login_page.text).group(1)
    csrf_tok = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)

    for attempt in range(5):
        resp = web.post(
            "/mentor-oauth/login",
            data={
                "txn": txn,
                "csrf_token": csrf_tok,
                "action": "approve",
                "code": "MNT-AAAA-BBBB-CCCC",
            },
            headers={"X-Forwarded-For": "198.51.100.10"},
            follow_redirects=False,
        )
        assert resp.status_code == 401, attempt

    # 6th attempt even with the REAL valid code must fail with 400 (txn deleted) and NOT burn code.
    after_lockout = web.post(
        "/mentor-oauth/login",
        data={
            "txn": txn,
            "csrf_token": csrf_tok,
            "action": "approve",
            "code": valid_code,
        },
        headers={"X-Forwarded-For": "198.51.100.10"},
        follow_redirects=False,
    )
    assert after_lockout.status_code == 400
    still_valid = asyncio.run(
        web.app.state.mentors.record_for("ilan", base_team=settings.team, force=True)
    )
    assert still_valid is not None and still_valid["code"] == valid_code

    # 5. Rate limiting on POST /mentor-login (20 attempts per 5 minutes -> 21st returns 429).
    web.cookies.clear()
    login_csrf = csrf_of(web.get("/").text)
    ip_hdr = {"X-Forwarded-For": "203.0.113.77"}
    for _ in range(20):
        res = web.post(
            "/mentor-login",
            data={"csrf": login_csrf, "code": "MNT-2222-3333-4444"},
            headers=ip_hdr,
            follow_redirects=False,
        )
        assert res.status_code == 401
    limited = web.post(
        "/mentor-login",
        data={"csrf": login_csrf, "code": "MNT-2222-3333-4444"},
        headers=ip_hdr,
        follow_redirects=False,
    )
    assert limited.status_code == 429


# ---------------------------------------------------------------------------
# Medium #10: Streaming webhook size enforcement (5 MB cap, including chunked)
# ---------------------------------------------------------------------------


def test_webhook_streaming_size_limit(settings, monkeypatch):
    hooked = replace(settings, github_webhook_secret="hook-secret")
    monkeypatch.setattr("app.main.load_settings", lambda: hooked)
    with TestClient(create_app(hooked)) as client:
        assert MAX_WEBHOOK == 5_000_000

        # 1. Oversized Content-Length rejected with 413.
        big_cl = client.post(
            "/github/push",
            content=b"x" * 10,
            headers={"Content-Length": str(MAX_WEBHOOK + 1), "X-GitHub-Event": "push"},
        )
        assert big_cl.status_code == 413

        # 2. Chunked stream (no Content-Length) exceeding 5 MB rejected with 413.
        def big_chunks():
            chunk = b"a" * 1_000_000
            for _ in range(6):
                yield chunk

        chunked = client.post(
            "/github/push",
            content=big_chunks(),
            headers={"X-GitHub-Event": "push"},
        )
        assert chunked.status_code == 413


# ---------------------------------------------------------------------------
# Low hardening fixes
# ---------------------------------------------------------------------------


def test_low_hardening_fixes(web, brain, ethan, origin, tmp_path, monkeypatch):
    # 1. since_commit="--help" rejected safely in repo.log() and brain.whats_new().
    commits = brain.repo.log(since_commit="--help", limit=5)
    assert len(commits) >= 1
    assert len(brain.whats_new(since="--help", limit=5)) >= 1
    assert len(brain.repo.log(since_commit="-p", limit=5)) >= 1

    # 2. repo._safe_file blocks symlinks and path traversal in read() and apply().
    brain.repo.ensure()
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("OUTSIDE_SECRET", encoding="utf-8")
    link_path = brain.repo.path / "symlink-leak.md"
    os.symlink(outside, link_path)
    try:
        assert brain.repo.read("symlink-leak.md") is None
        with pytest.raises(GitError, match="Symlink"):
            brain.repo.apply(
                {"symlink-leak.md": "overwrite"},
                author=ethan.member,
                message="Try writing symlink",
            )
    finally:
        if link_path.is_symlink():
            link_path.unlink()

    assert brain.repo.read("../outside-secret.txt") is None
    with pytest.raises(GitError, match="Unsafe"):
        brain.repo.apply(
            {"../outside-secret.txt": "overwrite"},
            author=ethan.member,
            message="Try traversal write",
        )

    # 3. GitRepo deploy_key quotes SSH paths cleanly and registers cleanup.
    key_repo = GitRepo(str(origin), str(tmp_path / "key-clone"), deploy_key="dummy-key")
    try:
        ssh_cmd = key_repo._env()["GIT_SSH_COMMAND"]
        assert "StrictHostKeyChecking=yes" in ssh_cmd
        assert key_repo._key_file is not None
    finally:
        key_repo._cleanup_ssh()
        assert key_repo._key_file is None

    # 4. toggle_paper_star rejects non-main papers.
    with pytest.raises(RuleError, match="Only main papers can be starred"):
        brain.toggle_paper_star(ethan, "no-scores.md")
    with pytest.raises(RuleError, match="Only main papers can be starred"):
        brain.toggle_paper_star(ethan, "memory/decisions.md")
    # Main paper succeeds.
    assert brain.toggle_paper_star(ethan, "thesis.md")["starred"] is True

    # 5. parse_team rejects mentor + admin.
    with pytest.raises(ValueError, match="mentor cannot also be an admin"):
        parse_team(
            json.dumps(
                [
                    {
                        "name": "Bad Combo",
                        "email": "bad@example.com",
                        "slug": "bad",
                        "role": "mentor",
                        "admin": True,
                    }
                ]
            )
        )

    # 6. /page/{path} normalizes path BEFORE checking is_comments_file.
    web.get("/dev-login?as=ethan")
    brain.comments.comment(
        ethan, "thesis.md", "A test comment.", passage="best in the world"
    )
    normalized_redirect = web.get(
        "/page/./discussion/thesis.comments.json", follow_redirects=False
    )
    assert normalized_redirect.status_code == 303
    assert normalized_redirect.headers["location"] == "/comments?page=thesis.md"
    assert web.get("/page/.git/config").status_code == 404

    # 7. /portal/callback catches httpx.HTTPError (502) and invalid id_token ValueError (401) without 500.
    prod = replace(
        web.app.state.brain.settings,
        dev_mode=False,
        jwt_signing_key="j" * 40,
        storage_encryption_key="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    )
    # Build a minimal portal app for callback error-handling checks.
    from fastmcp import FastMCP
    from starlette.middleware import Middleware
    from starlette.middleware.sessions import SessionMiddleware
    from app.portal import register_portal

    mcp_cb = FastMCP("cb-test")
    register_portal(mcp_cb, brain, prod)
    cb_app = mcp_cb.http_app(
        middleware=[
            Middleware(SessionMiddleware, secret_key=prod.session_secret, https_only=False)
        ]
    )

    with TestClient(cb_app) as cb_client:
        login_res = cb_client.get("/login?next=/papers", follow_redirects=False)
        state = re.search(r"state=([^&]+)", login_res.headers["location"]).group(1)

        class FailingAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, *args, **kwargs):
                raise httpx.ConnectError("network down")

        monkeypatch.setattr("app.portal.httpx.AsyncClient", FailingAsyncClient)
        err_502 = cb_client.get(f"/portal/callback?code=abc&state={state}")
        assert err_502.status_code == 502

        # Now return 200 with invalid id_token -> verify_oauth2_token raises ValueError -> 401.
        login_res2 = cb_client.get("/login?next=/papers", follow_redirects=False)
        state2 = re.search(r"state=([^&]+)", login_res2.headers["location"]).group(1)

        class FakeOKClient(FailingAsyncClient):
            async def post(self, *args, **kwargs):
                return SimpleNamespace(status_code=200, json=lambda: {"id_token": "bad-jwt"})

        monkeypatch.setattr("app.portal.httpx.AsyncClient", FakeOKClient)
        monkeypatch.setattr(
            "app.portal.google_id_token.verify_oauth2_token",
            lambda *a, **kw: (_ for _ in ()).throw(ValueError("invalid token")),
        )
        err_401 = cb_client.get(f"/portal/callback?code=abc&state={state2}")
        assert err_401.status_code == 401
