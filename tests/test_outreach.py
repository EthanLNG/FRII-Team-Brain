import json
import re

import pytest
from starlette.testclient import TestClient

from app.main import create_app
from app.rules import RuleError
from tests.conftest import git, origin_file, origin_log


@pytest.fixture
def web(settings, monkeypatch):
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    with TestClient(create_app(settings)) as client:
        yield client


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def test_an_interview_is_kept_with_its_people_and_insights(brain, ethan, dana, origin):
    saved = brain.interviews.add(ethan, {
        "date": "2026-12-01",
        "team": ["ethan", "Dana"],
        "interviewees": [{"name": "Rina Cohen", "role": "Principal, Rabin High School"}, {"name": "", "role": ""}],
        "group": "experts",
        "insights": "- Teachers plan with AI already\n2. Nobody assesses with it",
    })
    item = brain.interviews.get(saved["id"])
    assert item["team"] == ["ethan", "dana"] and item["group"] == "Experts"
    assert item["interviewees"] == [{"name": "Rina Cohen", "role": "Principal, Rabin High School"}]
    assert item["insights"] == ["Teachers plan with AI already", "Nobody assesses with it"]
    page = origin_file(origin, "memory/interviews.md")
    assert f"- 2026-12-01 — Rina Cohen (Principal, Rabin High School) — with Ethan Lang, Dana Test [Experts] · #{saved['id']}" in page
    assert "  - Nobody assesses with it" in page and "Added the interview with Rina Cohen (2026-12-01)." in page
    assert origin_log(origin)[0].startswith("Ethan Lang|ethan@example.com|Add an interview: with Rina Cohen")

    brain.interviews.edit(dana, saved["id"], {"insights": "Only one insight now"})
    assert brain.interviews.get(saved["id"])["insights"] == ["Only one insight now"]
    with pytest.raises(RuleError, match="Nothing changed"):
        brain.interviews.edit(dana, saved["id"], {"insights": "Only one insight now"})
    brain.interviews.remove(dana, saved["id"])
    assert brain.interviews.items() == []
    assert "_No interviews yet._" in origin_file(origin, "memory/interviews.md")


def test_an_interview_needs_a_name_and_a_job_title(brain, ethan, ilan):
    with pytest.raises(RuleError, match="at least one person"):
        brain.interviews.add(ethan, {"date": "2026-12-01", "interviewees": []})
    with pytest.raises(RuleError, match="Rina's job title"):
        brain.interviews.add(ethan, {"date": "2026-12-01", "interviewees": [{"name": "Rina", "role": ""}]})
    with pytest.raises(RuleError, match="Give the date"):
        brain.interviews.add(ethan, {"interviewees": [{"name": "Rina", "role": "Teacher"}]})
    with pytest.raises(RuleError, match="Mentors"):
        brain.interviews.add(ilan, {"date": "2026-12-01", "interviewees": [{"name": "Rina", "role": "Teacher"}]})


