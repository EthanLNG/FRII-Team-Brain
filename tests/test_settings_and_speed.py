import asyncio
import json
import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastmcp import Client
from key_value.aio.stores.memory import MemoryStore
from starlette.testclient import TestClient

from app.brain import Actor
from app.config import Settings, parse_team
from app.main import create_app
from app.mcp_server import build_mcp
from app.repo import GitRepo
from app.rules import SETTINGS_FILE, ConflictError, RuleError
from app.state import MENTORS_COLLECTION, MENTORS_KEY, build_mentor_store
from tests.conftest import git, origin_file, origin_log
from tests.test_brain import push_from_elsewhere


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html) or re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert match is not None
    return match.group(1)


@pytest.fixture
def web(settings, monkeypatch):
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    with TestClient(create_app(settings)) as client:
        yield client


# -- 1. Admin Settings & Meeting Summary Controls --------------------------------------------


def test_settings_access_control(web, settings):
    # Admin gets 200.
    web.get("/dev-login?as=ethan")
    res = web.get("/settings")
    assert res.status_code == 200 and "Admin settings" in res.text

    # Non-admin teammate gets 403 on GET and POST.
    web.get("/dev-login?as=dana")
    assert web.get("/settings").status_code == 403
    dana_csrf = csrf_of(web.get("/tasks").text)
    assert web.post("/settings/summary-mode", data={"csrf": dana_csrf, "mode": "dual"}).status_code == 403

    # Restricted mentor gets 403.
    web.get("/dev-login?as=ilan")
    assert web.get("/settings").status_code == 403

    # Full-access mentor ALSO gets 403.
    asyncio.run(web.app.state.mentors.set_full_access("ilan", True, base_team=settings.team))
    assert web.get("/settings").status_code == 403


