import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp import Client
from starlette.testclient import TestClient

from app.comments import comments_path, diff_html, place, render_change
from app.main import create_app
from app.mcp_server import build_mcp
from app.reading import (
    THREAD_MARK_RE,
    Block,
    block_key,
    new_markdown,
    page_blocks,
    render_blocks,
)
from app.rules import RuleError
from tests.conftest import origin_file, origin_log

MD = new_markdown()


def test_blocks_get_keys_and_comment_markers():
    html, toc, _, blocks = render_blocks(
        MD, "## Why now\n\nThe system fails.\n\n- One pace\n- One test\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n> A quote\n"
    )
    assert [b.kind for b in blocks] == ["heading", "paragraph", "item", "item", "table", "quote"]
    assert blocks[1].source == "The system fails." and blocks[2].source == "- One pace"
    assert blocks[1].key == block_key("The   system\nfails.")  # spacing doesn't change the key
    assert f'<p data-block="{blocks[1].key}">The system fails.</p>' in html
    assert f'<h2 id="why-now" data-block="{blocks[0].key}">' in html and toc[0]["id"] == "why-now"
    # A list item's comments go inside the item; a table's key moves to its scrolling frame.
    assert re.search(rf'<li data-block="{blocks[2].key}">One pace<!--frii-thread:{blocks[2].key}-->\s*</li>', html)
    assert f'<div class="table-wrap" data-block="{blocks[4].key}"><table>' in html
    assert len(THREAD_MARK_RE.findall(html)) == 6
    # Two identical passages get different keys.
    _, _, _, twins = render_blocks(MD, "Same.\n\nSame.\n")
    assert twins[0].key != twins[1].key and twins[1].key.endswith("-2")


def test_page_blocks_cover_the_lead_and_skip_the_title_and_status_note():
    text = "# Title\n\n*4 Nov 2026. A status note.*\n\n<!-- .dek -->\nThe lead.\n\n## Part\n\nBody text.\n"
    sources = [b.source for b in page_blocks(MD, text)]
    assert sources == ["The lead.", "## Part", "Body text."]


def test_diff_marks_removed_and_added_words():
    html = str(diff_html("One pace for everyone.", "One pace for no one."))
    assert html == "One pace for <del>everyone</del><ins>no one</ins>."
    assert "&lt;b&gt;" in str(diff_html("x", "<b>"))


def test_threads_follow_their_passage():
    blocks = [Block("aaaa1111", "School is tedious because it was built for tedious work.", "paragraph")]
    threads = [
        {"id": "1", "status": "open", "anchor": "aaaa1111", "quote": "x"},
        {"id": "2", "status": "open", "anchor": "gone", "quote": "School is tedious because it was made for tedious work."},
        {"id": "3", "status": "open", "anchor": "gone", "quote": "Something else entirely, about budgets and buses."},
    ]
    placed, loose = place(threads, blocks)
    assert [t["id"] for t in placed["aaaa1111"]] == ["1", "2"]
    assert placed["aaaa1111"][1]["moved"] is True and [t["id"] for t in loose] == ["3"]


def test_comment_and_suggest_from_an_ai(brain, ethan, dana, origin):
    saved = brain.comments.comment(dana, "no-scores.md", "Three things? I count two.", passage="three things packed")
    assert saved["kind"] == "comment" and saved["status"] == "open"
    data = json.loads(origin_file(origin, "discussion/no-scores.comments.json"))
    thread = data["threads"][0]
    assert data["page"] == "no-scores.md" and thread["by"] == "Dana Test" and thread["via"] == "ChatGPT"
    assert thread["quote"] == "A score is three things packed into one number." and thread["passage"] == "three things packed"
    assert origin_log(origin)[0] == "Dana Test|dana@example.com|Comment on no-scores.md"

    with pytest.raises(RuleError, match="isn't in the page"):
        brain.comments.comment(dana, "no-scores.md", "x", passage="not there")
    with pytest.raises(RuleError, match="Memory pages"):
        brain.comments.suggest(dana, "memory/team.md", "Intro line.", "Hi.", "why")
    with pytest.raises(RuleError, match="Nobody can change BRAIN.md"):
        brain.comments.suggest(dana, "BRAIN.md", "Never reverse", "Always", "why")
    with pytest.raises(RuleError, match="reason is empty"):
        brain.comments.suggest(dana, "paradigm.md", "smoke alarm", "fire alarm", "")

    s = brain.comments.suggest(
        dana, "paradigm.md", "PISA is a smoke alarm.", "PISA is only a smoke alarm.", "Stronger.",
        based_on="memory/team.md",
    )
    assert "paradigm.md" in origin_file(origin, "discussion/paradigm.comments.json")
    assert origin_file(origin, "paradigm.md").count("only a smoke alarm") == 0  # nothing changes yet

    # The team weighs in, then someone accepts it: the page and the thread change in one signed commit.
    assert brain.comments.act(ethan, "paradigm.md", s["id"], "agree")["your_vote"] == "agree"
    assert brain.comments.act(ethan, "paradigm.md", s["id"], "agree")["your_vote"] is None  # pressing again takes it back
    brain.comments.act(ethan, "paradigm.md", s["id"], "agree")
    brain.comments.act(ethan, "paradigm.md", s["id"], "reply", "Yes, but keep it short.")
    # One approval isn't enough. The admin can force it, but has to say so.
    with pytest.raises(RuleError, match="1 of the 3 approvals.*force"):
        brain.comments.act(ethan, "paradigm.md", s["id"], "accept")
    done = brain.comments.act(ethan, "paradigm.md", s["id"], "accept", force=True)
    assert done["status"] == "accepted" and done["changed"] == "paradigm.md" and done["forced"] is True
    assert "PISA is only a smoke alarm." in origin_file(origin, "paradigm.md")
    assert origin_log(origin)[0] == "Ethan Lang|ethan@example.com|Force-accept a suggestion on paradigm.md"
    listed = brain.comments.list("paradigm.md", "closed")["comments"][0]
    assert listed["status"] == "accepted" and listed["agree"] == ["Ethan Lang"] and listed["based_on"] == "memory/team.md"
    assert [a["type"] for a in listed["activity"]] == ["reply", "accept"]
    with pytest.raises(RuleError, match="already accepted"):
        brain.comments.act(ethan, "paradigm.md", s["id"], "decline")
    with pytest.raises(RuleError, match="already in the page"):
        brain.comments.act(ethan, "paradigm.md", s["id"], "reopen")


