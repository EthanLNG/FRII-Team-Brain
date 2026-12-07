import asyncio
import base64
import hashlib
import json
import re
from dataclasses import replace
from html import unescape
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from starlette.testclient import TestClient

from app.brain import Actor
from app.config import parse_team
from app.main import create_app
from app.mcp_server import MENTOR_ALLOWED_TOOLS
from app.rules import RuleError
from tests.conftest import TEAM_JSON, origin_file
from tests.test_mcp_and_portal import TOOLS


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html) or re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def test_roles_in_the_team_list(settings):
    assert [m.slug for m in settings.team.teammates] == ["ethan", "dana", "noa"]
    assert settings.team.by_slug("ilan").mentor is True
    with pytest.raises(ValueError, match="role must be one of member, mentor"):
        parse_team('[{"name": "X Y", "email": "x@y.z", "slug": "x", "role": "boss"}]')


def test_a_mentor_may_be_listed_before_they_have_an_email():
    team = parse_team(json.dumps([
        {"name": "Ethan Lang", "email": "ethan@example.com", "slug": "ethan", "admin": True},
        {"name": "Tony", "email": "", "slug": "tony", "role": "mentor"},
        {"name": "Other Mentor", "slug": "other", "role": "mentor"},  # no email key at all
    ]))
    tony = team.by_slug("tony")
    assert tony.mentor and not tony.can_sign_in and tony.email == ""
    assert team.by_email("") is None and team.by_email(None) is None  # nobody signs in as him yet
    assert tony.commit_email == "tony@no-email.invalid" and team.who("tony@no-email.invalid") is tony
    assert team.by_slug("ethan").can_sign_in
    with pytest.raises(ValueError, match="Not an email address"):
        parse_team('[{"name": "X Y", "email": "nope", "slug": "x"}]')


def test_a_mentor_without_an_email_on_the_website(settings, monkeypatch):
    team = json.loads(TEAM_JSON) + [{"name": "Tony", "email": "", "slug": "tony", "role": "mentor"}]
    settings = replace(settings, team=parse_team(json.dumps(team)))
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    with TestClient(create_app(settings)) as web:
        web.get("/dev-login?as=ethan")
        people = web.get("/people").text
        assert people.count("mentor-tag") == 2 and ">Tony<" in people
        web.get("/dev-login?as=tony")  # only in dev mode: in production he signs in with a mentor code or email
        home = web.get("/")
        assert home.status_code == 200 and "Tony" in home.text
        assert web.get("/people").status_code == 403