def test_connections_are_warmest_first_with_up_to_three_links(brain, ethan, dana, origin):
    cold = brain.connections.add(ethan, {"name": "Avi Levi", "role": "Economist", "heat": "cold"})
    fire = brain.connections.add(ethan, {
        "name": "Yael Bar", "role": "Deputy Director, Ministry of Education", "heat": "onfire", "known_by": "Ethan",
        "links": [{"name": "Moshe K", "role": "CEO, edtech"}, {"name": "Tal", "role": ""}, {"name": "", "role": ""}],
    })
    assert [c["name"] for c in brain.connections.items()] == ["Yael Bar", "Avi Levi"]
    assert [c["name"] for c in brain.connections.sort(brain.connections.items(), "name")] == ["Avi Levi", "Yael Bar"]
    assert [c["name"] for c in brain.connections.sort(brain.connections.items(), "new")] == ["Yael Bar", "Avi Levi"]
    yael = brain.connections.get(fire["id"])
    assert yael["links"] == [{"name": "Moshe K", "role": "CEO, edtech", "status": "notasked"}, {"name": "Tal", "role": "", "status": "notasked"}]
    assert not yael["contacted"]
    brain.connections.toggle_contacted(ethan, fire["id"])
    assert brain.connections.get(fire["id"])["contacted"] is True

    # Each introduction moves along on its own, and editing the links keeps how far each has got.
    brain.connections.set_intro(dana, fire["id"], "moshe k", "asked")
    with pytest.raises(RuleError, match="already Asked for intro"):
        brain.connections.set_intro(dana, fire["id"], "Moshe K", "asked")
    with pytest.raises(RuleError, match="no one called"):
        brain.connections.set_intro(dana, fire["id"], "Nobody", "asked")
    brain.connections.edit(dana, fire["id"], {"links": [{"name": "Moshe K", "role": "CEO"}, {"name": "Tal", "role": "", "status": "talked"}]})
    assert [(x["name"], x["status"], x["via"]["name"]) for x in brain.connections.introductions()] == [
        ("Moshe K", "asked", "Yael Bar"), ("Tal", "talked", "Yael Bar"),
    ]
    page = origin_file(origin, "memory/connections.md")
    assert (f"- Yael Bar (Deputy Director, Ministry of Education) — On fire — contacted — known by Ethan Lang "
            f"· can link us to Moshe K (CEO, asked for intro); Tal (we talked) · #{fire['id']}") in page
    assert f"- Avi Levi (Economist) — Cold — not contacted yet · #{cold['id']}" in page
    assert "The introduction to Moshe K through Yael Bar is now: Asked for intro." in page
    assert json.loads(origin_file(origin, "memory/connections.json"))["connections"][0]["name"] == "Avi Levi"
    with pytest.raises(RuleError, match="Up to 3"):
        brain.connections.add(ethan, {"name": "X", "links": [{"name": n, "role": ""} for n in "abcd"]})
    with pytest.raises(RuleError, match="How warm"):
        brain.connections.add(ethan, {"name": "X", "heat": "lukewarm"})