def test_three_approvals_or_the_admin(brain, ethan, dana, noa, origin):
    page = "paradigm.md"
    # Dana's AI suggested it on its own, so it waits for her approval like everyone else's.
    s = brain.comments.suggest(dana, page, "PISA is a smoke alarm.", "PISA is only a smoke alarm.", "Stronger.")
    assert brain.comments.list(page)["comments"][0]["approvals"] == "0 of 3 needed"
    assert brain.comments.act(dana, page, s["id"], "agree")["approvals"] == "1 of 3"
    brain.comments.act(noa, page, s["id"], "agree")
    with pytest.raises(RuleError, match="with 3 approvals, or when Ethan Lang force-accepts it. This one has 2"):
        brain.comments.act(dana, page, s["id"], "accept")
    with pytest.raises(RuleError, match="Ethan Lang"):
        brain.comments.act(dana, page, s["id"], "accept", force=True)  # only the admin can force

    # Revising the wording starts the approvals over: people agreed to the old wording. Noa wrote the
    # new wording on the website, so it counts as her approval.
    revised = brain.comments.act(noa, page, s["id"], "revise", "Softer.", new_text="PISA is just a smoke alarm.")
    assert revised["approvals"] == "1 of 3" and revised["note"].endswith("approvals of Dana Test were cleared.")
    with pytest.raises(RuleError, match="already counts as your approval"):
        brain.comments.act(noa, page, s["id"], "agree")
    for who in (dana, ethan):
        brain.comments.act(who, page, s["id"], "agree")
    with pytest.raises(RuleError, match="revise it"):
        brain.comments.act(dana, page, s["id"], "accept", new_text="PISA is merely a smoke alarm.")
    done = brain.comments.act(dana, page, s["id"], "accept")
    assert done["status"] == "accepted" and "forced" not in done
    assert "PISA is just a smoke alarm." in origin_file(origin, page)
    assert origin_log(origin)[0] == "Dana Test|dana@example.com|Accept a suggestion on paradigm.md"
    events = json.loads(origin_file(origin, comments_path(page)))["threads"][0]["events"]
    assert [e["type"] for e in events] == ["revise", "accept"] and events[0]["was"] == "PISA is only a smoke alarm."
    assert events[1]["approvals"] == 3 and events[1]["forced"] is False


def test_your_own_suggestion_counts_as_your_approval(brain, ethan, dana, noa, settings):
    page = "paradigm.md"
    mine = brain.comments.suggest(noa, page, "PISA is a smoke alarm.", "PISA is a loud smoke alarm.", "Louder.")  # on the website
    asked = brain.comments.suggest(dana, page, "From workers", "From workers only", "Dana asked for it.", approve=True)
    own_idea = brain.comments.suggest(dana, page, "free people.", "free people!", "The AI thought so.")
    listed = {c["id"]: c for c in brain.comments.list(page)["comments"]}
    assert listed[mine["id"]]["agree"] == ["Noa Test"] and listed[asked["id"]]["agree"] == ["Dana Test"]
    assert listed[own_idea["id"]]["agree"] == []
    with pytest.raises(RuleError, match="already counts as your approval"):
        brain.comments.act(noa, page, mine["id"], "disagree")
    # The website hides the thumbs on your own suggestion, and on your own comment.
    thread = next(t for t in brain.comments.threads(page) if t["id"] == mine["id"])
    noa_view = brain.comments.view(page, thread, brain.repo.read(page), settings.team.by_slug("noa"))
    ethan_view = brain.comments.view(page, thread, brain.repo.read(page), settings.team.by_slug("ethan"))
    assert noa_view["own"] and not noa_view["can_vote"] and ethan_view["can_vote"]
    assert ethan_view["waiting"] == ["Ethan Lang", "Dana Test"]