def test_restricted_mentor_domain_boundaries(brain, ethan, dana, ilan):
    # Seed a shared meeting (dual summary + transcript), a team-only meeting, an interview, and a connection.
    shared_meeting = brain.add_meeting(
        ethan,
        "Advisory sync",
        "Raw transcript line with SECRET_TRANSCRIPT_TOKEN.",
        date="2026-11-10",
        summary="Internal team summary with INTERNAL_ONLY_NOTE.",
        mentor_summary="Clean mentor summary about the curriculum pilot.",
        mentor_visible=True,
    )["saved"]
    team_meeting = brain.add_meeting(
        ethan,
        "Internal budget talk",
        "Private transcript details.",
        date="2026-11-11",
        summary="Team-only summary.",
        mentor_visible=False,
    )["saved"]
    iv_saved = brain.interviews.add(
        ethan,
        {
            "date": "2026-11-09",
            "interviewees": [{"name": "Rivka Levi", "role": "High school principal"}],
            "team": "ethan",
            "group": "Decision makers",
            "summary": "Principals want autonomy.",
            "insights": ["Autonomy unlocks teacher morale."],
        },
        transcript="Full interview transcript with Rivka.",
    )
    iv = brain.interviews.get(iv_saved["id"])
    brain.connections.add(
        ethan,
        {
            "name": "Avi Cohen",
            "role": "Education researcher",
            "heat": "hot",
            "contacted": True,
            "known_by": "ethan",
        },
        about="Key researcher on assessment reform.",
    )

    # CAN read main papers, shared meeting summaries (summary only), and interview transcripts.
    assert brain.fetch("thesis.md", member=ilan.member)["title"] == "Working thesis"
    assert brain.fetch("strategy.md", member=ilan.member)["title"] == "Strategy"
    shared_doc = brain.fetch(shared_meeting, member=ilan.member)
    assert "Clean mentor summary about the curriculum pilot." in shared_doc["text"]
    assert "INTERNAL_ONLY_NOTE" not in shared_doc["text"]
    assert "SECRET_TRANSCRIPT_TOKEN" not in shared_doc["text"]
    assert "## Transcript" not in shared_doc["text"]
    assert "Full interview transcript with Rivka." in brain.fetch(iv["link"], member=ilan.member)["text"]

    # CAN browse Interviews and Connections read-only; CANNOT modify them.
    assert len(brain.interviews.items()) == 1
    assert len(brain.connections.items()) == 1
    with pytest.raises(RuleError, match="Mentors read the brain and comment"):
        brain.interviews.add(
            ilan,
            {
                "date": "2026-11-12",
                "interviewees": [{"name": "Test Person", "role": "Teacher"}],
                "team": "ethan",
                "summary": "Summary",
                "insights": ["One"],
            },
        )
    with pytest.raises(RuleError, match="Mentors read the brain and comment"):
        brain.connections.add(
            ilan,
            {"name": "Someone", "role": "Role", "heat": "cold", "contacted": False},
        )
    with pytest.raises(RuleError, match="Mentors read the brain and comment"):
        brain.connections.set_about(ilan, "Avi Cohen", "Changed by mentor")

    # CAN comment, reply, edit, delete, and resolve own comments on main papers and shared meetings.
    c = brain.comments.comment(ilan, "strategy.md", "Strong line.", passage="clear trade-offs")
    brain.comments.act(ilan, "strategy.md", c["id"], "resolve")
    brain.comments.comment(ilan, shared_meeting, "Helpful summary.", passage="curriculum pilot")
    brain.reply(ilan, "thesis.md", "A thought for the team.")
    brain.reply(ilan, shared_meeting, "Happy to advise on the pilot.")

    # CANNOT read, comment, or reply on non-main pages or team-only meetings.
    for blocked in ("no-scores.md", "paradigm.md", "memory/decisions.md", "people/ethan/README.md", team_meeting):
        with pytest.raises(RuleError, match="Mentors can only"):
            brain.fetch(blocked, member=ilan.member)
        with pytest.raises(RuleError, match="Mentors can only"):
            brain.reply(ilan, blocked, "Should fail.")
    with pytest.raises(RuleError, match="Mentors can only"):
        brain.comments.comment(ilan, "no-scores.md", "Hidden.", passage="three things packed")
    with pytest.raises(RuleError, match="Mentors can only"):
        brain.comments.comment(ilan, "memory/decisions.md", "Hidden.", passage="Intro.")
    with pytest.raises(RuleError, match="Mentors can only"):
        brain.comments.comment(ilan, "people/ethan/README.md", "Hidden.", passage="Notes.")
    with pytest.raises(RuleError, match="Mentors can only"):
        brain.comments.comment(ilan, team_meeting, "Hidden.", passage="Team-only summary.")

    # CANNOT suggest edits, vote, see suggestions, or resolve others' comments.
    s = brain.comments.suggest(
        dana, "strategy.md", "Focus is our compass.", "Focus is our only compass.", "Stronger."
    )
    with pytest.raises(RuleError, match="Comment on the passage instead"):
        brain.comments.suggest(
            ilan, "strategy.md", "Focus is our compass.", "Focus is our loud compass.", "Louder."
        )
    with pytest.raises(RuleError, match="no comment"):
        brain.comments.act(ilan, "strategy.md", s["id"], "agree")
    assert [x["kind"] for x in brain.comments.list("strategy.md", "all", member=ilan.member)["comments"]] == ["comment"]
    other = brain.comments.comment(dana, "strategy.md", "Hmm.", passage="From milestones")
    brain.comments.act(ilan, "strategy.md", other["id"], "reply", "Agreed with Dana.")
    with pytest.raises(RuleError, match="resolves their own comments"):
        brain.comments.act(ilan, "strategy.md", other["id"], "resolve")
    view = brain.comments.view(
        "strategy.md", brain.comments.threads("strategy.md")[1], brain.repo.read("strategy.md"), ethan.member
    )
    assert "Ilan Mentor" not in view["waiting"]

    # CANNOT view, create, comment on, or move tasks (even tasks assigned to them by name).
    everyone_task = brain.tasks.add(ethan, "Approve the direction", "everyone")["task"]
    assert everyone_task["parts_done"] == "0 of 3"
    named_task = brain.tasks.add(ethan, "Review the deck", "Ilan")["task"]
    assert not brain.tasks.visible_to(everyone_task, ilan.member)
    assert not brain.tasks.visible_to(named_task, ilan.member)
    assert brain.tasks.list("all", member=ilan.member)["tasks"] == []
    with pytest.raises(RuleError, match="Mentors read the brain and comment"):
        brain.tasks.add(ilan, "Do something")
    with pytest.raises(RuleError, match="Mentors read the brain and comment"):
        brain.tasks.act(ilan, named_task["id"], "comment", text="Looks good")
    with pytest.raises(RuleError, match="Mentors read the brain and comment"):
        brain.tasks.act(ilan, named_task["id"], "move", status="done")

    # Pages, memory, decisions, and meetings are team-only writes.
    for change in (
        lambda: brain.write(ilan, "notes.md", "x", "x"),
        lambda: brain.edit(ilan, "strategy.md", "compass", "north star", "x"),
        lambda: brain.append_memory(ilan, "open-questions", "A question"),
        lambda: brain.record_decision(ilan, "x", "y", "z"),
        lambda: brain.add_meeting(ilan, "Chat", "Hello"),
    ):
        with pytest.raises(RuleError, match="Mentors read the brain and comment"):
            change()