def test_all_the_screens_on_the_website(web, origin):
    web.get("/dev-login?as=dana")
    page = web.get("/interviews")
    assert page.status_code == 200 and "No interviews yet" in page.text
    assert 'href="/interviews"' in page.text and 'href="/connections"' in page.text
    assert "<h1>Networking</h1>" in web.get("/connections").text  # the screen is called Networking; its address stays
    token = csrf_of(page.text)

    made = web.post("/connections/new", data={
        "csrf": token, "name": "Rina Cohen", "role": "Principal", "heat": "hot", "about": "Leads a school that already dropped grades.", "contacted-set": "1", "contacted": "0",
        "known-set": "1", "known_by": "noa", "link_name": ["Gil A", "", ""], "link_role": ["Teacher", "", ""],
        "link_status": ["notasked", "notasked", "notasked"],
    }, headers={"X-Frii-Fetch": "1"})
    assert made.status_code == 200, made.text
    cid = made.json()["location"].split("#c-")[1]

    # An interview with a pasted transcript: the transcript is kept in interviews/, not with the meetings.
    made = web.post("/interviews/new", data={
        "csrf": token, "date": "2026-12-01", "group": "Experts", "person_name": ["Rina Cohen", ""], "person_role": ["Principal", ""],
        "team-set": "1", "team": ["dana", "noa"], "summary": "Talked about @Ethan's paper.", "insights": "Schools want fewer tests",
        "transcript": "Line one of what was said.\nLine two.",
    }, headers={"X-Frii-Fetch": "1"})
    assert made.status_code == 200, made.text
    iid = made.json()["location"].removeprefix("/interviews/")
    assert "Line two." in origin_file(origin, "interviews/2026-12-01-interview-with-rina-cohen.md")
    assert git("ls-tree", "--name-only", "main", "meetings/", cwd=origin).split() == ["meetings/README.md"]
    assert "Interview with Rina Cohen" not in web.get("/meetings").text

    # On the list, the card opens the interview, not the person.
    listing = web.get("/interviews").text
    card = listing[listing.index(f'id="i-{iid}"'):]
    card = card[: card.index("</article>")]
    assert f'href="/interviews/{iid}"' in card and "/person/" not in card and "Talked about" in card

    # On the interview's page: the summary, the transcript, and each name opens the person, with a way back.
    interview = web.get(f"/interviews/{iid}").text
    assert "Summary" in interview and "Line one of what was said." in interview and "Schools want fewer tests" in interview
    assert f'href="/person/Rina%20Cohen?from={iid}"' in interview
    person = web.get(f"/person/Rina%20Cohen?from={iid}").text
    assert f'href="/interviews/{iid}"' in person and "Back to the interview with Rina Cohen" in person
    assert "Gil A" in person and "Not asked yet" in person and "Leads a school that already dropped grades." in person

    # Anyone on the team writes who a person is and why they matter, on their page; it shows in the tables too.
    saved = web.post("/connections/act", data={"csrf": token, "id": "", "action": "about", "name": "Gil A",
                                               "about": "Runs the teachers' forum. Knows what teachers think.", "back": "/person/Gil%20A"},
                     headers={"X-Frii-Fetch": "1"})
    assert saved.status_code == 200 and saved.json()["location"] == "/person/Gil%20A"
    assert "Runs the teachers&#39; forum" in web.get("/person/Gil%20A").text
    assert "Runs the teachers&#39; forum" in web.get("/connections").text and "Runs the teachers&#39; forum" in web.get("/connections?show=intros").text
    assert "  - Why Gil A matters: Runs the teachers' forum. Knows what teachers think." in origin_file(origin, "memory/connections.md")
    again = web.post("/connections/act", data={"csrf": token, "action": "about", "name": "Gil A",
                                               "about": "Runs the teachers' forum. Knows what teachers think."}, headers={"X-Frii-Fetch": "1"})
    assert again.status_code == 400 and "Nothing changed" in again.json()["error"]

    # Someone a connection can link us to has a page too, and the introduction moves along from it.
    gil = web.get("/person/Gil%20A").text
    assert "Can introduce us" in gil and "Rina Cohen" in gil and "Not in our connections yet" in gil
    moved = web.post("/connections/act", data={"csrf": token, "id": cid, "action": "intro", "name": "Gil A", "status": "introduced",
                                               "back": "/person/Gil%20A"}, headers={"X-Frii-Fetch": "1"})
    assert moved.json()["location"] == "/person/Gil%20A"
    intros = web.get("/connections?show=intros").text
    assert "Gil A" in intros and 'class="intro-step introduced on"' in intros
    assert web.get("/person/Nobody%20Here").status_code == 404
    assert web.get(f"/connections/{cid}", follow_redirects=False).headers["location"] == "/person/Rina%20Cohen"

    table = web.get("/connections?sort=name").text
    row = table[table.index(f'id="c-{cid}"'):]
    row = row[: row.index("</tr>")]
    assert "Hot" in row and "Not yet" in row and "Gil A" in row and "Interviewed" in row and "Introduced" in row
    assert 'class="sort-opt on" href="/connections?sort=name"' in table
    web.post("/connections/act", data={"csrf": token, "id": cid, "action": "contacted", "back": "list"})
    assert "Contacted" in web.get("/connections?show=hot").text
    assert "No connections match" in web.get("/connections?show=cold").text

    bad = web.post("/interviews/new", data={"csrf": token, "date": "2026-12-01", "person_name": ["Rina"], "person_role": [""],
                                            "transcript": "Should not be saved."}, headers={"X-Frii-Fetch": "1"})
    assert bad.status_code == 400 and "job title" in bad.json()["error"]
    transcripts = git("ls-tree", "--name-only", "main", "interviews/", cwd=origin).split()
    assert transcripts == ["interviews/2026-12-01-interview-with-rina-cohen.md"]  # the bad one left no transcript

    removed = web.post("/connections/act", data={"csrf": token, "id": cid, "action": "remove"}, headers={"X-Frii-Fetch": "1"})
    assert removed.json()["location"] == "/connections"
    assert "No connections yet" in web.get("/connections").text

    # A mentor reads but doesn't change.
    web.get("/dev-login?as=ilan")
    assert "Add an interview" not in web.get("/interviews").text
    refused = web.post("/interviews/act", data={"csrf": csrf_of(web.get("/interviews").text), "id": iid, "action": "remove"},
                       headers={"X-Frii-Fetch": "1"})
    assert refused.status_code == 400