def test_changes_are_drawn_with_the_page_formatting():
    md = new_markdown()
    change = render_change(md, "**One pace for everyone.** Strong students wait.", "**One pace for all.** Strong students wait.")
    assert change["tag"] == "p" and str(change["marked"]) == "<strong>One pace for <del>everyone</del><ins>all</ins>.</strong> Strong students wait."
    assert str(change["applied"]) == "<strong>One pace for all.</strong> Strong students wait."
    item = render_change(md, "- School was built for [tedious](x.md) work.", "- School was built for [boring](x.md) work.")
    assert item["tag"] == "div" and '<a href="x.md"><del>tedious</del><ins>boring</ins></a>' in str(item["marked"])
    heading = render_change(md, "## Why now", "## Why now, and why us")
    assert heading["tag"] == "h2" and str(heading["marked"]) == "Why now<ins>, and why us</ins>"
    gone = render_change(md, "Remove me.", "")
    assert gone["removal"] and str(gone["marked"]) == "<del>Remove me.</del>" and str(gone["applied"]) == ""
    added = render_change(md, "Para one.", "Para one.\n\nA new paragraph.")
    assert added["tag"] == "div" and "<p><ins>A new paragraph.</ins></p>" in str(added["marked"])


def test_accept_with_edits_removal_and_stale_suggestions(brain, ethan, dana, origin):
    page = "no-scores.md"
    edit = brain.comments.suggest(dana, page, "A score is three things packed into one number.", "A score is two things.", "Shorter.")
    brain.comments.act(ethan, page, edit["id"], "accept", "Kept the number.", new_text="A score is three things in one number.", force=True)
    assert "A score is three things in one number." in origin_file(origin, page)
    thread = json.loads(origin_file(origin, comments_path(page)))["threads"][0]
    assert thread["applied"] == "A score is three things in one number." and thread["events"][0]["edited"] is True

    # Removing a passage leaves no gap of blank lines.
    gone = brain.comments.suggest(dana, page, "A score is three things in one number.", "", "Drop it.")
    brain.comments.act(ethan, page, gone["id"], "accept", force=True)
    assert origin_file(origin, page).endswith("## What a score really is\n")

    # A suggestion whose passage has changed can't be applied, only declined.
    stale = brain.comments.suggest(dana, "thesis.md", "the best in the world", "the best in the world, by our own measure", "Clearer.")
    rev = brain.fetch("thesis.md")["metadata"]["revision"]
    brain.edit(ethan, "thesis.md", "the best in the world", "a world leader", "Reword", rev)
    with pytest.raises(RuleError, match="passage changed"):
        brain.comments.act(ethan, "thesis.md", stale["id"], "accept", force=True)
    assert brain.comments.act(ethan, "thesis.md", stale["id"], "decline", "Overtaken.")["status"] == "declined"
    assert brain.comments.act(ethan, "thesis.md", stale["id"], "reopen")["status"] == "open"

    # Only a folder's owner can accept a suggestion on a page in their folder.
    mine = brain.comments.suggest(dana, "people/ethan/README.md", "Notes.", "My notes.", "Friendlier.")
    with pytest.raises(RuleError, match="Only Ethan Lang"):
        brain.comments.act(dana, "people/ethan/README.md", mine["id"], "accept")
    assert brain.comments.act(ethan, "people/ethan/README.md", mine["id"], "accept", force=True)["status"] == "accepted"

    c = brain.comments.comment(dana, "thesis.md", "Nice line.", passage="בני חורין")
    with pytest.raises(RuleError, match="Only suggestions"):
        brain.comments.act(ethan, "thesis.md", c["id"], "accept")
    assert brain.comments.act(ethan, "thesis.md", c["id"], "resolve")["status"] == "resolved"
    with pytest.raises(RuleError, match="no comment"):
        brain.comments.act(ethan, "thesis.md", "nope", "reply", "x")