def test_what_rings_for_the_mentor(brain, ethan, dana, ilan, settings):
    i = settings.team.by_slug("ilan")
    # @everyone, suggestions, tasks (even assigned by name), and mentions on unreadable pages NEVER ring.
    brain.comments.comment(dana, "strategy.md", "@everyone have a look", passage="clear trade-offs")
    brain.comments.suggest(
        dana, "strategy.md", "Focus is our compass.", "Focus is our compass!", "Louder."
    )
    brain.tasks.add(dana, "Approve the direction", "everyone", notes="@everyone @Ilan")
    his_task = brain.tasks.add(ethan, "Review the deck", "Ilan")["task"]
    brain.tasks.act(dana, his_task["id"], "comment", text="@Ilan the deck is in the drive.")
    brain.comments.comment(dana, "no-scores.md", "@Ilan what about scores?", passage="three things packed")
    brain.reply(dana, "no-scores.md", "@Ilan check this draft.")
    team_meeting = brain.add_meeting(
        ethan, "Private sync", "Transcript.", summary="Summary for team.", mentor_visible=False
    )["saved"]
    brain.comments.comment(dana, team_meeting, "@Ilan thoughts?", passage="Summary for team.")
    assert brain.bell.for_member(i, None) == {"notes": [], "waiting": [], "unread": 0}

    # Mentions and replies on pages the mentor CAN read DO ring.
    brain.comments.comment(ethan, "thesis.md", "@Ilan what do you think?", passage="the best in the world")
    bell = brain.bell.for_member(i, None)
    assert [n["text"] for n in bell["notes"]] == ["mentioned you in a comment on Working thesis"]
    assert bell["waiting"] == []

    # Replies to his own comment and in conversations he joined on readable pages ring.
    his = brain.comments.comment(ilan, "strategy.md", "Have you looked at our milestones?", passage="From milestones")
    brain.comments.act(dana, "strategy.md", his["id"], "reply", "Good idea, we will.")
    joined = brain.comments.comment(dana, "strategy.md", "Good framing?", passage="clear trade-offs")
    brain.comments.act(ilan, "strategy.md", joined["id"], "reply", "Yes, very clear.")
    brain.comments.act(ethan, "strategy.md", joined["id"], "reply", "Agreed.")
    brain.reply(dana, "thesis.md", "@Ilan we updated the opening.")
    texts = [n["text"] for n in brain.bell.for_member(i, None)["notes"]]
    assert "replied to your comment on Strategy" in texts
    assert "replied in a conversation you're in on Strategy" in texts
    assert "mentioned you in a reply to Working thesis" in texts
    assert not any("School without scores" in t or "Review the deck" in t or "Private sync" in t for t in texts)
    assert brain.bell.reasons(i, "strategy.md", brain.comments.threads("strategy.md")[-2]) == ["Replies to you"]

    # @everyone still reaches teammates.
    assert any(n["kind"] == "mention" for n in brain.bell.for_member(settings.team.by_slug("ethan"), None)["notes"])


@pytest.fixture
def web(settings, monkeypatch):
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    with TestClient(create_app(settings)) as client:
        yield client


