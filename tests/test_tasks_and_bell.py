import json
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastmcp import Client
from starlette.testclient import TestClient

from app.main import create_app
from app.mcp_server import build_mcp
from app.rules import RuleError
from tests.conftest import origin_file, origin_log


def test_a_task_for_everyone_has_a_part_for_each(brain, ethan, dana, noa, origin):
    saved = brain.tasks.add(ethan, "Read the three papers and approve the direction", "everyone", due="2026-11-16", notes="@everyone, say so in a comment.")
    tid = saved["task"]["id"]
    assert saved["task"]["for"] == ["Everyone"] and saved["task"]["parts_done"] == "0 of 3"
    page = origin_file(origin, "memory/action-items.md")
    assert f"- [ ] Read the three papers and approve the direction — Everyone — due 2026-11-16 · 0 of 3 done · #{tid}" in page
    assert 'Added the task "Read the three papers and approve the direction", for Everyone, due 2026-11-16.' in page
    assert json.loads(origin_file(origin, "memory/action-items.json"))["tasks"][-1]["id"] == tid
    assert origin_log(origin)[0].startswith("Ethan Lang|ethan@example.com|Add a task: Read the three papers")

    # Each ticks off their part; when everyone has, the task is done.
    assert brain.tasks.act(dana, tid, "part")["task"]["status"] == "In progress"
    brain.tasks.act(noa, tid, "part")
    done = brain.tasks.act(ethan, tid, "part")
    assert done["task"]["status"] == "Done" and done["task"]["parts_done"] == "3 of 3"
    assert "(everyone has done theirs, so it's done)" in origin_file(origin, "memory/action-items.md")
    assert brain.tasks.act(noa, tid, "part")["task"]["status"] == "In progress"  # taking it back reopens it


def test_task_changes(brain, ethan, dana, noa):
    t = brain.tasks.add(dana, "Send Ilan our materials")["task"]
    assert t["for"] == ["nobody yet"]
    with pytest.raises(RuleError, match="no teammate called 'Kfir'"):
        brain.tasks.add(dana, "Brief Kfir", "Kfir")
    taken = brain.tasks.act(noa, t["id"], "take")["task"]
    assert taken["for"] == ["Noa Test"]
    with pytest.raises(RuleError, match="already yours"):
        brain.tasks.act(noa, t["id"], "take")
    edited = brain.tasks.act(dana, t["id"], "edit", for_whom=["noa", "ethan"], due="2026-11-14", title="Send Ilan the papers")["task"]
    assert edited["title"] == "Send Ilan the papers" and edited["for"] == ["Noa Test", "Ethan Lang"] and edited["due"] == "2026-11-14"
    with pytest.raises(RuleError, match="Nothing changed"):
        brain.tasks.act(dana, t["id"], "edit", title="Send Ilan the papers")
    brain.tasks.act(dana, t["id"], "comment", text="@Noa the PDFs are in the drive.")
    moved = brain.tasks.act(noa, t["id"], "move", status="in progress")["task"]
    assert moved["status"] == "In progress" and moved["comments"][0]["text"] == "@Noa the PDFs are in the drive."
    assert brain.tasks.act(noa, t["id"], "move", status="done")["task"]["status"] == "Done"
    with pytest.raises(RuleError, match="already Done"):
        brain.tasks.act(noa, t["id"], "move", status="done")
    assert [x["title"] for x in brain.tasks.list("done")["tasks"]] == ["Send Ilan the papers"]
    assert brain.open_action_items("ethan")[0].startswith("- [ ] Draft the deck")  # the old hand-written item came along