def test_writers_edit_and_remove_their_own_words(brain, ethan, dana, noa, ilan, origin):
    page = "no-scores.md"
    c = brain.comments.comment(dana, page, "Three things? I count two.", passage="three things packed")
    brain.comments.act(noa, page, c["id"], "reply", "The number, the rank and the verdict.")
    brain.comments.act(dana, page, c["id"], "reply", "Ah, I see.")
    activity = brain.comments.list(page)["comments"][0]["activity"]
    noas, danas = activity[0]["reply_id"], activity[1]["reply_id"]

    # Only the writer edits or removes, and an edit shows as edited.
    with pytest.raises(RuleError, match="Only Dana Test can edit or remove this comment"):
        brain.comments.act(noa, page, c["id"], "edit", "Hijacked.")
    with pytest.raises(RuleError, match="Only Noa Test can edit or remove their reply"):
        brain.comments.act(dana, page, c["id"], "delete", reply=noas)
    edited = brain.comments.act(dana, page, c["id"], "edit", "Three things? I count three now.")
    assert edited["done"] == "Edited your comment."
    assert origin_log(origin)[0] == "Dana Test|dana@example.com|Edit a comment on no-scores.md"
    with pytest.raises(RuleError, match="already says"):
        brain.comments.act(dana, page, c["id"], "edit", "Three things? I count three now.")
    with pytest.raises(RuleError, match="The comment is empty"):
        brain.comments.act(dana, page, c["id"], "edit", "  ")
    brain.comments.act(noa, page, c["id"], "edit", "The number, the rank, the verdict.", reply=noas)
    listed = brain.comments.list(page)["comments"][0]
    assert listed["text"] == "Three things? I count three now." and listed["edited"]
    assert listed["activity"][0]["text"] == "The number, the rank, the verdict." and listed["activity"][0]["edited"]

    # A comment someone else replied to stays, so their words stay too.
    with pytest.raises(RuleError, match="Noa Test replied to it, so it stays"):
        brain.comments.act(dana, page, c["id"], "delete")
    brain.comments.act(noa, page, c["id"], "delete", reply=noas)
    assert origin_log(origin)[0] == "Noa Test|noa@example.com|Remove a reply on no-scores.md"
    with pytest.raises(RuleError, match="isn't on this comment any more"):
        brain.comments.act(noa, page, c["id"], "edit", "Back.", reply=noas)
    # Only Dana's own reply is left, so she can remove the whole comment.
    assert [e["reply_id"] for e in brain.comments.list(page)["comments"][0]["activity"]] == [danas]
    gone = brain.comments.act(dana, page, c["id"], "delete")
    assert gone["removed"] is True and gone["url"].endswith("/page/no-scores.md")
    assert origin_log(origin)[0] == "Dana Test|dana@example.com|Remove a comment on no-scores.md"
    assert json.loads(origin_file(origin, comments_path(page)))["threads"] == []

    # An accepted suggestion stays on record; its reason can still be edited.
    s = brain.comments.suggest(ethan, page, "A score is three things packed into one number.", "A score is three things in one number.", "Shorter.")
    brain.comments.act(ethan, page, s["id"], "accept", force=True)
    with pytest.raises(RuleError, match="stays on record"):
        brain.comments.act(ethan, page, s["id"], "delete")
    brain.comments.act(ethan, page, s["id"], "edit", "")  # a suggestion's reason may be empty
    assert origin_log(origin)[0] == "Ethan Lang|ethan@example.com|Edit a suggestion on no-scores.md"

    # A mentor edits and removes their own comments on main papers too.
    mentor_page = "strategy.md"
    m = brain.comments.comment(ilan, mentor_page, "Have you asked users?", passage="clear trade-offs")
    brain.comments.act(ilan, mentor_page, m["id"], "edit", "Have you asked users yet?")
    brain.comments.act(ilan, mentor_page, m["id"], "delete")
    assert len(brain.comments.threads(mentor_page)) == 0


def test_an_older_reply_is_found_by_its_time(brain, dana, noa, origin):
    page = "no-scores.md"
    c = brain.comments.comment(dana, page, "Which three?", passage="three things packed")
    brain.comments.act(noa, page, c["id"], "reply", "The number, the rank and the verdict.")
    # Replies written before replies had ids are named by their time.
    path = comments_path(page)
    data = json.loads(brain.repo.read(path))
    reply = data["threads"][0]["events"][0]
    del reply["id"]
    brain.repo.apply({path: json.dumps(data)}, author=noa.member, message="Old reply", expected=None)
    assert brain.comments.list(page)["comments"][0]["activity"][0]["reply_id"] == reply["at"]
    brain.comments.act(noa, page, c["id"], "edit", "Number, rank, verdict.", reply=reply["at"])
    assert brain.comments.threads(page)[0]["events"][0]["text"] == "Number, rank, verdict."


def test_briefing_and_fetch_mention_comments(brain, ethan, dana):
    brain.comments.comment(dana, "thesis.md", "Is 'best' the right word?", passage="the best in the world")
    report = brain.briefing(ethan.member, None)
    assert report["open_comments_total"] == 1 and report["open_comments"][0]["by"] == "Dana Test"
    head = brain.repo.head()
    brain.comments.suggest(dana, "thesis.md", "the best in the world", "the best in the world for children", "Who it's for.")
    assert brain.briefing(ethan.member, head)["replies_to_your_pages"][0]["page"] == "thesis.md"
    meta = brain.fetch("thesis.md")["metadata"]
    assert meta["open_comments"] == 2 and "list_comments" in meta["comments_note"]
    assert brain.stats()["open_comments"] == 2
    hint = brain.add_meeting(ethan, "Sync", "Hello")["next"]
    assert "add_task" in hint and "update_task" in hint and "suggest_edit" in hint