def test_website_simplified_mentor_interface_and_session_invalidation(web, ethan, dana, settings, origin):
    brain = web.app.state.brain
    task = brain.tasks.add(ethan, "Approve the direction", "everyone")["task"]
    brain.tasks.add(ethan, "Review the deck", "ilan")
    shared_meeting = brain.add_meeting(
        ethan,
        "Shared Advisory Call",
        "RAW_TRANSCRIPT_SECRET_WORDS spoken during call.",
        date="2026-11-12",
        summary="TEAM_INTERNAL_SUMMARY_SECRET for the core team.",
        mentor_summary="MENTOR_VISIBLE_SUMMARY_TEXT about pilot schools.",
        mentor_visible=True,
    )["saved"]
    team_meeting = brain.add_meeting(
        ethan,
        "Team Budget Review",
        "Budget transcript.",
        date="2026-11-13",
        summary="Private team budget summary.",
        mentor_visible=False,
    )["saved"]
    brain.interviews.add(
        ethan,
        {
            "date": "2026-11-10",
            "interviewees": [{"name": "Miriam Shalev", "role": "Superintendent"}],
            "team": "ethan",
            "group": "Decision makers",
            "summary": "Insightful discussion.",
            "insights": ["District alignment matters."],
        },
    )
    brain.connections.add(
        ethan,
        {
            "name": "Noam Katz",
            "role": "EdTech founder",
            "heat": "onfire",
            "contacted": False,
            "known_by": "dana",
        },
        about="Connected to principals across Tel Aviv.",
    )
    s_strategy = brain.comments.suggest(
        dana, "strategy.md", "Focus is our compass.", "Focus is our only compass.", "Sharper."
    )
    brain.comments.comment(dana, "strategy.md", "Great metaphor.", passage="clear trade-offs")
    brain.comments.comment(dana, "no-scores.md", "Hidden draft note.", passage="three things packed")

    # Admin generates a personal mentor code for Ilan via Admin settings.
    web.get("/dev-login?as=ethan")
    settings_html = web.get("/settings").text
    admin_csrf = csrf_of(settings_html)
    regen = web.post(
        "/settings/mentors/regenerate",
        data={"csrf": admin_csrf, "slug": "ilan"},
        follow_redirects=False,
    )
    assert regen.status_code == 303
    first_code = asyncio.run(web.app.state.mentors.record_for("ilan", base_team=settings.team, force=True))["code"]
    assert first_code.startswith("MNT-")

    # Clear session and test one-time /mentor-login validation.
    web.cookies.clear()
    login_csrf = csrf_of(web.get("/").text)
    bad = web.post("/mentor-login", data={"csrf": login_csrf, "code": "MNT-WRONG-CODE-0000"}, follow_redirects=False)
    assert bad.status_code == 401 and "already been used" in bad.text

    # First login with the one-time code succeeds (303 to /).
    ok = web.post("/mentor-login", data={"csrf": login_csrf, "code": f"  {first_code.lower()}  "}, follow_redirects=False)
    assert ok.status_code == 303 and ok.headers["location"] == "/"
    mentor_cookie = web.cookies.get("team_brain")
    assert mentor_cookie

    # Second attempt with the SAME code from a fresh session fails with 401 ("already been used").
    web.cookies.clear()
    retry_csrf = csrf_of(web.get("/").text)
    reused = web.post("/mentor-login", data={"csrf": retry_csrf, "code": first_code}, follow_redirects=False)
    assert reused.status_code == 401 and "already been used" in reused.text
    web.cookies.clear()
    web.cookies.set("team_brain", mentor_cookie)

    # No folder created for a restricted mentor.
    with pytest.raises(Exception):
        origin_file(origin, "people/ilan/README.md")

    # Redesigned Mentor overview (welcome hero + ONLY the two big buttons) and sidebar including Mentor materials.
    home = web.get("/")
    assert home.status_code == 200
    assert "Mentor overview" in home.text and "mentor-hero" in home.text
    assert "Hi, Ilan" in home.text and "Welcome to Team Brain" in home.text
    assert "mentor-big-grid" in home.text
    big_buttons = re.findall(r'class="mentor-big-btn[^"]*" href="([^"]+)"', home.text)
    assert big_buttons == ["/papers", "/mentor-materials"]
    assert "Main papers" in home.text and "Mentor materials" in home.text
    nav_links = re.findall(r'class="nav-item[^"]*" href="([^"]+)"', home.text)
    assert nav_links == ["/", "/papers", "/mentor-materials", "/meetings", "/interviews", "/connections", "/connect"]
    for forbidden_link in ('href="/tasks"', 'href="/people"', 'href="/browse"', 'href="/settings"', 'href="/meetings/new"'):
        assert forbidden_link not in home.text
    assert '.mention[data-who="ilan"] {' in home.text and 'data-who="everyone"] {' not in home.text

    # All blocked routes return 403.
    mentor_csrf = csrf_of(home.text)
    for blocked_url in (
        "/tasks",
        f"/tasks/{task['id']}",
        "/people",
        "/browse",
        "/browse/memory",
        "/settings",
        "/meetings/new",
        "/page/no-scores.md",
        "/page/memory/decisions.md",
        "/page/people/ethan/README.md",
        f"/page/{team_meeting}",
    ):
        assert web.get(blocked_url).status_code == 403, blocked_url
    assert web.post("/tasks/new", data={"csrf": mentor_csrf, "title": "Nope"}).status_code == 403
    assert web.post("/tasks/act", data={"csrf": mentor_csrf, "id": task["id"], "action": "move", "status": "done"}).status_code == 403
    assert web.post("/meetings/new", data={"csrf": mentor_csrf, "title": "Nope", "text": "x"}).status_code == 403

    # All allowed routes return 200 and respect mentor boundaries.
    assert web.get("/papers").status_code == 200
    assert web.get("/page/thesis.md").status_code == 200
    strategy_page = web.get("/page/strategy.md")
    assert strategy_page.status_code == 200
    assert "Great metaphor." in strategy_page.text
    assert f'id="t-{s_strategy["id"]}"' not in strategy_page.text and "b-marked" not in strategy_page.text
    assert "Suggest a change" not in strategy_page.text

    meetings_page = web.get("/meetings")
    assert meetings_page.status_code == 200
    assert "Shared Advisory Call" in meetings_page.text
    assert "Team Budget Review" not in meetings_page.text
    assert 'href="/meetings/new"' not in meetings_page.text

    shared_page = web.get(f"/page/{shared_meeting}")
    assert shared_page.status_code == 200
    assert "MENTOR_VISIBLE_SUMMARY_TEXT" in shared_page.text
    assert "TEAM_INTERNAL_SUMMARY_SECRET" not in shared_page.text
    assert "RAW_TRANSCRIPT_SECRET_WORDS" not in shared_page.text
    assert "transcript-fold" not in shared_page.text
    assert "Evolution of this page" not in shared_page.text

    interviews_page = web.get("/interviews")
    assert interviews_page.status_code == 200 and "Miriam Shalev" in interviews_page.text
    assert "Add an interview" not in interviews_page.text

    connections_page = web.get("/connections")
    assert connections_page.status_code == 200 and "Noam Katz" in connections_page.text
    assert "Add a connection" not in connections_page.text

    connect_page = web.get("/connect")
    assert connect_page.status_code == 200
    assert "http://testserver/mentor/mcp" in connect_page.text
    assert f"/mentor/mcp/{first_code}" not in connect_page.text
    assert first_code in connect_page.text
    assert "Your mentor code is one-time use" in connect_page.text
    assert "permanently disabled" in connect_page.text

    comments_page = web.get("/comments?status=open").text
    assert "Great metaphor." in comments_page
    assert "Sharper." not in comments_page and "Hidden draft note." not in comments_page

    # Default regenerate in /settings creates a fresh code while keeping active sessions alive (revoke_existing=False).
    web.cookies.clear()
    web.get("/dev-login?as=ethan")
    admin_csrf = csrf_of(web.get("/settings").text)
    web.post("/settings/mentors/regenerate", data={"csrf": admin_csrf, "slug": "ilan"}, follow_redirects=False)
    second_code = asyncio.run(web.app.state.mentors.record_for("ilan", base_team=settings.team, force=True))["code"]
    assert second_code != first_code

    web.cookies.clear()
    web.cookies.set("team_brain", mentor_cookie)
    assert web.get("/papers").status_code == 200

    # Revoking access in /settings IMMEDIATELY invalidates the mentor's active web session and blocks login.
    web.cookies.clear()
    web.get("/dev-login?as=ethan")
    admin_csrf = csrf_of(web.get("/settings").text)
    web.post("/settings/mentors/revoke", data={"csrf": admin_csrf, "slug": "ilan"}, follow_redirects=False)

    web.cookies.clear()
    web.cookies.set("team_brain", mentor_cookie)
    assert web.get("/papers", follow_redirects=False).status_code == 303
    landing_after_revoke = web.get("/").text
    assert "Sign in with Google" in landing_after_revoke
    assert web.post(
        "/mentor-login",
        data={"csrf": csrf_of(landing_after_revoke), "code": second_code},
        follow_redirects=False,
    ).status_code == 401