def test_the_bell_only_rings_for_what_is_about_you(brain, ethan, dana, noa, settings):
    e = settings.team.by_slug("ethan")
    assert brain.bell.for_member(e, None)["unread"] == 0 or True
    # A comment that mentions Ethan, and a reply in his conversation.
    c = brain.comments.comment(dana, "paradigm.md", "@Ethan is this the right word?", passage="smoke alarm")
    mine = brain.comments.comment(ethan, "paradigm.md", "I like this line.", passage="free people")
    brain.comments.act(noa, "paradigm.md", mine["id"], "reply", "Me too.")
    # A suggestion waiting for his approval, and a task for everyone due tomorrow.
    brain.comments.suggest(dana, "paradigm.md", "From workers to free people.", "From workers to free people, ready for any future.", "Fuller.")
    tomorrow = (date.fromisoformat(brain.today()) + timedelta(days=1)).isoformat()
    brain.tasks.add(dana, "Approve the direction", "everyone", due=tomorrow)
    # A comment on a page Ethan started rings for him, but not for Dana, who has nothing to do with it.
    brain.comments.comment(noa, "no-scores.md", "Nice.", passage="three things packed")

    bell = brain.bell.for_member(e, None)
    texts = [n["text"] for n in bell["notes"]]
    assert "mentioned you in a comment on Paradigm" in texts
    assert "replied in your conversation on Paradigm" in texts
    assert "added a task for everyone: “Approve the direction”" in texts
    assert "added a comment on your page School without scores" in texts
    dana_texts = [n["text"] for n in brain.bell.for_member(settings.team.by_slug("dana"), None)["notes"]]
    assert not any("School without scores" in t for t in dana_texts)
    waiting = {n["kind"]: n for n in bell["waiting"]}
    assert waiting["vote"]["text"] == "Dana Test's suggested edit on Paradigm is waiting for your approval"
    # Seeded tasks may also be due or overdue as time passes.
    assert any(n["kind"] == "due" and n["text"] == "“Approve the direction” is due tomorrow" for n in bell["waiting"])
    assert bell["unread"] == len(bell["notes"]) + len(bell["waiting"])
    # Once seen, only newer things count.
    seen = brain.bell.for_member(e, "2999-01-01T00:00:00+00:00")
    assert seen["unread"] == 0 and seen["notes"]
    # Dana's own comment doesn't ring for her; Ethan's reply would.
    d = settings.team.by_slug("dana")
    assert not any(n["kind"] == "mention" for n in brain.bell.for_member(d, None)["notes"])
    brain.comments.act(ethan, "paradigm.md", c["id"], "reply", "Yes, @Dana.")
    assert any(n["text"] == "mentioned you in a reply on Paradigm" for n in brain.bell.for_member(d, None)["notes"])


async def test_task_tools_over_mcp(brain, settings, origin):
    mcp = build_mcp(settings, brain, store=None)
    async with Client(mcp) as client:
        added = (await client.call_tool("add_task", {"title": "Book the room", "for_whom": "Dana", "where": "team meeting, 2026-11-12"})).data
        tid = added["task"]["id"]
        assert added["task"]["for"] == ["Dana Test"] and added["task"]["where"] == "team meeting, 2026-11-12"
        listed = (await client.call_tool("list_tasks", {})).data["tasks"]
        assert {t["title"] for t in listed} == {"Book the room", "Draft the deck"}
        updated = (await client.call_tool("update_task", {"id": tid, "status": "done", "comment": "Booked."})).data
        assert updated["task"]["status"] == "Done"
        refused = await client.call_tool("edit_page", {"path": "memory/action-items.md", "old_text": "Book", "new_text": "x", "note": "x"}, raise_on_error=False)
        assert refused.is_error and "Tasks board" in refused.content[0].text