async def test_comment_tools_over_mcp(brain, settings, origin):
    mcp = build_mcp(settings, brain, store=None)
    async with Client(mcp) as client:
        made = (
            await client.call_tool(
                "suggest_edit",
                {"path": "paradigm.md", "old_text": "From workers to free people.", "new_text": "From workers to free people (בני חורין).",
                 "reason": "We said it in Hebrew at the meeting."},
            )
        ).data
        listed = (await client.call_tool("list_comments", {})).data["comments"]
        assert listed[0]["id"] == made["id"] and listed[0]["kind"] == "suggestion" and listed[0]["by"] == "Ethan Lang (dev)"
        said = (await client.call_tool("comment", {"path": "paradigm.md", "passage": "smoke alarm", "text": "Love this."})).data
        assert said["kind"] == "comment"
        unforced = await client.call_tool("review_comment", {"path": "paradigm.md", "id": made["id"], "action": "accept"}, raise_on_error=False)
        assert unforced.is_error and "0 of the 3 approvals" in unforced.content[0].text
        accepted = (await client.call_tool("review_comment", {"path": "paradigm.md", "id": made["id"], "action": "accept", "force": True})).data
        assert accepted["status"] == "accepted" and "בני חורין" in origin_file(origin, "paradigm.md")
        refused = await client.call_tool("review_comment", {"path": "paradigm.md", "id": said["id"], "action": "accept"}, raise_on_error=False)
        assert refused.is_error and "Only suggestions" in refused.content[0].text