async def test_summary_mode_persistence_rules_briefing_and_protection(web, brain, ethan, settings, origin):
    # Default mode is single.
    assert brain.get_settings()["meeting_summary_mode"] == "single"
    assert "current admin setting: single" in brain.rules_text()
    assert brain.briefing(ethan.member, None)["meeting_summary_mode"] == "single"

    # Toggle to dual via POST /settings/summary-mode.
    web.get("/dev-login?as=ethan")
    token = csrf_of(web.get("/settings").text)
    switched = web.post(
        "/settings/summary-mode",
        data={"csrf": token, "mode": "dual"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert switched.status_code == 200
    assert switched.json()["ok"] is True and switched.json()["mode"] == "dual"

    # Persisted in memory/brain-settings.json in git.
    persisted = json.loads(origin_file(origin, SETTINGS_FILE))
    assert persisted["meeting_summary_mode"] == "dual"
    assert isinstance(persisted["starred_papers"], list)

    # Dynamically updates brain.rules_text() and brief_me()["meeting_summary_mode"].
    live_brain = web.app.state.brain
    assert "current admin setting: dual" in live_brain.rules_text()
    assert "mentor_summary" in live_brain.rules_text()
    assert live_brain.briefing(ethan.member, None)["meeting_summary_mode"] == "dual"
    async with Client(build_mcp(settings, live_brain, store=None)) as client:
        brief = (await client.call_tool("brief_me", {})).data
        assert brief["meeting_summary_mode"] == "dual"

    # Protected from write_page and edit_page, even for admin.
    with pytest.raises(RuleError, match="Nobody can change"):
        live_brain.write(ethan, SETTINGS_FILE, '{"meeting_summary_mode": "single"}\n', "tamper")
    with pytest.raises(RuleError, match="Nobody can change"):
        live_brain.edit(ethan, SETTINGS_FILE, "dual", "single", "tamper")

    # Toggle back to single.
    back = web.post(
        "/settings/summary-mode",
        data={"csrf": token, "mode": "single"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert back.status_code == 200 and back.json()["mode"] == "single"
    assert json.loads(origin_file(origin, SETTINGS_FILE))["meeting_summary_mode"] == "single"
    assert "current admin setting: single" in live_brain.rules_text()
    assert live_brain.briefing(ethan.member, None)["meeting_summary_mode"] == "single"


async def test_mcp_add_meeting_notes_single_vs_dual_mode(brain, ethan, settings, origin):
    async with Client(build_mcp(settings, brain, store=None)) as client:
        # In single mode, summary alone succeeds.
        one = (
            await client.call_tool(
                "add_meeting_notes",
                {
                    "title": "Single Mode Sync",
                    "text": "Transcript line one.",
                    "summary": "Team summary for single mode.",
                    "date": "2026-11-20",
                },
            )
        ).data
        single_md = origin_file(origin, one["saved"])
        assert "## Summary\n\nTeam summary for single mode." in single_md
        assert "## Mentor summary" not in single_md
        assert "## Transcript\n\nTranscript line one." in single_md
        # New meetings default to team-only.
        assert not brain.is_meeting_visible_to_mentors(one["saved"])
        assert "- Mentors: visible" not in single_md

        # Switch to dual mode.
        brain.update_settings(ethan, meeting_summary_mode="dual")

        # In dual mode, omitting mentor_summary fails cleanly.
        missing = await client.call_tool(
            "add_meeting_notes",
            {
                "title": "Dual Missing Mentor",
                "text": "Transcript line two.",
                "summary": "Team summary only.",
                "date": "2026-11-21",
            },
            raise_on_error=False,
        )
        assert missing.is_error and "mentor_summary" in missing.content[0].text

        # Providing both summary and mentor_summary succeeds and writes both headings.
        dual = (
            await client.call_tool(
                "add_meeting_notes",
                {
                    "title": "Dual Mode Sync",
                    "text": "Transcript line three.",
                    "summary": "Detailed internal team summary.",
                    "mentor_summary": "Concise mentor-ready summary.",
                    "date": "2026-11-21",
                },
            )
        ).data
        dual_md = origin_file(origin, dual["saved"])
        assert "## Summary\n\nDetailed internal team summary." in dual_md
        assert "## Mentor summary\n\nConcise mentor-ready summary." in dual_md
        assert "## Transcript\n\nTranscript line three." in dual_md
        assert not brain.is_meeting_visible_to_mentors(dual["saved"])


def test_meeting_visibility_toggle_and_role_rendering(web, ethan):
    brain = web.app.state.brain
    meeting_path = brain.add_meeting(
        ethan,
        "Curriculum Planning",
        "RAW_TRANSCRIPT_PRIVATE_WORDS spoken in the room.",
        date="2026-11-22",
        summary="TEAM_INTERNAL_SUMMARY_DETAILS for staff.",
        mentor_summary="MENTOR_SHARED_SUMMARY_DETAILS for advisors.",
    )["saved"]
    assert brain.is_meeting_visible_to_mentors(meeting_path) is False

    # Restricted mentor cannot view it before sharing.
    web.get("/dev-login?as=ilan")
    assert web.get(f"/page/{meeting_path}").status_code == 403

    # Admin turns visibility ON via POST /settings/meeting-visibility with X-Frii-Fetch: 2.
    web.get("/dev-login?as=ethan")
    token = csrf_of(web.get("/settings").text)
    shown = web.post(
        "/settings/meeting-visibility",
        data={"csrf": token, "path": meeting_path, "visible": "1", "back": "/settings"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert shown.status_code == 200
    assert shown.json() == {"location": "/settings", "ok": True, "mentor_visible": True}
    assert brain.is_meeting_visible_to_mentors(meeting_path) is True

    # Restricted mentor sees ONLY Mentor summary (no team summary, no transcript or fold).
    web.get("/dev-login?as=ilan")
    mentor_view = web.get(f"/page/{meeting_path}")
    assert mentor_view.status_code == 200
    assert "MENTOR_SHARED_SUMMARY_DETAILS" in mentor_view.text
    assert "TEAM_INTERNAL_SUMMARY_DETAILS" not in mentor_view.text
    assert "RAW_TRANSCRIPT_PRIVATE_WORDS" not in mentor_view.text
    assert "transcript-fold" not in mentor_view.text

    # Teammate and admin see BOTH summaries plus the folded transcript.
    for slug in ("dana", "ethan"):
        web.get(f"/dev-login?as={slug}")
        team_view = web.get(f"/page/{meeting_path}")
        assert team_view.status_code == 200
        assert "TEAM_INTERNAL_SUMMARY_DETAILS" in team_view.text
        assert "MENTOR_SHARED_SUMMARY_DETAILS" in team_view.text
        assert "transcript-fold" in team_view.text
        assert "RAW_TRANSCRIPT_PRIVATE_WORDS" in team_view.text

    # Admin turns visibility OFF again.
    web.get("/dev-login?as=ethan")
    token = csrf_of(web.get("/settings").text)
    hidden = web.post(
        "/settings/meeting-visibility",
        data={"csrf": token, "path": meeting_path, "visible": "0", "back": "/settings"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert hidden.status_code == 200
    assert hidden.json() == {"location": "/settings", "ok": True, "mentor_visible": False}
    assert brain.is_meeting_visible_to_mentors(meeting_path) is False

    web.get("/dev-login?as=ilan")
    assert web.get(f"/page/{meeting_path}").status_code == 403


def test_mentor_search_never_leaks_transcript_or_team_summary(brain, ethan, ilan):
    shared_path = brain.add_meeting(
        ethan,
        "Research Debrief",
        "Unedited transcript mentioning transcriptsecretgamma and nothing else.",
        date="2026-11-23",
        summary="Internal team summary mentioning teamonlyalpha.",
        mentor_summary="Mentor-facing summary mentioning mentorvisiblebeta.",
        mentor_visible=True,
    )["saved"]
    brain.add_meeting(
        ethan,
        "Unshared Meeting",
        "Private transcript with hiddenmeetingdelta.",
        date="2026-11-24",
        summary="Private summary with hiddenmeetingdelta.",
        mentor_visible=False,
    )

    # Mentor CAN find words from the mentor summary of a shared meeting.
    hits = brain.search("mentorvisiblebeta", member=ilan.member)
    assert [h["id"] for h in hits] == [shared_path]

    # Mentor NEVER finds words that only appear in the raw transcript, team summary, or hidden meeting.
    assert brain.search("transcriptsecretgamma", member=ilan.member) == []
    assert brain.search("teamonlyalpha", member=ilan.member) == []
    assert brain.search("hiddenmeetingdelta", member=ilan.member) == []

    # Multi-word queries combining "transcript" with a transcript-only or team-only word must NOT leak!
    assert brain.search("transcript transcriptsecretgamma", member=ilan.member) == []
    assert brain.search("transcript teamonlyalpha", member=ilan.member) == []

    # Teammate search still finds all of them.
    assert any(h["id"] == shared_path for h in brain.search("transcriptsecretgamma", member=ethan.member))
    assert any(h["id"] == shared_path for h in brain.search("teamonlyalpha", member=ethan.member))


def test_dynamic_mentor_crud_in_admin_settings(web, settings):
    web.get("/dev-login?as=ethan")
    token = csrf_of(web.get("/settings").text)

    # Add a dynamic mentor.
    added = web.post(
        "/settings/mentors/add",
        data={"csrf": token, "name": "Shira Advisor", "note": "Pedagogy advisor"},
        follow_redirects=False,
    )
    assert added.status_code == 303 and added.headers["location"].endswith("#mentor-shira-advisor")
    rec1 = asyncio.run(web.app.state.mentors.record_for("shira-advisor", base_team=settings.team, force=True))
    assert rec1 is not None and rec1["code"].startswith("MNT-")
    assert rec1["access_version"] == 1 and rec1["code_version"] == 1 and rec1["status"] == "unused"
    assert rec1["full_access"] is False and rec1["source"] == "settings"
    assert "Shira Advisor" in web.get("/settings").text

    # Default regenerate_code generates a new one-time code while preserving access_version (revoke_existing=False).
    regen = web.post(
        "/settings/mentors/regenerate",
        data={"csrf": token, "slug": "shira-advisor"},
        follow_redirects=False,
    )
    assert regen.status_code == 303
    rec2 = asyncio.run(web.app.state.mentors.record_for("shira-advisor", base_team=settings.team, force=True))
    assert rec2["code"] != rec1["code"]
    assert rec2["access_version"] == 1 and rec2["code_version"] == 1 and rec2["status"] == "unused"

    # Toggle full access via X-Frii-Fetch: 2.
    toggled = web.post(
        "/settings/mentors/access",
        data={"csrf": token, "slug": "shira-advisor", "full_access": "1"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert toggled.status_code == 200 and toggled.json()["ok"] is True and toggled.json()["full_access"] is True

    # Revoke wipes the code, marks status revoked, and increments access_version (code_version).
    revoked = web.post(
        "/settings/mentors/revoke",
        data={"csrf": token, "slug": "shira-advisor"},
        follow_redirects=False,
    )
    assert revoked.status_code == 303
    rec3 = asyncio.run(web.app.state.mentors.record_for("shira-advisor", base_team=settings.team, force=True))
    assert rec3["code"] == "" and rec3["status"] == "revoked"
    assert rec3["access_version"] == 2 and rec3["code_version"] == 2

    # Remove dynamic mentor cleanly.
    removed = web.post(
        "/settings/mentors/remove",
        data={"csrf": token, "slug": "shira-advisor"},
        follow_redirects=False,
    )
    assert removed.status_code == 303
    assert asyncio.run(web.app.state.mentors.record_for("shira-advisor", base_team=settings.team, force=True)) is None

    # Removing an env mentor from TEAM_JSON is rejected cleanly.
    refused = web.post(
        "/settings/mentors/remove",
        data={"csrf": token, "slug": "ilan"},
        headers={"X-Frii-Fetch": "1"},
    )
    assert refused.status_code == 400 and "TEAM_JSON" in refused.json()["error"]
    assert web.app.state.brain.team.by_slug("ilan") is not None


async def test_mentor_store_encrypted_round_trip(settings):
    raw_store = MemoryStore()
    key = Fernet.generate_key().decode()
    store1 = build_mentor_store(raw_store, key)
    rec = await store1.add_mentor("Rachel Advisor", "Education policy", base_team=settings.team)
    code = rec["code"]
    assert code.startswith("MNT-")

    # Raw underlying MemoryStore does NOT contain the plaintext code or name.
    raw_stored = await raw_store.get(MENTORS_KEY, collection=MENTORS_COLLECTION)
    assert isinstance(raw_stored, dict) and "__encrypted_data__" in raw_stored
    serialized = json.dumps(raw_stored)
    assert code not in serialized
    assert "Rachel Advisor" not in serialized

    # Reloading through a fresh MentorStore decrypts cleanly and authenticates the code.
    store2 = build_mentor_store(raw_store, key)
    hit = await store2.authenticate_code(code, base_team=settings.team)
    assert hit is not None
    member, loaded = hit
    assert member.name == "Rachel Advisor" and member.slug == rec["slug"] and member.mentor is True
    assert loaded["code"] == code


def test_mentor_materials_flow_for_team_and_mentors(web, brain, origin):
    # Brain rules document mentor-materials/ for AI agents.
    assert "mentor-materials/" in brain.rules_text()

    # Teammate creates an inline mentor material via POST /mentor-materials/new.
    web.get("/dev-login?as=dana")
    dana_list = web.get("/mentor-materials")
    assert dana_list.status_code == 200 and "Add material" in dana_list.text
    dana_csrf = csrf_of(dana_list.text)

    inline_res = web.post(
        "/mentor-materials/new",
        data={
            "csrf": dana_csrf,
            "title": "Q1 Pilot Brief",
            "content": "Mentorbriefalpha: three schools joined the inquiry pilot this spring.",
            "note": "Initial brief for mentors",
        },
        follow_redirects=False,
    )
    assert inline_res.status_code == 303
    assert inline_res.headers["location"] == "/page/mentor-materials/q1-pilot-brief.md"
    assert "Mentorbriefalpha" in origin_file(origin, "mentor-materials/q1-pilot-brief.md")

    # Admin uploads a .md file via POST /mentor-materials/new.
    web.get("/dev-login?as=ethan")
    ethan_csrf = csrf_of(web.get("/mentor-materials").text)
    upload_res = web.post(
        "/mentor-materials/new",
        data={
            "csrf": ethan_csrf,
            "title": "Board Deck Notes",
            "content": "",
            "note": "Uploaded markdown brief",
        },
        files={
            "file": (
                "board-notes.md",
                b"# Board Deck Notes\n\nMentoruploadbeta: key milestones for the advisory board.\n",
                "text/markdown",
            )
        },
        follow_redirects=False,
    )
    assert upload_res.status_code == 303
    assert upload_res.headers["location"] == "/page/mentor-materials/board-deck-notes.md"
    assert "Mentoruploadbeta" in origin_file(origin, "mentor-materials/board-deck-notes.md")

    # Both materials appear on /mentor-materials and link to /page/mentor-materials/... with breadcrumb.
    team_listing = web.get("/mentor-materials")
    assert team_listing.status_code == 200
    assert 'href="/page/mentor-materials/q1-pilot-brief.md"' in team_listing.text
    assert 'href="/page/mentor-materials/board-deck-notes.md"' in team_listing.text
    assert "Q1 Pilot Brief" in team_listing.text and "Board Deck Notes" in team_listing.text

    team_doc = web.get("/page/mentor-materials/q1-pilot-brief.md")
    assert team_doc.status_code == 200
    assert '<a href="/mentor-materials">Mentor materials</a>' in team_doc.text

    # Restricted mentor can read, search, and comment on mentor materials, but cannot create them (403).
    web.get("/dev-login?as=ilan")
    mentor_list = web.get("/mentor-materials")
    assert mentor_list.status_code == 200
    assert "Q1 Pilot Brief" in mentor_list.text and "Board Deck Notes" in mentor_list.text
    assert 'action="/mentor-materials/new"' not in mentor_list.text
    mentor_csrf = csrf_of(mentor_list.text)

    mentor_doc = web.get("/page/mentor-materials/q1-pilot-brief.md")
    assert mentor_doc.status_code == 200
    assert "Mentorbriefalpha" in mentor_doc.text
    assert '<a href="/mentor-materials">Mentor materials</a>' in mentor_doc.text
    assert "Suggest a change" not in mentor_doc.text

    uploaded_doc = web.get("/page/mentor-materials/board-deck-notes.md")
    assert uploaded_doc.status_code == 200 and "Mentoruploadbeta" in uploaded_doc.text

    # Restricted mentor finds mentor materials via web search and brain.search().
    search_page = web.get("/search", params={"q": "Mentorbriefalpha"})
    assert search_page.status_code == 200 and "Q1 Pilot Brief" in search_page.text
    ilan_member = web.app.state.brain.team.by_slug("ilan")
    hits = web.app.state.brain.search("Mentoruploadbeta", member=ilan_member)
    assert [h["id"] for h in hits] == ["mentor-materials/board-deck-notes.md"]

    # Restricted mentor can leave a passage comment and a reply on a mentor material.
    sources_match = re.search(r'<script type="application/json" id="block-sources">([^<]+)</script>', mentor_doc.text)
    assert sources_match is not None
    block_sources = json.loads(sources_match.group(1))
    first_block = next(iter(block_sources.keys()))
    commented = web.post(
        "/comments/new",
        data={
            "csrf": mentor_csrf,
            "path": "mentor-materials/q1-pilot-brief.md",
            "block": first_block,
            "kind": "comment",
            "text": "Exciting progress across the three pilot schools.",
        },
        follow_redirects=False,
    )
    assert commented.status_code == 303
    replied = web.post(
        "/reply",
        data={
            "csrf": mentor_csrf,
            "path": "mentor-materials/q1-pilot-brief.md",
            "text": "Happy to review the teacher feedback next week.",
        },
        follow_redirects=False,
    )
    assert replied.status_code == 303
    after_comment = web.get("/page/mentor-materials/q1-pilot-brief.md")
    assert "Exciting progress across the three pilot schools." in after_comment.text
    assert "Happy to review the teacher feedback next week." in after_comment.text

    # Restricted mentor gets 403 on POST /mentor-materials/new.
    blocked_create = web.post(
        "/mentor-materials/new",
        data={"csrf": mentor_csrf, "title": "Not allowed", "content": "Should fail."},
        follow_redirects=False,
    )
    assert blocked_create.status_code == 403


# -- 2. Latency, Atomicity & Optimistic UI Backend Contracts ---------------------------------


def test_git_repo_fast_path_skips_pre_commit_fetch_and_detects_conflicts(settings, ethan, origin, tmp_path, monkeypatch):
    repo = GitRepo(settings.repo_url, str(tmp_path / "fast"), fetch_interval=3600, wait_for_github=False)
    assert repo.read("thesis.md") is not None  # clone once

    sync_calls = []
    real_sync = repo._sync
    monkeypatch.setattr(repo, "_sync", lambda: (sync_calls.append(1), real_sync())[1])

    # Happy path with wait_for_github=False skips pre-commit _sync().
    repo.apply(
        {"people/ethan/fast.md": "# Fast\n"},
        author=ethan.member,
        message="Fast write",
        expected={"people/ethan/fast.md": "new"},
    )
    assert sync_calls == []
    assert origin_file(origin, "people/ethan/fast.md") == "# Fast\n"

    # When origin moves on a watched expected path, push fails, fetches, and raises ConflictError.
    stale_rev = repo.revision("paradigm.md")
    push_from_elsewhere(origin, tmp_path, "paradigm.md", "# Paradigm\n\nUpdated on origin.\n")
    with pytest.raises(ConflictError, match="changed since you read it"):
        repo.apply(
            {"paradigm.md": "# Paradigm\n\nStale local edit.\n"},
            author=ethan.member,
            message="Stale edit",
            expected={"paradigm.md": stale_rev},
        )
    # Working copy was reset cleanly to origin's latest version.
    assert "Updated on origin." in repo.read("paradigm.md")


def test_selective_memo_invalidation_preserves_untouched_entries(settings, ethan, tmp_path):
    repo = GitRepo(settings.repo_url, str(tmp_path / "memo"), fetch_interval=3600, wait_for_github=False)
    assert repo.read("thesis.md") is not None
    assert repo.creator("thesis.md") is not None
    assert repo.read("paradigm.md") is not None
    assert repo.creator("paradigm.md") is not None
    assert repo.log(path="thesis.md", limit=10)

    assert ("read", "thesis.md") in repo._memo
    assert ("creator", "thesis.md") in repo._memo
    assert ("read", "paradigm.md") in repo._memo
    assert ("creator", "paradigm.md") in repo._memo

    rev = repo.revision("paradigm.md")
    repo.apply(
        {"paradigm.md": "# Paradigm\n\nEdited without rebase.\n"},
        author=ethan.member,
        message="Edit paradigm",
        expected={"paradigm.md": rev},
    )

    # Untouched page caches survive intact; touched page read/revision are invalidated while existing creator stays.
    assert ("read", "thesis.md") in repo._memo
    assert ("creator", "thesis.md") in repo._memo
    assert ("log", None, "thesis.md", 10) in repo._memo
    assert ("creator", "paradigm.md") in repo._memo
    assert ("read", "paradigm.md") not in repo._memo
    assert ("revision", "paradigm.md") not in repo._memo
    assert "Edited without rebase." in repo.read("paradigm.md")


def test_single_atomic_commit_for_connections_with_about_and_interviews_with_transcript(web, origin):
    web.get("/dev-login?as=dana")
    conn_csrf = csrf_of(web.get("/connections").text)

    before_conn = len(origin_log(origin))
    created_conn = web.post(
        "/connections/new",
        data={
            "csrf": conn_csrf,
            "name": "Daniela Shapira",
            "role": "School network director",
            "heat": "onfire",
            "contacted-set": "1",
            "contacted": "1",
            "known-set": "1",
            "known_by": "dana",
            "about": "Leads 14 experimental schools across the center.",
        },
        follow_redirects=False,
    )
    assert created_conn.status_code == 303
    assert len(origin_log(origin)) - before_conn == 1
    conn_data = json.loads(origin_file(origin, "memory/connections.json"))
    assert any(c["name"] == "Daniela Shapira" for c in conn_data["connections"])
    assert any(
        p["name"] == "Daniela Shapira" and "14 experimental schools" in p["text"]
        for p in conn_data.get("people", [])
    )

    iv_csrf = csrf_of(web.get("/interviews").text)
    before_iv = len(origin_log(origin))
    created_iv = web.post(
        "/interviews/new",
        data={
            "csrf": iv_csrf,
            "date": "2026-11-25",
            "person_name": "Erez Mizrahi",
            "person_role": "Physics teacher",
            "team-set": "1",
            "team": "dana",
            "group": "Users",
            "summary": "Erez described exam pressure in 11th grade.",
            "insights": "Exams crowd out lab inquiry.",
            "transcript": "Speaker A: We barely have time for labs before bagrut.",
        },
        follow_redirects=False,
    )
    assert created_iv.status_code == 303
    assert len(origin_log(origin)) - before_iv == 1
    iv_data = json.loads(origin_file(origin, "memory/interviews.json"))
    iv_item = iv_data["interviews"][-1]
    assert iv_item["link"].startswith("interviews/")
    assert "barely have time for labs" in origin_file(origin, iv_item["link"])


def test_frii_fetch_v1_and_v2_contracts(web):
    web.get("/dev-login?as=dana")

    # /reply: v1 returns exact {"location": ...}, v2 returns ok + location + fragments.
    page_csrf = csrf_of(web.get("/page/thesis.md").text)
    r1 = web.post(
        "/reply",
        data={"csrf": page_csrf, "path": "thesis.md", "text": "Reply v1"},
        headers={"X-Frii-Fetch": "1"},
    )
    assert r1.status_code == 200 and r1.json() == {"location": "/page/thesis.md#replies"}

    r2 = web.post(
        "/reply",
        data={"csrf": page_csrf, "path": "thesis.md", "text": "Reply v2"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert r2.status_code == 200
    body_r2 = r2.json()
    assert body_r2["ok"] is True and body_r2["location"] == "/page/thesis.md#replies"
    assert "replies" in body_r2["fragments"] and "Reply v2" in body_r2["fragments"]["replies"]

    # /tasks/new: v1 vs v2 (includes fragments.task_board and nav).
    task_csrf = csrf_of(web.get("/tasks").text)
    t1 = web.post(
        "/tasks/new",
        data={"csrf": task_csrf, "title": "Task v1", "for-set": "1", "for": "dana"},
        headers={"X-Frii-Fetch": "1"},
    )
    assert t1.status_code == 200 and set(t1.json()) == {"location"}
    tid1 = t1.json()["location"].split("#k-")[1]

    t2 = web.post(
        "/tasks/new",
        data={"csrf": task_csrf, "title": "Task v2", "for-set": "1", "for": "dana"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert t2.status_code == 200
    body_t2 = t2.json()
    assert body_t2["ok"] is True and body_t2["location"].startswith("/tasks#k-")
    assert "task_board" in body_t2["fragments"]
    assert "Task v2" in body_t2["fragments"]["task_board"]["board"]
    assert "nav" in body_t2 and body_t2["nav"]["my_tasks"] >= 2
    tid2 = body_t2["location"].split("#k-")[1]

    # /tasks/act: v1 vs v2 (board + task sheet).
    a1 = web.post(
        "/tasks/act",
        data={"csrf": task_csrf, "id": tid1, "action": "move", "status": "doing", "back": "board"},
        headers={"X-Frii-Fetch": "1"},
    )
    assert a1.status_code == 200 and a1.json() == {"location": f"/tasks#k-{tid1}"}

    a2 = web.post(
        "/tasks/act",
        data={"csrf": task_csrf, "id": tid2, "action": "move", "status": "done", "back": "task"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert a2.status_code == 200
    body_a2 = a2.json()
    assert body_a2["ok"] is True and body_a2["location"] == f"/tasks/{tid2}"
    assert "task_board" in body_a2["fragments"] and "task_sheet" in body_a2["fragments"]
    assert "nav" in body_a2

    # /notifications/seen: v1 vs v2.
    n_csrf = csrf_of(web.get("/notifications").text)
    s1 = web.post("/notifications/seen", data={"csrf": n_csrf}, headers={"X-Frii-Fetch": "1"})
    assert s1.status_code == 200 and s1.json() == {"location": "/notifications"}

    s2 = web.post("/notifications/seen", data={"csrf": n_csrf}, headers={"X-Frii-Fetch": "2"})
    assert s2.status_code == 200
    assert s2.json() == {
        "location": "/notifications",
        "ok": True,
        "fragments": {"bell_unread": 0},
    }


def test_connections_act_preserves_query_string(web):
    web.get("/dev-login?as=dana")
    token = csrf_of(web.get("/connections").text)
    created = web.post(
        "/connections/new",
        data={
            "csrf": token,
            "name": "Lior Bar",
            "role": "Civic leader",
            "heat": "hot",
            "contacted-set": "1",
            "known-set": "1",
            "known_by": "dana",
        },
        headers={"X-Frii-Fetch": "1"},
    )
    assert created.status_code == 200
    cid = created.json()["location"].split("#c-")[1]

    toggled = web.post(
        "/connections/act",
        data={
            "csrf": token,
            "id": cid,
            "action": "contacted",
            "back": "list",
            "query": "show=waiting&sort=name",
        },
        headers={"X-Frii-Fetch": "1"},
    )
    assert toggled.status_code == 200
    assert toggled.json()["location"] == f"/connections?show=waiting&sort=name#c-{cid}"

    toggled_again = web.post(
        "/connections/act",
        data={
            "csrf": token,
            "id": cid,
            "action": "contacted",
            "back": f"/connections#c-{cid}",
            "query": "show=waiting&sort=name",
        },
        follow_redirects=False,
    )
    assert toggled_again.status_code == 303
    assert toggled_again.headers["location"] == f"/connections?show=waiting&sort=name#c-{cid}"


def test_no_leftover_coordinator_references_in_app():
    app_root = Path(__file__).resolve().parent.parent / "app"
    hits = []
    for path in sorted(app_root.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.suffix not in {".py", ".html", ".js", ".css"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "coordinator" in text.lower():
            hits.append(str(path.relative_to(app_root.parent)))
    assert hits == [], f"Leftover coordinator references found in: {hits}"


# -- 3. Generalized Team Brain Config, Cleanliness & Starter Brain Boot ----------------------


def test_custom_brain_config_json_drives_workspace_and_permissions(web, ethan):
    brain = web.app.state.brain
    custom_config = {
        "name": "Acme Lab Brain",
        "tagline": "Applied Robotics Research",
        "mission": "Shared memory for building reliable field robots.",
        "approvals_needed": 2,
        "papers": [
            {
                "path": "handbook.md",
                "nav": "Handbook",
                "icon": "book",
                "kicker": "Start here",
                "about": "How the lab operates day to day.",
                "colour": "blue",
                "art": "summit",
            },
            {
                "path": "roadmap.md",
                "nav": "Roadmap",
                "icon": "compass",
                "kicker": "Next 12 months",
                "about": "Hardware and software milestones.",
                "colour": "cyan",
                "art": "kite",
                "draft": True,
            },
        ],
        "interview_groups": ["Operators", "Safety Officers", "Other"],
        "interview_purpose": "Validate field reliability before shipping hardware.",
        "interview_guides": [
            {
                "path": "roadmap.md",
                "kicker": "Field roadmap",
                "about": "Milestones we validate with operators.",
                "colour": "cyan",
                "art": "kite",
            }
        ],
    }
    brain.repo.apply(
        {
            "brain.config.json": json.dumps(custom_config, indent=2) + "\n",
            "handbook.md": "# Lab Handbook\n\nReliability comes before speed in every deployment.\n",
            "roadmap.md": "# Field Roadmap\n\nShip outdoor navigation milestones with zero regressions.\n",
        },
        author=ethan.member,
        message="Configure custom workspace",
        expected=None,
    )

    cfg = brain.workspace_config()
    assert cfg["name"] == "Acme Lab Brain"
    assert cfg["tagline"] == "Applied Robotics Research"
    assert cfg["mission"] == "Shared memory for building reliable field robots."
    assert cfg["approvals_needed"] == 2
    assert [p["path"] for p in cfg["papers"]] == ["handbook.md", "roadmap.md"]
    assert cfg["interview_groups"] == ("Operators", "Safety Officers", "Other")
    assert cfg["interview_purpose"] == "Validate field reliability before shipping hardware."

    # Public landing page reflects custom brand_name, brand_tagline, and brand_mission.
    web.cookies.clear()
    landing = web.get("/")
    assert landing.status_code == 200
    assert "Acme Lab Brain" in landing.text
    assert "Applied Robotics Research" in landing.text
    assert "Shared memory for building reliable field robots." in landing.text

    # Teammate sees custom papers, interview groups, and interview purpose.
    web.get("/dev-login?as=dana")
    papers_page = web.get("/papers")
    assert papers_page.status_code == 200
    blocks = re.findall(r'class="paper-block[^"]*" data-paper-path="([^"]+)"', papers_page.text)
    assert set(blocks) == {"handbook.md", "roadmap.md"}
    assert len(blocks) == 2
    assert "Lab Handbook" in papers_page.text and "Field Roadmap" in papers_page.text

    interviews_page = web.get("/interviews")
    assert interviews_page.status_code == 200
    assert "Validate field reliability before shipping hardware." in interviews_page.text
    assert "Operators" in interviews_page.text and "Safety Officers" in interviews_page.text
    assert 'href="/page/roadmap.md"' in interviews_page.text

    dana_actor = Actor(brain.team.by_slug("dana"), "the website")
    noa_actor = Actor(brain.team.by_slug("noa"), "the website")
    added_iv = brain.interviews.add(
        dana_actor,
        {
            "date": "2026-12-03",
            "team": ["dana"],
            "interviewees": [{"name": "Sam Operator", "role": "Field Lead"}],
            "group": "operators",
            "insights": ["Battery swaps must take under two minutes."],
        },
    )
    assert brain.interviews.get(added_iv["id"])["group"] == "Operators"

    # mentor_can_read dynamically follows brain.config.json papers (including blocking thesis.md when unlisted).
    assert brain.mentor_can_read("handbook.md") is True
    assert brain.mentor_can_read("roadmap.md") is True
    assert brain.mentor_can_read("thesis.md") is False

    web.get("/dev-login?as=ilan")
    mentor_home = web.get("/")
    assert mentor_home.status_code == 200 and "Welcome to Acme Lab Brain" in mentor_home.text
    assert web.get("/page/handbook.md").status_code == 200
    assert web.get("/page/roadmap.md").status_code == 200
    assert web.get("/page/thesis.md").status_code == 403

    # approvals_needed dynamically lowers the non-admin acceptance threshold to 2.
    assert brain.comments.approvals_needed() == 2
    suggestion = brain.comments.suggest(
        dana_actor,
        "handbook.md",
        "Reliability comes before speed in every deployment.",
        "Reliability comes before speed in every field deployment.",
        "Clarify scope.",
    )
    with pytest.raises(RuleError, match="2 approvals"):
        brain.comments.act(noa_actor, "handbook.md", suggestion["id"], "accept")
    brain.comments.act(noa_actor, "handbook.md", suggestion["id"], "agree")
    accepted = brain.comments.act(noa_actor, "handbook.md", suggestion["id"], "accept")
    assert accepted["status"] == "accepted"
    assert "every field deployment" in brain.repo.read("handbook.md")


def test_no_leftover_project_specific_strings_in_app():
    repo_root = Path(__file__).resolve().parent.parent
    app_root = repo_root / "app"
    targets = (
        sorted(app_root.glob("*.py"))
        + sorted((app_root / "templates").glob("*.html"))
        + [app_root / "static" / "brain.css", app_root / "static" / "favicon.svg"]
    )
    forbidden = ("FRII", "Education Revolution", "Israel", "Ethan", "PISA")
    hits: list[str] = []
    for path in targets:
        text = path.read_text(encoding="utf-8")
        for term in forbidden:
            if term in text:
                hits.append(f"{path.relative_to(repo_root)}: {term}")
    assert hits == [], f"Leftover project-specific strings found: {hits}"


def test_starter_brain_boots_and_renders_all_main_routes(tmp_path, monkeypatch):
    starter_src = Path(__file__).resolve().parent.parent / "starter-brain"
    work = tmp_path / "starter-work"
    shutil.copytree(starter_src, work)
    git("init", "-q", "-b", "main", cwd=work)
    git("add", "-A", cwd=work)
    git(
        "-c",
        "user.name=Alex Chen",
        "-c",
        "user.email=alex@example.com",
        "commit",
        "-q",
        "-m",
        "Seed from starter-brain",
        cwd=work,
    )
    bare = tmp_path / "starter-origin.git"
    git("clone", "-q", "--bare", str(work), str(bare), cwd=tmp_path)

    starter_team = parse_team(
        json.dumps(
            [
                {"name": "Alex Chen", "email": "alex@example.com", "slug": "alex", "admin": True},
                {"name": "Sam Lee", "email": "sam@example.com", "slug": "sam"},
                {"name": "Maya Advisor", "email": "maya@example.com", "slug": "maya", "role": "mentor"},
            ]
        )
    )
    starter_settings = Settings(
        base_url="http://testserver",
        repo_url=str(bare),
        repo_dir=str(tmp_path / "starter-clone"),
        branch="main",
        team=starter_team,
        google_client_id="id",
        google_client_secret="secret",
        jwt_signing_key="jwt",
        storage_encryption_key="key",
        session_secret="session",
        deploy_key="",
        firestore_database="(default)",
        gcp_project="",
        dev_mode=True,
        dev_user="alex",
    )
    monkeypatch.setattr("app.main.load_settings", lambda: starter_settings)

    main_routes = (
        "/",
        "/papers",
        "/mentor-materials",
        "/meetings",
        "/interviews",
        "/connections",
        "/tasks",
        "/settings",
        "/connect",
    )
    with TestClient(create_app(starter_settings)) as client:
        client.get("/dev-login?as=alex")
        for route in main_routes:
            res = client.get(route)
            assert res.status_code == 200, f"{route} returned {res.status_code}"

        papers = client.get("/papers").text
        blocks = re.findall(r'class="paper-block[^"]*" data-paper-path="([^"]+)"', papers)
        assert set(blocks) == {"thesis.md", "strategy.md", "hypotheses.md", "evidence-log.md"}
        assert len(blocks) == 4
        assert 'href="/page/evidence-log.md"' in papers
        assert client.get("/page/thesis.md").status_code == 200

        client.get("/dev-login?as=maya")
        for route in ("/", "/papers", "/mentor-materials", "/meetings", "/interviews", "/connections", "/connect"):
            res = client.get(route)
            assert res.status_code == 200, f"mentor {route} returned {res.status_code}"


# -- 4. Shared Main Papers, Star Pinning, Gemini Connect & Theme Toggle ----------------------


async def test_main_papers_shared_upload_and_star_pinning(web, settings, ethan, origin):
    live_brain = web.app.state.brain

    # Non-admin teammate uploads two new papers via POST /papers/new: inline text and .md file upload.
    web.get("/dev-login?as=dana")
    papers_page = web.get("/papers")
    assert papers_page.status_code == 200 and 'id="new-paper"' in papers_page.text
    dana_csrf = csrf_of(papers_page.text)

    inline_res = web.post(
        "/papers/new",
        data={
            "csrf": dana_csrf,
            "title": "Pilot Learning Plan",
            "content": "Sharedpaperalpha: practical lessons from our first school cohort.",
            "note": "Initial pilot plan",
        },
        follow_redirects=False,
    )
    assert inline_res.status_code == 303
    assert inline_res.headers["location"] == "/page/papers/pilot-learning-plan.md"
    assert "Sharedpaperalpha" in origin_file(origin, "papers/pilot-learning-plan.md")

    upload_res = web.post(
        "/papers/new",
        data={
            "csrf": dana_csrf,
            "title": "Field Study Notes",
            "content": "",
            "note": "Uploaded markdown paper",
        },
        files={
            "file": (
                "field-study.md",
                b"# Field Study Notes\n\nSharedpaperbeta: observations from classroom visits.\n",
                "text/markdown",
            )
        },
        follow_redirects=False,
    )
    assert upload_res.status_code == 303
    assert upload_res.headers["location"] == "/page/papers/field-study-notes.md"
    assert "Sharedpaperbeta" in origin_file(origin, "papers/field-study-notes.md")

    # Both uploaded papers appear on /papers as independent .paper-block cards.
    after_add = web.get("/papers")
    assert after_add.status_code == 200
    blocks_after_add = re.findall(r'class="paper-block[^"]*" data-paper-path="([^"]+)"', after_add.text)
    assert "papers/pilot-learning-plan.md" in blocks_after_add
    assert "papers/field-study-notes.md" in blocks_after_add
    assert "Pilot Learning Plan" in after_add.text and "Field Study Notes" in after_add.text

    # Non-admin teammate can directly edit a shared paper in papers/ via MCP edit_page.
    dana_settings = replace(settings, dev_user="dana")
    async with Client(build_mcp(dana_settings, live_brain, store=None)) as client:
        fetched = (await client.call_tool("fetch", {"id": "papers/pilot-learning-plan.md"})).data
        edited = (
            await client.call_tool(
                "edit_page",
                {
                    "path": "papers/pilot-learning-plan.md",
                    "old_text": "first school cohort.",
                    "new_text": "first two school cohorts.",
                    "note": "Include second cohort",
                    "base_revision": fetched["metadata"]["revision"],
                },
            )
        ).data
        assert edited["saved"] == "papers/pilot-learning-plan.md"
    assert "first two school cohorts." in origin_file(origin, "papers/pilot-learning-plan.md")

    # Restricted mentor can read and comment on uploaded papers, but gets 403 on /papers/new and /papers/star.
    web.get("/dev-login?as=ilan")
    mentor_list = web.get("/papers")
    assert mentor_list.status_code == 200
    assert "papers/pilot-learning-plan.md" in mentor_list.text
    assert "papers/field-study-notes.md" in mentor_list.text
    assert 'action="/papers/new"' not in mentor_list.text
    assert 'action="/papers/star"' not in mentor_list.text
    mentor_csrf = csrf_of(mentor_list.text)

    mentor_doc = web.get("/page/papers/pilot-learning-plan.md")
    assert mentor_doc.status_code == 200
    assert "Sharedpaperalpha" in mentor_doc.text and "first two school cohorts." in mentor_doc.text
    assert '<a href="/papers">Main papers</a>' in mentor_doc.text
    assert 'action="/papers/star"' not in mentor_doc.text
    assert "Suggest a change" not in mentor_doc.text

    sources_match = re.search(r'<script type="application/json" id="block-sources">([^<]+)</script>', mentor_doc.text)
    assert sources_match is not None
    first_block = next(iter(json.loads(sources_match.group(1)).keys()))
    commented = web.post(
        "/comments/new",
        data={
            "csrf": mentor_csrf,
            "path": "papers/pilot-learning-plan.md",
            "block": first_block,
            "kind": "comment",
            "text": "Helpful findings from both cohorts.",
        },
        follow_redirects=False,
    )
    assert commented.status_code == 303
    replied = web.post(
        "/reply",
        data={
            "csrf": mentor_csrf,
            "path": "papers/pilot-learning-plan.md",
            "text": "Happy to discuss cohort two next week.",
        },
        follow_redirects=False,
    )
    assert replied.status_code == 303
    after_mentor_feedback = web.get("/page/papers/pilot-learning-plan.md")
    assert "Helpful findings from both cohorts." in after_mentor_feedback.text
    assert "Happy to discuss cohort two next week." in after_mentor_feedback.text

    assert (
        web.post(
            "/papers/new",
            data={"csrf": mentor_csrf, "title": "Not allowed", "content": "Mentor upload should fail."},
            follow_redirects=False,
        ).status_code
        == 403
    )
    assert (
        web.post(
            "/papers/star",
            data={"csrf": mentor_csrf, "path": "papers/pilot-learning-plan.md", "back": "/papers"},
            headers={"X-Frii-Fetch": "2"},
        ).status_code
        == 403
    )

    # Starring a paper pins it FIRST on /papers for both teammates and mentors, persists across update_settings,
    # and unstarring moves it back cleanly.
    web.get("/dev-login?as=dana")
    before_star_page = web.get("/papers")
    dana_csrf = csrf_of(before_star_page.text)
    order_before = re.findall(r'class="paper-block[^"]*" data-paper-path="([^"]+)"', before_star_page.text)
    assert len(order_before) >= 4
    target = order_before[-1]

    starred = web.post(
        "/papers/star",
        data={"csrf": dana_csrf, "path": target, "back": "/papers"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert starred.status_code == 200
    star_body = starred.json()
    assert star_body["ok"] is True and star_body["starred"] is True and star_body["path"] == target
    assert target in star_body["starred_papers"]

    for _ in range(2):
        reloaded = web.get("/papers").text
        order_starred = re.findall(r'class="paper-block[^"]*" data-paper-path="([^"]+)"', reloaded)
        assert order_starred[0] == target
        assert f'class="paper-block is-starred" data-paper-path="{target}" data-starred="1"' in reloaded

    web.get("/dev-login?as=ilan")
    mentor_starred = web.get("/papers").text
    mentor_order = re.findall(r'class="paper-block[^"]*" data-paper-path="([^"]+)"', mentor_starred)
    assert mentor_order[0] == target
    assert 'class="star-mark"' in mentor_starred

    # Admin update_settings preserves starred_papers cleanly.
    live_brain.update_settings(ethan, meeting_summary_mode="dual")
    persisted = json.loads(origin_file(origin, SETTINGS_FILE))
    assert persisted["meeting_summary_mode"] == "dual"
    assert target in persisted["starred_papers"]

    web.get("/dev-login?as=dana")
    after_settings_page = web.get("/papers").text
    order_after_settings = re.findall(r'class="paper-block[^"]*" data-paper-path="([^"]+)"', after_settings_page)
    assert order_after_settings[0] == target

    # Unstarring restores the original order.
    dana_csrf = csrf_of(after_settings_page)
    unstarred = web.post(
        "/papers/star",
        data={"csrf": dana_csrf, "path": target, "back": "/papers"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert unstarred.status_code == 200
    unstar_body = unstarred.json()
    assert unstar_body["ok"] is True and unstar_body["starred"] is False
    assert target not in unstar_body["starred_papers"]

    after_unstar = web.get("/papers").text
    order_unstarred = re.findall(r'class="paper-block[^"]*" data-paper-path="([^"]+)"', after_unstar)
    assert order_unstarred == order_before
    assert f'data-paper-path="{target}" data-starred="0"' in after_unstar


def test_gemini_in_manual_connect_and_theme_toggle(web, settings):
    # Static theme.js asset is served as JavaScript with 200 OK.
    theme_js = web.get("/static/theme.js")
    assert theme_js.status_code == 200
    assert theme_js.headers["content-type"].startswith("text/javascript")
    assert "tbTheme" in theme_js.text and "data-theme-toggle" in theme_js.text

    # Teammate /connect includes Gemini CLI inside "Or connect it by hand".
    web.get("/dev-login?as=dana")
    team_connect = web.get("/connect")
    assert team_connect.status_code == 200
    team_by_hand = team_connect.text[team_connect.text.index('id="by-hand"') :]
    assert "Or connect it by hand" in team_by_hand
    assert "Gemini" in team_by_hand
    assert "gemini mcp add --transport http" in team_by_hand
    assert "http://testserver/mcp" in team_by_hand

    # Mentor /connect (with one-time mentor code) includes Gemini CLI inside "Or connect it by hand".
    asyncio.run(web.app.state.mentors.regenerate_code("ilan", base_team=settings.team))
    web.get("/dev-login?as=ilan")
    mentor_connect = web.get("/connect")
    assert mentor_connect.status_code == 200
    mentor_by_hand = mentor_connect.text[mentor_connect.text.index('id="by-hand"') :]
    assert "Or connect it by hand" in mentor_by_hand
    assert "Gemini" in mentor_by_hand
    assert "gemini mcp add --transport http" in mentor_by_hand
    assert "http://testserver/mentor/mcp" in mentor_by_hand

    # Mentor /connect Google fallback (no active one-time code) also includes Gemini CLI.
    asyncio.run(web.app.state.mentors.revoke_code("ilan", base_team=settings.team))
    mentor_google = web.get("/connect")
    assert mentor_google.status_code == 200
    mentor_google_by_hand = mentor_google.text[mentor_google.text.index('id="by-hand"') :]
    assert "Gemini" in mentor_google_by_hand
    assert "gemini mcp add --transport http" in mentor_google_by_hand

    # base.html loads /static/theme.js and places data-theme-toggle right next to the bell for both roles.
    for slug in ("dana", "ilan"):
        web.get(f"/dev-login?as={slug}")
        home = web.get("/")
        assert home.status_code == 200
        assert '<script src="/static/theme.js?v=' in home.text
        topbar = home.text[home.text.index('<header class="topbar">') : home.text.index("</header>")]
        actions = topbar[topbar.index('<div class="actions">') :]
        assert 'class="bell-wrap"' in actions and "data-theme-toggle" in actions
        assert actions.index('class="bell-wrap"') < actions.index("data-theme-toggle")

    # Document pages also load /static/theme.js and render data-theme-toggle in the topbar.
    web.get("/dev-login?as=dana")
    doc_page = web.get("/page/thesis.md")
    assert doc_page.status_code == 200
    assert '<script src="/static/theme.js?v=' in doc_page.text
    assert "data-theme-toggle" in doc_page.text