async def test_the_ai_tools_ask_the_person_first(brain, settings, origin):
    from fastmcp import Client
    from fastmcp.exceptions import ToolError

    from app.mcp_server import build_mcp

    mcp = build_mcp(settings, brain, store=None)
    async with Client(mcp) as client:
        # The workflow is in the instructions and the tools themselves.
        add = next(t for t in await client.list_tools() if t.name == "add_interview")
        assert "Ask your person for the insights" in add.description and "never guess who said what" in add.description
        prompt = await client.get_prompt("interview", {"transcript": "Q: How do you assess? A: We don't grade."})
        assert "deeper insights" in prompt.messages[0].content.text and "We don't grade." in prompt.messages[0].content.text

        interview = {
            "date": "2026-12-01", "interviewees": [{"name": "Rina Cohen", "role": "Principal, Rabin High School"}],
            "team": "Ethan, Dana", "summary": "Her school dropped grades in year 7.", "insights": ["Parents asked for grades back"],
            "group": "Experts", "transcript": "Q: How do you assess?\nA: We don't grade.",
        }
        # Not checked with the person yet: nothing is saved.
        with pytest.raises(ToolError, match="checked_with_person=true"):
            await client.call_tool("add_interview", {**interview, "checked_with_person": False})
        assert brain.interviews.items() == []

        saved = (await client.call_tool("add_interview", {**interview, "checked_with_person": True})).data
        assert saved["interview"]["transcript"] == "interviews/2026-12-01-interview-with-rina-cohen.md"
        assert saved["interview"]["team"] == ["Ethan Lang", "Dana Test"]
        assert saved["people"] == [{"name": "Rina Cohen", "is_a_connection": False, "why_they_matter": ""}]
        assert "describe_person" in saved["next"] and "add_connection" in saved["next"]
        assert "We don't grade." in origin_file(origin, saved["interview"]["transcript"])

        iid = saved["interview"]["id"]
        more = (await client.call_tool("update_interview", {"id": iid, "insights": ["Parents asked for grades back", "Teachers felt freer"]})).data
        assert more["interview"]["insights"] == ["Parents asked for grades back", "Teachers felt freer"]

        with pytest.raises(ToolError, match="why they matter"):
            await client.call_tool("add_connection", {"name": "Rina Cohen", "role": "Principal", "heat": "hot", "contacted": True,
                                                      "why_they_matter": "", "checked_with_person": True})
        conn = (await client.call_tool("add_connection", {
            "name": "Rina Cohen", "role": "Principal, Rabin High School", "heat": "onfire", "contacted": True, "known_by": "Ethan",
            "why_they_matter": "Ran a school without grades for three years.", "checked_with_person": True,
            "can_link_us_to": [{"name": "Gil Amar", "role": "Head of the teachers' forum"}],
        })).data
        assert conn["connection"]["heat"] == "On fire" and conn["connection"]["why_they_matter"].startswith("Ran a school")
        assert conn["connection"]["can_link_us_to"][0]["introduction"] == "Not asked yet"

        (await client.call_tool("update_connection", {"connection": "rina cohen", "introduction_to": "Gil Amar", "introduction_status": "asked"}))
        (await client.call_tool("describe_person", {"name": "Gil Amar", "why_they_matter": "Speaks for thousands of teachers."}))
        intros = (await client.call_tool("list_connections", {"show": "introductions"})).data["introductions"]
        assert intros == [{"name": "Gil Amar", "role": "Head of the teachers' forum", "introduction": "Asked for intro", "through": "Rina Cohen",
                           "connection_id": conn["connection"]["id"], "why_they_matter": "Speaks for thousands of teachers."}]

        rina = (await client.call_tool("get_person", {"name": "Rina Cohen"})).data
        assert rina["connection"]["contacted"] is True and rina["interviews"][0]["id"] == iid and "missing" not in rina
        gil = (await client.call_tool("get_person", {"name": "Gil Amar"})).data
        assert gil["can_introduce_us"][0]["through"] == "Rina Cohen" and gil["connection"] is None
        listed = (await client.call_tool("list_interviews", {"group": "experts"})).data
        assert listed["total"] == 1 and listed["interviews"][0]["summary"].startswith("Her school")
        with pytest.raises(ToolError, match="Nobody called"):
            await client.call_tool("get_person", {"name": "Someone Else"})