@pytest.fixture
def web(settings, monkeypatch):
    monkeypatch.setattr("app.main.load_settings", lambda: settings)
    with TestClient(create_app(settings)) as client:
        yield client


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_comments_on_the_website(web, origin):
    web.get("/dev-login?as=dana")
    page = web.get("/page/no-scores.md").text
    key = re.search(r'<p data-block="([0-9a-f]+)">A score is three things', page).group(1)
    assert 'id="comment-composer"' in page and 'class="comment-add"' in page and "Suggest a change" in page
    sources = json.loads(re.search(r'<script type="application/json" id="block-sources">(.*?)</script>', page, re.DOTALL).group(1))
    assert sources[key] == {"text": "A score is three things packed into one number.", "exact": True}
    token = csrf_of(page)

    # A comment on a paragraph shows right under it.
    saved = web.post("/comments/new", data={"csrf": token, "path": "no-scores.md", "block": key, "kind": "comment", "text": "Which three?"}, follow_redirects=False)
    assert saved.status_code == 303 and re.fullmatch(r"/page/no-scores.md#t-[0-9a-f]{6}", saved.headers["location"])
    page = web.get("/page/no-scores.md").text
    after = page[page.index(f'data-block="{key}"') :]
    assert after.index("Which three?") < after.index("</article>") and '<div class="threads" data-open="1">' in after
    assert "1 open comment" in page

    # Replies fold into a conversation behind "1 reply"; after replying you're back in it.
    first = re.search(r'id="t-([0-9a-f]{6})"', page).group(1)
    replied = web.post("/comments/act", data={"csrf": token, "path": "no-scores.md", "id": first, "back": "page",
                                               "action": "reply", "text": "The number, the rank and the verdict."}, follow_redirects=False)
    assert replied.headers["location"] == f"/page/no-scores.md#r-{first}"
    page = web.get("/page/no-scores.md").text
    convo = page[page.index(f'<details class="t-convo" data-thread="{first}">') :]
    assert "1 reply</summary>" in convo[:600] and convo.index("Which three?") < convo.index("The number, the rank and the verdict.")

    # A suggestion from the website: the paragraph as it should read.
    web.post("/comments/new", data={"csrf": token, "path": "no-scores.md", "block": key, "kind": "suggestion",
                                     "new_text": "A score is three things in one number.", "text": ""})
    thread = json.loads(origin_file(origin, "discussion/no-scores.comments.json"))["threads"][1]
    assert thread["kind"] == "suggestion" and thread["via"] == "the website"
    page = web.get("/page/no-scores.md").text
    assert "<del>packed into</del><ins>in</ins>" in page

    listed = web.get("/comments?status=open").text
    assert "Which three?" in listed and "A score is three things packed into one number." in listed
    assert '<span>Comments</span>' not in listed  # not in the side menu: the bell has the way there
    panel = web.get("/notifications/panel").json()["html"]
    assert 'class="btn small bell-comments" href="/comments"' in panel and "See all" not in panel
    assert 'class="chip for-you on"' in web.get("/comments").text  # it opens on what's for you
    assert 'class="chip on" href="/comments?page=no-scores.md&amp;status=open"' in web.get("/comments?page=no-scores.md").text

    # The change shows in the text itself, marked. Its note has a switch to read that passage as it is,
    # marked or changed, and clicking the note takes you to the passage.
    page = web.get("/page/no-scores.md").text
    assert f'<p data-block="{key}" class="has-alt" data-show="marked">' in page
    assert f'<p class="b-alt b-marked" data-for="{key}">A score is three things <del>packed into</del><ins>in</ins> one number.</p>' in page
    assert f'<p class="b-alt b-applied" data-for="{key}">A score is three things in one number.</p>' in page
    note = page[page.index(f'id="t-{thread["id"]}"') :]
    note = note[: note.index("</article>")]
    assert f'data-goto="{key}"' in note and f'data-show="original" data-for="{key}"' in note
    assert f'data-show="applied" data-for="{key}"' in note and "view-switch" not in page
    assert note.count('<span class="t-show-hint">') == 3
    # A document's top bar has Full screen instead of Add a meeting; other pages keep Add a meeting.
    assert 'class="btn small fullscreen-toggle"' in page and 'href="/meetings/new"' not in page
    bar = page[page.index('<div class="actions">') :]
    assert bar.index("comments-toggle") < bar.index("fullscreen-toggle") < bar.index("</header>")  # side by side
    # Text size for full screen comes first: smaller, back to the default (120%), bigger.
    assert bar.index('class="zoom-tools"') < bar.index("comments-toggle")
    assert bar.index('data-zoom="-1"') < bar.index('data-zoom="0"') < bar.index('data-zoom="1"')
    assert 'title="Back to 120% (0)">120%<' in bar
    assert 'class="comment-hint"' in page and "comments-toggle" not in page[page.index('class="comment-hint"') :]
    assert 'href="/meetings/new"' in web.get("/meetings").text
    # Every comment next to its passage points at it, so clicking the note highlights the passage.
    assert re.search(r'id="t-[0-9a-f]{6}" data-goto="' + key + '"', page)

    # The page's script sends forms itself, so the page (and full screen) stays open: the brain answers
    # with where to go next, or with the error.
    fetched = web.post("/comments/act", data={"csrf": token, "path": "no-scores.md", "id": thread["id"], "back": "page",
                                               "action": "reply", "text": "Shorter is better."}, headers={"X-Frii-Fetch": "1"})
    assert fetched.status_code == 200 and fetched.json() == {"location": f"/page/no-scores.md#r-{thread['id']}"}
    oops = web.post("/comments/act", data={"csrf": token, "path": "no-scores.md", "id": "nope", "action": "agree"},
                    headers={"X-Frii-Fetch": "1"})
    assert oops.status_code == 400 and "no comment" in oops.json()["error"]
    assert "connect-src 'self'" in web.get("/page/no-scores.md").headers["content-security-policy"]

    # Dana wrote it, so it already counts as her approval: no thumbs for her on it.
    act = {"csrf": token, "path": "no-scores.md", "id": thread["id"], "back": "comments"}
    listed = web.get("/comments?status=open").text
    mine = listed[listed.index(f'id="t-{thread["id"]}"') :]
    mine = mine[: mine.index("</article>")]
    # Her approval counts (1 of 3), but she isn't shown her own name or any thumbs on it.
    assert "1 of 3 approvals" in mine and 'value="agree"' not in mine and "t-vote yes" not in mine
    assert f'data-href="/page/no-scores.md#t-{thread["id"]}"' in listed  # opens it in its page
    voted = web.post("/comments/act", data={**act, "action": "agree"}, follow_redirects=False)
    assert voted.status_code == 400 and "already counts as your approval" in voted.text
    assert 'value="accept"' not in listed and "Force accept" not in listed  # Dana isn't the admin
    assert "goes into the page with 3 approvals, or when Ethan Lang force-accepts it" in listed
    refused = web.post("/comments/act", data={**act, "action": "accept"})
    assert refused.status_code == 400 and "This one has 1" in refused.text
    web.get("/dev-login?as=ethan")
    ethan_sees = web.get("/comments?status=open").text
    assert "Force accept" in ethan_sees  # the admin may force it
    assert '<span class="t-vote yes"><svg' in ethan_sees and "Dana</span>" in ethan_sees  # others' approvals show
    voted = web.post("/comments/act", data={**act, "csrf": csrf_of(web.get("/comments").text), "action": "agree"}, follow_redirects=False)
    assert voted.headers["location"] == f"/comments?page=no-scores.md#t-{thread['id']}"
    assert 'aria-pressed="true"' in web.get("/comments?status=open").text
    web.get("/dev-login?as=noa")
    token = csrf_of(web.get("/comments").text)
    act["csrf"] = token
    web.post("/comments/act", data={**act, "action": "agree"})
    ready = web.get("/comments?status=open").text
    assert "3 of 3 approvals" in ready and '<button class="chip go" name="action" value="accept"' in ready
    web.post("/comments/act", data={**act, "action": "accept"})
    assert "A score is three things in one number." in origin_file(origin, "no-scores.md")
    assert "Accepted" in web.get("/comments?status=closed").text
    assert web.post("/comments/act", data={**act, "csrf": "wrong", "action": "reopen"}).status_code == 400

    stale = web.post("/comments/new", data={"csrf": token, "path": "no-scores.md", "block": key, "kind": "comment", "text": "Late"})
    assert stale.status_code == 400 and "changed since you opened the page" in stale.text and "Late" in stale.text
    assert web.get("/page/discussion/no-scores.comments.json", follow_redirects=False).headers["location"] == "/comments?page=no-scores.md"