def test_mentor_full_access_toggle(web, ethan, dana, settings):
    brain = web.app.state.brain
    team_meeting = brain.add_meeting(
        ethan,
        "Core Strategy Call",
        "TRANSCRIPT_ONLY_FULL_ACCESS_TEXT.",
        date="2026-11-14",
        summary="Full team summary.",
        mentor_visible=False,
    )["saved"]
    suggestion = brain.comments.suggest(
        dana,
        "no-scores.md",
        "A score is three things packed into one number.",
        "A score is three things in one number.",
        "Tighter.",
    )

    # Generate code for Ilan and sign him in as a restricted mentor.
    web.get("/dev-login?as=ethan")
    admin_csrf = csrf_of(web.get("/settings").text)
    web.post("/settings/mentors/regenerate", data={"csrf": admin_csrf, "slug": "ilan"}, follow_redirects=False)
    code = asyncio.run(web.app.state.mentors.record_for("ilan", base_team=settings.team, force=True))["code"]

    web.cookies.clear()
    login_csrf = csrf_of(web.get("/").text)
    assert web.post("/mentor-login", data={"csrf": login_csrf, "code": code}, follow_redirects=False).status_code == 303
    mentor_cookie = web.cookies.get("team_brain")
    assert web.get("/tasks").status_code == 403

    # Admin enables full_access=True via POST /settings/mentors/access.
    web.cookies.clear()
    web.get("/dev-login?as=ethan")
    admin_csrf = csrf_of(web.get("/settings").text)
    toggled = web.post(
        "/settings/mentors/access",
        data={"csrf": admin_csrf, "slug": "ilan", "full_access": "1"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert toggled.status_code == 200 and toggled.json()["ok"] is True and toggled.json()["full_access"] is True

    # Mentor immediately gets full dashboard, tasks, people, browse, team-only meetings + transcripts, no-scores, suggestions.
    web.cookies.clear()
    web.cookies.set("team_brain", mentor_cookie)
    home = web.get("/")
    assert home.status_code == 200
    assert "<span>Dashboard</span>" in home.text and 'href="/tasks"' in home.text
    assert 'href="/people"' in home.text and 'href="/browse"' in home.text
    assert 'href="/settings"' not in home.text

    tasks_page = web.get("/tasks")
    assert tasks_page.status_code == 200
    mentor_csrf = csrf_of(tasks_page.text)
    added_task = web.post(
        "/tasks/new",
        data={"csrf": mentor_csrf, "title": "Full-access mentor task", "for-set": "1", "for": "dana"},
        headers={"X-Frii-Fetch": "1"},
    )
    assert added_task.status_code == 200
    tid = added_task.json()["location"].split("#k-")[1]
    moved_task = web.post(
        "/tasks/act",
        data={"csrf": mentor_csrf, "id": tid, "action": "move", "status": "done"},
        headers={"X-Frii-Fetch": "1"},
    )
    assert moved_task.status_code == 200

    assert web.get("/people").status_code == 200
    assert web.get("/browse").status_code == 200
    assert "Core Strategy Call" in web.get("/meetings").text
    meeting_page = web.get(f"/page/{team_meeting}")
    assert meeting_page.status_code == 200
    assert "transcript-fold" in meeting_page.text and "TRANSCRIPT_ONLY_FULL_ACCESS_TEXT" in meeting_page.text

    no_scores = web.get("/page/no-scores.md")
    assert no_scores.status_code == 200
    assert "b-marked" in no_scores.text and "Suggest a change" in no_scores.text

    # Full-access mentor can add and edit interviews and connections.
    added_iv = web.post(
        "/interviews/new",
        data={
            "csrf": mentor_csrf,
            "date": "2026-11-15",
            "person_name": "Yael Ben-Ari",
            "person_role": "School principal",
            "team-set": "1",
            "team": "ethan",
            "group": "Experts",
            "summary": "Initial interview.",
            "insights": "Teachers need prep time.",
        },
        follow_redirects=False,
    )
    assert added_iv.status_code == 303 and added_iv.headers["location"].startswith("/interviews/")
    iv_id = added_iv.headers["location"].split("/interviews/")[1]
    edited_iv = web.post(
        "/interviews/act",
        data={"csrf": mentor_csrf, "id": iv_id, "action": "edit", "summary": "Updated interview summary."},
        follow_redirects=False,
    )
    assert edited_iv.status_code == 303

    added_conn = web.post(
        "/connections/new",
        data={
            "csrf": mentor_csrf,
            "name": "Omer Tal",
            "role": "Policy advisor",
            "heat": "hot",
            "contacted-set": "1",
            "contacted": "1",
            "known-set": "1",
            "known_by": "ethan",
            "about": "Advises municipal education leaders.",
        },
        follow_redirects=False,
    )
    assert added_conn.status_code == 303 and "#c-" in added_conn.headers["location"]
    cid = added_conn.headers["location"].split("#c-")[1]
    edited_conn = web.post(
        "/connections/act",
        data={"csrf": mentor_csrf, "id": cid, "action": "edit", "role": "Senior policy advisor"},
        follow_redirects=False,
    )
    assert edited_conn.status_code == 303

    # Full-access mentor STILL gets 403 on /settings and STILL cannot direct-edit shared docs or force-accept.
    assert web.get("/settings").status_code == 403
    assert web.post("/settings/summary-mode", data={"csrf": mentor_csrf, "mode": "dual"}).status_code == 403
    full_ilan = Actor(brain.team.by_slug("ilan"), "the website")
    assert full_ilan.member.full_access is True and full_ilan.member.admin is False
    with pytest.raises(RuleError, match="Only Ethan Lang can edit shared documents"):
        brain.write(full_ilan, "thesis.md", "# Rewritten\n", "no")
    with pytest.raises(RuleError, match="Ethan Lang"):
        brain.comments.act(full_ilan, "no-scores.md", suggestion["id"], "accept", force=True)

    # Admin toggles full_access=False -> restricted boundaries immediately restored!
    web.cookies.clear()
    web.get("/dev-login?as=ethan")
    admin_csrf = csrf_of(web.get("/settings").text)
    reverted = web.post(
        "/settings/mentors/access",
        data={"csrf": admin_csrf, "slug": "ilan", "full_access": "0"},
        headers={"X-Frii-Fetch": "2"},
    )
    assert reverted.status_code == 200 and reverted.json()["full_access"] is False

    web.cookies.clear()
    web.cookies.set("team_brain", mentor_cookie)
    assert "Mentor overview" in web.get("/").text
    for blocked_url in ("/tasks", "/people", "/browse", "/page/no-scores.md", f"/page/{team_meeting}"):
        assert web.get(blocked_url).status_code == 403, blocked_url


async def test_live_mentor_mcp_endpoint(settings, ethan):
    app = create_app(settings)

    def asgi_client_factory(**kwargs):
        return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), **kwargs)

    async with app.router.lifespan_context(app):
        brain = app.state.brain
        shared_meeting = brain.add_meeting(
            ethan,
            "Mentor Sync",
            "RAW_MCP_TRANSCRIPT_SECRET.",
            date="2026-11-15",
            summary="TEAM_ONLY_MCP_SUMMARY.",
            mentor_summary="MENTOR_ONLY_MCP_SUMMARY about teacher training.",
            mentor_visible=True,
        )["saved"]
        team_meeting = brain.add_meeting(
            ethan,
            "Private Team Sync",
            "Private transcript.",
            date="2026-11-16",
            summary="Private summary.",
            mentor_visible=False,
        )["saved"]
        material_path = brain.add_mentor_material(
            ethan,
            "Mentor Pilot Brief",
            "Curated brief for mentors about pilot schools.",
            "Shared with mentors",
        )["saved"]
        brain.interviews.add(
            ethan,
            {
                "date": "2026-11-12",
                "interviewees": [{"name": "Tamar Goldstein", "role": "Teacher"}],
                "team": "ethan",
                "group": "Users",
                "summary": "Teachers want mentorship.",
                "insights": ["Mentorship prevents burnout."],
            },
        )
        brain.connections.add(
            ethan,
            {
                "name": "Gadi Alon",
                "role": "Foundation director",
                "heat": "hot",
                "contacted": True,
                "known_by": "ethan",
            },
            about="Supports pilot schools.",
        )

        rec = await app.state.mentors.regenerate_code("ilan", base_team=settings.team)
        code = rec["code"]
        assert code.startswith("MNT-") and rec["status"] == "unused"

        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
        ) as raw_client:
            # 1. Unauthenticated POST /mentor/mcp returns 401 with WWW-Authenticate pointing to protected resource metadata.
            unauth = await raw_client.post("/mentor/mcp", json={})
            assert unauth.status_code == 401
            www_auth = unauth.headers.get("www-authenticate", "")
            assert "/.well-known/oauth-protected-resource/mentor/mcp" in www_auth

            # 2. Legacy /mentor/mcp/{code} route is removed (404).
            legacy = await raw_client.post(f"/mentor/mcp/{code}", json={})
            assert legacy.status_code == 404

            # 3. OAuth 2.1 discovery documents.
            prm = await raw_client.get("/.well-known/oauth-protected-resource/mentor/mcp")
            assert prm.status_code == 200, prm.text
            prm_data = prm.json()
            assert prm_data["resource"] == "http://testserver/mentor/mcp"
            assert [s.rstrip("/") for s in prm_data["authorization_servers"]] == [
                "http://testserver/mentor-oauth"
            ]

            as_meta = await raw_client.get("/.well-known/oauth-authorization-server/mentor-oauth")
            assert as_meta.status_code == 200, as_meta.text
            meta = as_meta.json()
            assert meta["issuer"].rstrip("/") == "http://testserver/mentor-oauth"
            assert meta["authorization_endpoint"] == "http://testserver/mentor-oauth/authorize"
            assert meta["token_endpoint"] == "http://testserver/mentor-oauth/token"
            assert meta["registration_endpoint"] == "http://testserver/mentor-oauth/register"
            assert "S256" in meta["code_challenge_methods_supported"]

            # 4. Dynamic Client Registration (DCR) + PKCE S256 authorization flow.
            redirect_uri = "http://127.0.0.1:50423/callback"
            reg = await raw_client.post(
                "/mentor-oauth/register",
                json={
                    "client_name": "Claude Mentor Test",
                    "redirect_uris": [redirect_uri],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "token_endpoint_auth_method": "none",
                },
            )
            assert reg.status_code == 201, reg.text
            client_id = reg.json()["client_id"]

            code_verifier = "mentor-pkce-verifier-" + ("a" * 40)
            code_challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
                .rstrip(b"=")
                .decode("ascii")
            )

            authz = await raw_client.get(
                "/mentor-oauth/authorize",
                params={
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": "mentor",
                    "state": "mentor-state-123",
                    "code_challenge": code_challenge,
                    "code_challenge_method": "S256",
                    "resource": "http://testserver/mentor/mcp",
                },
                follow_redirects=False,
            )
            assert authz.status_code == 302, authz.text
            login_url = authz.headers["location"]
            assert "/mentor-oauth/login?txn=" in login_url

            login_page = await raw_client.get(login_url)
            assert login_page.status_code == 200, login_page.text
            assert "Claude Mentor Test" in login_page.text
            txn_id = re.search(r'name="txn" value="([^"]+)"', login_page.text).group(1)
            oauth_csrf = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)

            logged_in = await raw_client.post(
                "/mentor-oauth/login",
                data={
                    "txn": txn_id,
                    "csrf_token": oauth_csrf,
                    "action": "approve",
                    "code": code,
                },
                follow_redirects=False,
            )
            assert logged_in.status_code == 200, logged_in.text
            assert "Copy onboarding prompt" in logged_in.text
            callback_match = re.search(r'data-callback="([^"]+)"', logged_in.text)
            assert callback_match is not None
            callback_parsed = urlparse(unescape(callback_match.group(1)))
            callback_qs = parse_qs(callback_parsed.query)
            assert callback_parsed.hostname == "127.0.0.1" and callback_parsed.port == 50423
            assert callback_qs["state"] == ["mentor-state-123"]
            assert callback_qs["iss"] == ["http://testserver/mentor-oauth"]
            auth_code = callback_qs["code"][0]

            # 5. Mentor code is IMMEDIATELY burned, cannot be reused on OAuth or web login, and /connect hides it.
            burned = await app.state.mentors.record_for("ilan", base_team=settings.team, force=True)
            assert burned["code"] == ""
            assert burned["code_ai_used"] is True
            assert burned["ai_connected"] is True
            assert burned["status"] == "used"

            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
            ) as retry_client:
                retry_authz = await retry_client.get(
                    "/mentor-oauth/authorize",
                    params={
                        "client_id": client_id,
                        "redirect_uri": redirect_uri,
                        "response_type": "code",
                        "scope": "mentor",
                        "state": "retry-state",
                        "code_challenge": code_challenge,
                        "code_challenge_method": "S256",
                    },
                    follow_redirects=False,
                )
                assert retry_authz.status_code == 302
                retry_login_page = await retry_client.get(retry_authz.headers["location"])
                retry_txn = re.search(r'name="txn" value="([^"]+)"', retry_login_page.text).group(1)
                retry_csrf = re.search(r'name="csrf_token" value="([^"]+)"', retry_login_page.text).group(1)
                retry_oauth = await retry_client.post(
                    "/mentor-oauth/login",
                    data={
                        "txn": retry_txn,
                        "csrf_token": retry_csrf,
                        "action": "approve",
                        "code": code,
                    },
                    follow_redirects=False,
                )
                assert retry_oauth.status_code == 401
                assert "already been used" in retry_oauth.text

                landing_retry = await retry_client.get("/")
                retry_web = await retry_client.post(
                    "/mentor-login",
                    data={"csrf": csrf_of(landing_retry.text), "code": code},
                    follow_redirects=False,
                )
                assert retry_web.status_code == 401
                assert "already been used" in retry_web.text

            connect_after = await raw_client.get("/connect")
            assert connect_after.status_code == 200
            assert "Your AI is connected" in connect_after.text
            assert code not in connect_after.text
            assert "mentor-one-time-code" not in connect_after.text

            # 6. Exchange authorization code + PKCE verifier for Bearer access_token + refresh_token.
            token_res = await raw_client.post(
                "/mentor-oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": auth_code,
                    "redirect_uri": redirect_uri,
                    "client_id": client_id,
                    "code_verifier": code_verifier,
                    "resource": "http://testserver/mentor/mcp",
                },
            )
            assert token_res.status_code == 200, token_res.text
            tokens = token_res.json()
            assert tokens["token_type"].lower() == "bearer"
            access_token = tokens["access_token"]
            refresh_token = tokens["refresh_token"]
            assert access_token and refresh_token

        def mentor_transport(token: str) -> StreamableHttpTransport:
            return StreamableHttpTransport(
                "http://testserver/mentor/mcp",
                headers={"Authorization": f"Bearer {token}"},
                httpx_client_factory=asgi_client_factory,
            )

        # 7. Restricted mentor via OAuth Bearer token: exact 11 tools, reads allowed docs, blocks restricted docs.
        async with Client(mentor_transport(access_token)) as client:
            tools = {t.name for t in await client.list_tools()}
            assert tools == MENTOR_ALLOWED_TOOLS
            assert len(tools) == 11

            thesis = (await client.call_tool("fetch", {"id": "thesis.md"})).data
            assert thesis["title"] == "Working thesis"

            material = (await client.call_tool("fetch", {"id": material_path})).data
            assert "Curated brief for mentors about pilot schools." in material["text"]

            shared = (await client.call_tool("fetch", {"id": shared_meeting})).data
            assert "MENTOR_ONLY_MCP_SUMMARY about teacher training." in shared["text"]
            assert "## Transcript" not in shared["text"]
            assert "RAW_MCP_TRANSCRIPT_SECRET" not in shared["text"]
            assert "TEAM_ONLY_MCP_SUMMARY" not in shared["text"]

            blocked_mem = await client.call_tool("fetch", {"id": "memory/decisions.md"}, raise_on_error=False)
            assert blocked_mem.is_error
            blocked_mtg = await client.call_tool("fetch", {"id": team_meeting}, raise_on_error=False)
            assert blocked_mtg.is_error
            blocked_tool = await client.call_tool(
                "add_task", {"title": "Should fail"}, raise_on_error=False
            )
            assert blocked_tool.is_error

            interviews = (await client.call_tool("list_interviews", {})).data["interviews"]
            assert len(interviews) == 1 and interviews[0]["interviewees"][0]["name"] == "Tamar Goldstein"
            connections = (await client.call_tool("list_connections", {})).data["connections"]
            assert len(connections) == 1 and connections[0]["name"] == "Gadi Alon"

            commented = (
                await client.call_tool(
                    "comment",
                    {"path": "thesis.md", "passage": "the best in the world", "text": "Bold and inspiring."},
                )
            ).data
            assert commented["kind"] == "comment" and commented["page"] == "thesis.md"

            # Consecutive call on mentor material also succeeds.
            material_comment = (
                await client.call_tool(
                    "comment",
                    {"path": material_path, "passage": "pilot schools", "text": "Great brief for advisors."},
                )
            ).data
            assert material_comment["kind"] == "comment" and material_comment["page"] == material_path

        # 8. After set_full_access(True): all 28 tools available, memory/decisions.md and add_task succeed.
        await app.state.mentors.set_full_access("ilan", True, base_team=settings.team)
        async with Client(mentor_transport(access_token)) as client:
            tools = {t.name for t in await client.list_tools()}
            assert tools == TOOLS
            assert len(tools) == 28

            decisions = (await client.call_tool("fetch", {"id": "memory/decisions.md"})).data
            assert decisions["title"] == "Decisions"
            created_task = (
                await client.call_tool("add_task", {"title": "Follow up with Tamar", "for_whom": "Dana"})
            ).data
            assert created_task["task"]["title"] == "Follow up with Tamar"

        # 9. Refresh token rotates cleanly (new pair works, old pair rejected).
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
        ) as raw_client:
            refreshed = await raw_client.post(
                "/mentor-oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": client_id,
                },
            )
            assert refreshed.status_code == 200, refreshed.text
            next_tokens = refreshed.json()
            access_token_2 = next_tokens["access_token"]
            refresh_token_2 = next_tokens["refresh_token"]
            assert access_token_2 != access_token and refresh_token_2 != refresh_token

            stale_access = await raw_client.post(
                "/mentor/mcp",
                headers={"Authorization": f"Bearer {access_token}"},
                json={},
            )
            assert stale_access.status_code == 401

            stale_refresh = await raw_client.post(
                "/mentor-oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": client_id,
                },
            )
            assert stale_refresh.status_code == 401 and stale_refresh.json()["error"] == "invalid_grant"

        async with Client(mentor_transport(access_token_2)) as client:
            assert (await client.call_tool("fetch", {"id": "thesis.md"})).data["title"] == "Working thesis"

        # 10. After revoke_code(): HTTP 401 immediately and refresh fails.
        await app.state.mentors.revoke_code("ilan", base_team=settings.team)
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
        ) as raw_client:
            revoked = await raw_client.post(
                "/mentor/mcp",
                headers={"Authorization": f"Bearer {access_token_2}"},
                json={},
            )
            assert revoked.status_code == 401

            revoked_refresh = await raw_client.post(
                "/mentor-oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token_2,
                    "client_id": client_id,
                },
            )
            assert revoked_refresh.status_code == 401 and revoked_refresh.json()["error"] == "invalid_grant"