def test_interviews_page_shows_hypotheses_card_and_purpose(web, origin):
    web.get("/dev-login?as=ethan")
    brain = web.app.state.brain
    from app.brain import Actor
    ethan_actor = Actor(brain.team.by_slug("ethan"), "Claude")
    brain.write(ethan_actor, "hypotheses.md", "# Core hypotheses v0.4\n\nTesting our base hypotheses.\n", "Add hypotheses")
    brain.write(ethan_actor, "interview-methods.md", "# Interview methods v0.1\n\nTwo-phase discovery.\n", "Add methods")
    page = web.get("/interviews").text
    assert 'href="/page/hypotheses.md"' in page
    assert "Core hypotheses v0.4" in page
    assert 'href="/page/interview-methods.md"' in page
    assert "Interview methods v0.1" in page
    assert "What these interviews are for:" in page
    assert page.index("Core hypotheses v0.4") < page.index("Interview methods v0.1") < page.index("What these interviews are for:")


def test_a_meeting_opens_on_its_summary_with_the_transcript_folded(web, origin):
    web.get("/dev-login?as=ethan")

    def add(title, day, kind, text, summary=""):
        form = web.get("/meetings/new")
        assert 'name="summary"' in form.text
        made = web.post("/meetings/new", data={"csrf": csrf_of(form.text), "title": title, "date": day, "kind": kind, "text": text, "summary": summary})
        assert made.status_code == 200
        return made

    page = add("Weekly sync", "2026-12-02", "transcript", "Line one.\n\nLine two.", "## Decided\n\nWe interview five principals.").text
    saved = origin_file(origin, "meetings/2026-12-02-weekly-sync.md")
    assert saved.index("## Summary") < saved.index("### Decided") < saved.index("## Transcript")
    fold = page.index('<details class="transcript-fold" id="transcript">')
    assert page.index("We interview five principals.") < fold < page.index("Line one.")
    assert "4 words<span class=\"fold-hint\"> · click to open" in page and "No summary yet" not in page

    # A meeting with only a transcript says so, and still folds it.
    page = add("Old sync", "2026-12-01", "transcript", "Just talk.").text
    assert page.index("No summary yet") < page.index('class="transcript-fold"') < page.index("Just talk.")
    # Notes aren't folded: they are the summary.
    assert "transcript-fold" not in add("Notes", "2026-12-01", "notes", "- We agreed.").text


async def test_the_ai_always_saves_a_summary_with_a_meeting(brain, settings, origin):
    from fastmcp import Client
    from fastmcp.exceptions import ToolError

    from app.mcp_server import build_mcp

    async with Client(build_mcp(settings, brain, store=None)) as client:
        tool = next(t for t in await client.list_tools() if t.name == "add_meeting_notes")
        assert "summary" in tool.input_schema["required"] and "folded" in tool.description
        with pytest.raises(ToolError, match="Write a summary"):
            await client.call_tool("add_meeting_notes", {"title": "Sync", "text": "Hello.", "summary": " "})
        saved = (await client.call_tool("add_meeting_notes", {"title": "Sync", "text": "Hello.", "summary": "We said hello.", "date": "2026-12-02"})).data
        assert "## Summary\n\nWe said hello.\n\n## Transcript\n\nHello." in origin_file(origin, saved["saved"])