def test_edit_and_remove_your_own_on_the_website(web, origin):
    web.get("/dev-login?as=dana")
    page = web.get("/page/no-scores.md").text
    key = re.search(r'<p data-block="([0-9a-f]+)">A score is three things', page).group(1)
    token = csrf_of(page)
    web.post("/comments/new", data={"csrf": token, "path": "no-scores.md", "block": key, "kind": "comment", "text": "Which three?"})
    tid = json.loads(origin_file(origin, comments_path("no-scores.md")))["threads"][0]["id"]
    act = {"csrf": token, "path": "no-scores.md", "id": tid, "back": "page"}

    # The writer has Edit and Remove on the card and on their words in the conversation.
    page = web.get("/page/no-scores.md").text
    card = page[page.index(f'id="t-{tid}"') :]
    card = card[: card.index("</article>")]
    assert card.count('<div class="t-own">') == 2 and card.count('name="action" value="delete"') == 2
    assert '<textarea name="text" dir="auto" required aria-label="Your comment">Which three?</textarea>' in card

    edited = web.post("/comments/act", data={**act, "action": "edit", "text": "Which three, exactly?"}, follow_redirects=False)
    assert edited.headers["location"] == f"/page/no-scores.md#t-{tid}"
    page = web.get("/page/no-scores.md").text
    assert "Which three, exactly?" in page and '<span class="t-edited"' in page
    # A change made in the conversation opens the conversation again.
    web.post("/comments/act", data={**act, "action": "reply", "text": "Or two?"})
    rid = json.loads(origin_file(origin, comments_path("no-scores.md")))["threads"][0]["events"][0]["id"]
    again = web.post("/comments/act", data={**act, "action": "edit", "reply": rid, "convo": "1", "text": "Or just two?"}, follow_redirects=False)
    assert again.headers["location"] == f"/page/no-scores.md#r-{tid}"

    # Someone else sees no Edit or Remove on Dana's words, only on their own reply.
    web.get("/dev-login?as=noa")
    page = web.get("/page/no-scores.md").text
    token = csrf_of(page)
    assert '<div class="t-own">' not in page
    web.post("/comments/act", data={**act, "csrf": token, "action": "reply", "text": "The number, the rank, the verdict."})
    page = web.get("/page/no-scores.md").text
    assert page.count('<div class="t-own">') == 1
    refused = web.post("/comments/act", data={**act, "csrf": token, "action": "edit", "text": "Mine now."}, headers={"X-Frii-Fetch": "1"})
    assert refused.status_code == 400 and "Only Dana Test" in refused.json()["error"]

    # Back as Dana: Remove explains why the comment stays, and Noa's words are safe.
    web.get("/dev-login?as=dana")
    page = web.get("/page/no-scores.md").text
    token = csrf_of(page)
    assert '<details class="t-own-remove kept">' in page and "Noa replied, so it stays" in page
    kept = web.post("/comments/act", data={**act, "csrf": token, "action": "delete"}, headers={"X-Frii-Fetch": "1"})
    assert kept.status_code == 400 and "replied to it, so it stays" in kept.json()["error"]

    # A comment nobody else answered goes, and the page opens where it was.
    web.post("/comments/new", data={"csrf": token, "path": "no-scores.md", "block": key, "kind": "comment", "text": "Typo here."})
    second = json.loads(origin_file(origin, comments_path("no-scores.md")))["threads"][1]["id"]
    removed = web.post("/comments/act", data={**act, "csrf": token, "id": second, "action": "delete"}, headers={"X-Frii-Fetch": "1"})
    assert removed.json() == {"location": "/page/no-scores.md"}
    assert "Typo here." not in web.get("/page/no-scores.md").text


def test_notes_on_one_passage_stack_up_with_the_latest_on_top(web, monkeypatch):
    """Two or more open notes on one passage stack up: the one written on last on top, the others' edges
    under it. A reply brings a note back to the top."""
    minutes = iter(range(10_000))

    class Ticking(datetime):  # every step a minute later, so the order is plain
        @classmethod
        def now(cls, tz=None):
            t = datetime(2030, 3, 1, 9, 0, tzinfo=timezone.utc) + timedelta(minutes=next(minutes))
            return t.astimezone(tz) if tz else t.replace(tzinfo=None)

    monkeypatch.setattr("app.comments.datetime", Ticking)
    web.get("/dev-login?as=dana")
    page = web.get("/page/no-scores.md").text
    key = re.search(r'<p data-block="([0-9a-f]+)">A score is three things', page).group(1)
    token = csrf_of(page)

    def note(text: str) -> str:
        saved = web.post("/comments/new", data={"csrf": token, "path": "no-scores.md", "block": key, "kind": "comment", "text": text},
                         follow_redirects=False)
        return saved.headers["location"].split("#t-")[1]

    def notes() -> str:
        page = web.get("/page/no-scores.md").text
        after = page[page.index(f'<p data-block="{key}"') :]
        return after[after.index('<div class="threads') :]

    first = note("Which three?")
    assert notes().startswith('<div class="threads" data-open="1">') and "stack-more" not in notes()[:4000]
    second = note("Name them in the next line.")
    listed = notes()
    assert listed.startswith('<div class="threads t-stack folded" data-open="2">')
    assert listed.index(f'id="t-{second}"') < listed.index('class="stack-more"') < listed.index(f'id="t-{first}"')
    assert '<span class="stack-label">1 more on this passage</span>' in listed
    third = note("And say which one we keep.")
    listed = notes()
    assert listed.index(f'id="t-{third}"') < listed.index('class="stack-more"') < listed.index(f'id="t-{second}"') < listed.index(f'id="t-{first}"')
    assert '<span class="stack-label">2 more on this passage</span>' in listed

    # Replying to the oldest brings it to the top.
    web.post("/comments/act", data={"csrf": token, "path": "no-scores.md", "id": first, "back": "page", "action": "reply", "text": "Agreed."})
    listed = notes()
    assert listed.index(f'id="t-{first}"') < listed.index('class="stack-more"') < listed.index(f'id="t-{third}"') < listed.index(f'id="t-{second}"')

    # With one open note left, it is a plain list again.
    for tid in (second, third):
        web.post("/comments/act", data={"csrf": token, "path": "no-scores.md", "id": tid, "back": "page", "action": "resolve"})
    assert notes().startswith('<div class="threads" data-open="1">')


