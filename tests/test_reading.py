from markdown_it import MarkdownIt

from app.reading import csv_table, render, split_page, status_note, strip_comments

MD = MarkdownIt("commonmark", {"html": False}).enable("table")


def test_italic_status_note_moves_to_the_end():
    page = split_page(
        "# Working thesis v0.3\n\n"
        "*4 Nov 2026. First structured draft of the [founding brain dump](materials/x.md). "
        "Anything marked **Proposal** is new.*\n\n"
        "## The goal\n\nWe will make Israel's education system the best in the world.\n"
    )
    assert page.title == "Working thesis v0.3"
    assert page.notes == [
        "4 Nov 2026. First structured draft of the [founding brain dump](materials/x.md). Anything marked **Proposal** is new."
    ]
    assert page.body.startswith("## The goal")
    assert "First structured draft" not in page.body


def test_labelled_status_notes():
    for opening in (
        "**First sketch, v0.4, 4 Nov 2026.** This is the starting ground for an ongoing process.",
        "**Discussion draft, updated 4 Nov 2026.** Twelve problems, each with a creative solution.",
        "Research note, 5 Nov 2026. Every fact here is also in `evidence-log.md`.",
    ):
        page = split_page(f"# A page\n\n{opening}\n\n## First section\n\nText.\n")
        assert page.notes == [opening]
        assert opening not in page.body


def test_notices_and_ordinary_paragraphs_stay_on_top():
    page = split_page(
        "# How do we know it works?\n\n"
        "**Parked.** Ethan set this draft aside.\n\n"
        "**Discussion draft, 2 Nov 2026.** Ten points to agree or disagree with.\n\n"
        "## The short answer\n\nText.\n"
    )
    assert page.body.startswith("**Parked.** Ethan set this draft aside.")
    assert page.notes == ["**Discussion draft, 2 Nov 2026.** Ten points to agree or disagree with."]

    log = split_page("# Evidence log\n\nEvery factual claim goes here first. Started 2 Nov 2026.\n\n## History\n")
    assert log.notes == [] and log.body.startswith("Every factual claim")
    assert status_note("- 4 Nov 2026: a list item") is None
    assert status_note("*Just emphasis, no date.*") is None


def test_web_page_markers_become_lead_and_notes():
    page = split_page(
        "# Three futures, one school\n\n"
        "<!-- meta: Draft v0.3 · 5 Nov 2026 · A proposal for the team -->\n\n"
        "<!-- .dek -->\nNoa and Omar start first grade in September 2036.\n\n"
        "<!-- .status -->\nEverything here is a proposal for the team.\n\n"
        "<!-- widget:names -->\n\n"
        "## The whole argument\n<!-- section:summary -->\n\nOne question instead of a forecast.\n"
    )
    assert page.lead == "Noa and Omar start first grade in September 2036."
    assert page.notes == ["Draft v0.3 · 5 Nov 2026 · A proposal for the team", "Everything here is a proposal for the team."]
    assert "<!--" not in page.body and page.body.startswith("## The whole argument")


def test_meeting_facts_become_the_header():
    page = split_page(
        "# פגישת צוות שבועית\n\n- Date: 2026-11-07\n- Added by: Ethan Lang (Claude)\n- Kind: transcript\n\n"
        "> No speaker labels. Never guess who said what.\n\n## Transcript\n\nטוב, בואו נתחיל.\n"
    )
    assert page.title == "פגישת צוות שבועית"
    assert page.facts == {"Date": "2026-11-07", "Added by": "Ethan Lang (Claude)", "Kind": "transcript"}
    assert page.caution == "No speaker labels. Never guess who said what."
    assert page.body.startswith("## Transcript")


def test_comments_are_hidden_except_in_code():
    text = "Agreed part.\n\n<!-- timeline -->\n\n```\n<!-- keep me -->\n```\n"
    assert strip_comments(text) == "Agreed part.\n\n\n\n```\n<!-- keep me -->\n```\n"


def test_render_gives_heading_ids_contents_and_wrapped_tables():
    body = "## Where this stands\n\nText.\n\n## Why now\n\n## Why now\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
    html, toc, numbered = render(MD, body)
    assert '<h2 id="where-this-stands">' in html and 'id="why-now-1"' in html
    assert [t["id"] for t in toc] == ["where-this-stands", "why-now", "why-now-1"]
    assert numbered is True
    assert '<div class="table-wrap"><table>' in html
    _, _, numbered = render(MD, "## 1. One\n\n## 2. Two\n\n## 3. Three\n")
    assert numbered is False  # the headings number themselves


def test_csv_table_is_escaped():
    html = csv_table("country,score\n<b>Israel</b>,436\n")
    assert "<th>country</th>" in html and "&lt;b&gt;Israel&lt;/b&gt;" in html