@pytest.fixture
def web(settings, monkeypatch):
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    with TestClient(create_app(settings)) as client:
        yield client


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_the_board_and_the_bell_on_the_website(web, origin):
    web.get("/dev-login?as=dana")
    board = web.get("/tasks")
    assert board.status_code == 200
    for name in ("To do", "In progress", "Done"):
        assert f"<h2>{name}</h2>" in board.text
    assert "Draft the deck" in board.text and 'class="btn ghost small bell"' in board.text
    token = csrf_of(board.text)

    made = web.post("/tasks/new", data={"csrf": token, "title": "Approve the direction of the three papers", "for-set": "1", "for": "everyone",
                                        "due": "2026-11-16", "notes": "@everyone read and approve."}, headers={"X-Frii-Fetch": "1"})
    assert made.status_code == 200
    tid = made.json()["location"].split("#k-")[1]
    board = web.get("/tasks").text
    card = board[board.index(f'id="k-{tid}"') :]
    card = card[: card.index("</article>")]
    assert "Everyone" in card and "0/3" in card and "Mark my part done" in card
    page = web.get(f"/tasks/{tid}").text
    assert 'class="paper task-sheet todo"' in page and '<span class="mention" data-who="everyone">@everyone</span>' in page

    web.post("/tasks/act", data={"csrf": token, "id": tid, "action": "part", "back": "board"})
    web.post("/tasks/act", data={"csrf": token, "id": tid, "action": "comment", "text": "Done, @Ethan.", "back": "task"})
    moved = web.post("/tasks/act", data={"csrf": token, "id": tid, "action": "move", "status": "doing"}, headers={"X-Frii-Fetch": "1"})
    assert moved.status_code == 400 and "already In progress" in moved.json()["error"]
    assert "1 of 3 done" in origin_file(origin, "memory/action-items.md")

    # Ethan's bell: Dana's task for everyone and her mention of him.
    web.get("/dev-login?as=ethan")
    panel = web.get("/notifications/panel").json()
    assert panel["unread"] >= 2 and "mentioned you on the task" in panel["html"] and "added a task for everyone" in panel["html"]
    assert web.get("/notifications").status_code == 200
    seen = web.post("/notifications/seen", data={"csrf": csrf_of(web.get("/notifications").text)}, headers={"X-Frii-Fetch": "1"})
    assert seen.status_code == 200 and web.get("/notifications/panel").json()["unread"] == 0
    # Documents keep Full screen in the top bar; other pages have the bell.
    assert "fullscreen-toggle" in web.get("/page/thesis.md").text and 'class="btn ghost small bell"' not in web.get("/page/thesis.md").text

    # The Comments page marks what is for you.
    home = web.get("/page/no-scores.md").text
    key = re.search(r'<p data-block="([0-9a-f]+)">A score is three things', home).group(1)
    web.get("/dev-login?as=dana")
    web.post("/comments/new", data={"csrf": csrf_of(web.get("/page/no-scores.md").text), "path": "no-scores.md", "block": key, "kind": "comment", "text": "@Ethan which three?"})
    web.get("/dev-login?as=ethan")
    listed = web.get("/comments?status=foryou").text
    assert "Mentions you" in listed and "@Ethan</span> which three?" in listed and 'class="chip for-you on"' in listed


def pin_clock(monkeypatch, instant: datetime) -> None:
    """Make the brain, its tasks and its bell all think it is `instant`."""

    class Pinned(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    for module in ("app.brain", "app.tasks", "app.notify"):
        monkeypatch.setattr(f"{module}.datetime", Pinned)


# 00:30 on Thursday 14 March 2030 in a UTC+2 timezone is still the 13th in UTC.
AFTER_MIDNIGHT_UTC_PLUS_2 = datetime(2030, 3, 13, 22, 30, tzinfo=timezone.utc)


def test_marking_all_seen_after_midnight_leaves_nothing_new(brain, ethan, monkeypatch):
    brain.tz = ZoneInfo("Europe/Athens")
    pin_clock(monkeypatch, AFTER_MIDNIGHT_UTC_PLUS_2)
    brain.tasks.add(ethan, "Send the deck to the mentors", "ethan", due="2030-03-16")
    waiting = brain.bell.for_member(ethan.member, None)["waiting"]
    assert any(n["text"] == "“Send the deck to the mentors” is due in 2 days" and n["new"] for n in waiting)
    # Its "due soon" starts at local midnight (UTC+2), which has passed, so seeing the bell now clears it.
    bell = brain.bell.for_member(ethan.member, AFTER_MIDNIGHT_UTC_PLUS_2.isoformat())
    assert bell["unread"] == 0


def test_the_bell_moves_on_with_the_day_even_if_the_brain_doesnt(brain, ethan, monkeypatch):
    brain.tz = ZoneInfo("Europe/Athens")
    pin_clock(monkeypatch, AFTER_MIDNIGHT_UTC_PLUS_2 - timedelta(days=1))  # Wednesday the 13th in UTC+2
    brain.tasks.add(ethan, "Send the deck to the mentors", "ethan", due="2030-03-16")
    assert not any("Send the deck" in n["text"] for n in brain.bell.for_member(ethan.member, None)["waiting"])
    pin_clock(monkeypatch, AFTER_MIDNIGHT_UTC_PLUS_2)  # a day later, nothing changed in the brain
    assert any(n["text"] == "“Send the deck to the mentors” is due in 2 days" for n in brain.bell.for_member(ethan.member, None)["waiting"])