def test_the_interactive_page_takes_comments_through_the_website(web, origin):
    web.get("/dev-login?as=dana")
    frame = web.get("/page/futures.md").text
    # Beside the frame: the column for comments, the same comment form as on every page (with Suggest a
    # change), and the passages' text for suggesting a change.
    assert 'data-passages="/comments/passages?page=futures.md"' in frame
    assert '<aside class="frame-rail"' in frame and 'id="comment-composer"' in frame and "Suggest a change" in frame
    assert 'id="block-sources"' in frame and "press the speech bubble beside it" in frame
    # The reading page itself gets the script that shows the speech bubble and only reports where and what.
    reading_page = web.get("/read/web/futures.html").text
    assert "Interactive futures" in reading_page and reading_page.rstrip().endswith("})();\n</script>")
    assert 'frii: "comment"' in reading_page and "window.parent === window" in reading_page

    found = web.get("/comments/passages?page=futures.md").json()["passages"]
    question = next(p for p in found if p["words"] == "WillIsrael'seconomyneedallofus,someofus,ornoneofus?")
    assert question["open"] == 0 and question["threads"] == [] and question["kind"] == "paragraph"
    assert any(p["words"] == "MayaandNoamleaveschoolin2048." for p in found)  # the lead (dek) too
    assert not any(p["words"] == "" for p in found)
    assert web.get("/comments/passages?page=web/futures.html").status_code == 400
    assert web.get("/comments/passages?page=nope.md").status_code == 404

    token = csrf_of(frame)
    saved = web.post("/comments/new", data={"csrf": token, "path": "futures.md", "block": question["key"], "kind": "comment",
                                             "text": "From the illustrated page"}, headers={"X-Frii-Fetch": "1"})
    assert saved.status_code == 200 and saved.json()["location"].startswith("/page/futures.md#t-")
    question = next(p for p in web.get("/comments/passages?page=futures.md").json()["passages"] if p["key"] == question["key"])
    assert question["open"] == 1 and question["threads"][0]["text"] == "From the illustrated page"
    assert question["threads"][0]["by"] == "Dana Test" and not question["threads"][0]["ai"]
    assert "From the illustrated page" in origin_file(origin, "discussion/futures.comments.json")
    # The page shows it as the same card as on any page, in the column, next to its passage.
    page = web.get("/page/futures.md").text
    group = page[page.index(f'<section class="rail-group" data-key="{question["key"]}">'):]
    group = group[: group.index("</section>")]
    assert 'class="thread comment open' in group and "From the illustrated page" in group and 'value="resolve"' in group
    assert "Comments (1)" in page

    # A suggested change works the same way, and shows as an edit with its approvals.
    suggested = web.post("/comments/new", data={"csrf": token, "path": "futures.md", "block": question["key"], "kind": "suggestion",
                                                 "new_text": "Will Israel's economy need us all?", "text": "Shorter"},
                         headers={"X-Frii-Fetch": "1"})
    assert suggested.status_code == 200
    page = web.get("/page/futures.md").text
    assert "Suggested edit" in page and "1 of 3 approvals" in page

    # Memory pages take comments, but not suggested edits: their agreed part changes only with who decided.
    memory = web.get("/page/memory/team.md").text
    assert 'id="comment-composer"' in memory and "Suggest a change" not in memory
    assert 'id="comment-composer"' not in web.get("/page/discussion/README.md").text


def test_the_comments_script_goes_before_the_end_of_the_body():
    from app.portal import READING_SCRIPT, with_reading_script

    page = with_reading_script("<html><body><p>Hi</p></BODY></html>")
    assert page.startswith("<html><body><p>Hi</p><script>") and page.endswith("</script>\n</BODY></html>")
    assert with_reading_script("<p>No body tag</p>") == "<p>No body tag</p>" + READING_SCRIPT
