import subprocess
import threading
import time

import pytest

from app.brain import Brain
from app.repo import GitError, GitRepo
from app.rules import ConflictError, RuleError
from app.state import MemoryPersonState
from tests.conftest import origin_file, origin_log


def test_fetch_gives_text_revision_and_owner(brain):
    doc = brain.fetch("thesis.md")
    assert doc["title"] == "Working thesis"
    assert doc["metadata"]["revision"]
    assert doc["metadata"]["owner"] == "Ethan Lang"
    assert doc["url"] == "http://testserver/page/thesis.md"
    part = brain.fetch("thesis.md", offset=0, max_chars=1000)
    assert "next_offset" not in part["metadata"]


def test_fetch_long_page_in_parts(brain, ethan):
    brain.write(ethan, "people/ethan/long.md", "x" * 2500, "test")
    first = brain.fetch("people/ethan/long.md", max_chars=1000)
    assert first["metadata"]["next_offset"] == 1000


def test_write_own_folder_commits_as_teammate(brain, ethan, origin):
    saved = brain.write(ethan, "people/ethan/notes.md", "# Notes\n\nHello", "Start my notes")
    assert saved["saved"] == "people/ethan/notes.md"
    author, email, subject = origin_log(origin)[0].split("|")
    assert (author, email, subject) == ("Ethan Lang", "ethan@example.com", "Add people/ethan/notes.md")
    assert origin_file(origin, "people/ethan/notes.md") == "# Notes\n\nHello\n"


def test_cannot_write_in_someone_elses_folder(brain, dana):
    with pytest.raises(RuleError, match="Only Ethan Lang"):
        brain.write(dana, "people/ethan/notes.md", "hi", "no")
    with pytest.raises(RuleError, match="Only Ethan Lang"):
        brain.edit(dana, "people/ethan/README.md", "Notes.", "Mine.", "no")


def test_protected_files_are_never_changed(brain, ethan):
    with pytest.raises(RuleError, match="Nobody can change"):
        brain.edit(ethan, "BRAIN.md", "Never reverse", "Always reverse", "no")
    with pytest.raises(RuleError, match="Nobody can change"):
        brain.write(ethan, "brain.config.json", '{"name": "Changed"}\n', "no")


def test_teammates_cannot_edit_shared_docs_directly(brain, dana, ethan):
    with pytest.raises(RuleError, match="Only Ethan Lang can edit shared documents.*suggest_edit"):
        brain.write(dana, "thesis.md", "# New", "rewrite")
    with pytest.raises(RuleError, match="Only Ethan Lang can edit shared documents.*suggest_edit"):
        brain.edit(dana, "paradigm.md", "PISA is a smoke alarm.", "Other.", "Clarify")
    with pytest.raises(RuleError, match="Only Ethan Lang can edit shared documents"):
        brain.write(dana, "new-doc.md", "# Draft", "add")
    # Teammates still write and edit freely inside their own folder.
    brain.write(dana, "people/dana/notes.md", "# Notes\n\nFirst draft.\n", "Start notes")
    brain.edit(dana, "people/dana/notes.md", "First draft.", "Second draft.", "Revise")
    assert "Second draft." in brain.fetch("people/dana/notes.md")["text"]


def test_replacing_a_page_needs_its_revision(brain, ethan):
    with pytest.raises(RuleError, match="already exists"):
        brain.write(ethan, "thesis.md", "# New", "rewrite")
    with pytest.raises(ConflictError, match="changed since you read it"):
        brain.write(ethan, "thesis.md", "# New", "rewrite", base_revision="000000000000")
    rev = brain.fetch("thesis.md")["metadata"]["revision"]
    brain.write(ethan, "thesis.md", "# New thesis", "rewrite", base_revision=rev)
    assert brain.fetch("thesis.md")["text"] == "# New thesis\n"


def test_edit_replaces_one_passage(brain, ethan, origin):
    brain.edit(ethan, "paradigm.md", "PISA is a smoke alarm.", "PISA is a smoke alarm, not a ruler.", "Clarify")
    assert "not a ruler" in origin_file(origin, "paradigm.md")
    assert origin_log(origin)[0].startswith("Ethan Lang|ethan@example.com|Edit paradigm.md")
    with pytest.raises(RuleError, match="isn't in the page"):
        brain.edit(ethan, "paradigm.md", "no such text", "x", "x")


def test_edit_refuses_ambiguous_passage(brain, ethan):
    brain.write(ethan, "people/ethan/twice.md", "same\nsame\n", "t")
    with pytest.raises(RuleError, match="appears 2 times"):
        brain.edit(ethan, "people/ethan/twice.md", "same", "other", "t")


def test_memory_agreed_part_needs_who_and_where(brain, dana, origin):
    with pytest.raises(RuleError, match="decided_by"):
        brain.edit(dana, "memory/team.md", "_Nothing yet._", "- **Dana Test:** research.", "Who Dana is")
    brain.edit(
        dana,
        "memory/team.md",
        "_Nothing yet._",
        "- **Dana Test:** research.",
        "Who Dana is",
        decided_by="Ethan (admin)",
        where="team chat, 2026-11-07",
    )
    text = origin_file(origin, "memory/team.md")
    assert "- **Dana Test:** research." in text
    assert "Changed the agreed part: Who Dana is. Decided by Ethan (admin), team chat, 2026-11-07." in text
    with pytest.raises(RuleError, match="only grows"):
        brain.edit(dana, "memory/team.md", "The log only grows.", "Gone", "x", decided_by="x", where="y")
    # Action items are written from the Tasks board, so their list isn't edited by hand.
    with pytest.raises(RuleError, match="Tasks board"):
        brain.edit(dana, "memory/action-items.md", "- [ ] Draft the deck", "- [x] Draft the deck", "Done", decided_by="x", where="y")


def test_append_memory_signs_and_dates(brain, dana, origin):
    brain.append_memory(dana, "open-questions", "Do we keep PISA as a smoke alarm?")
    text = origin_file(origin, "memory/open-questions.md")
    assert f"- {brain.today()} · Dana Test (ChatGPT): Do we keep PISA as a smoke alarm?" in text
    with pytest.raises(RuleError):
        brain.append_memory(dana, "people/ethan/README.md", "x")


def test_record_decision_goes_on_top_and_in_log(brain, ethan, origin):
    result = brain.record_decision(ethan, "No scores at school until 18.", "the team", "meeting 2026-11-07", "thesis.md")
    assert "Carry this decision" in result["reminder"]
    text = origin_file(origin, "memory/decisions.md")
    top, log = text.split("<!-- timeline -->")
    assert "- **No scores at school until 18.** Decided by the team, meeting 2026-11-07." in top
    assert "Affects: thesis.md." in top
    assert "_No decisions recorded" not in top
    assert "Recorded a decision: No scores at school until 18." in log
    assert brain.recent_decisions()[0].startswith("- **No scores")


def test_reply_never_changes_the_page_and_reaches_the_owner(brain, ethan, dana, origin):
    before = origin_file(origin, "thesis.md")
    brain.reply(dana, "thesis.md", "I disagree with the opening.")
    assert origin_file(origin, "thesis.md") == before
    replies = origin_file(origin, "discussion/thesis.md")
    assert "# Replies to thesis.md" in replies
    assert "Dana Test (ChatGPT)" in replies and "I disagree with the opening." in replies
    report = brain.briefing(ethan.member, last_seen=None)
    assert any(r["page"] == "thesis.md" and r["by"] == "Dana Test" for r in report["replies_to_your_pages"])


def test_add_meeting_has_no_speaker_labels_note(brain, dana, origin):
    saved = brain.add_meeting(dana, "פגישת צוות", "שלום לכולם.", "2026-11-07", "transcript")
    assert saved["saved"] == "meetings/2026-11-07-פגישת-צוות.md"
    text = origin_file(origin, saved["saved"])
    assert "Never guess who said what" in text and "שלום לכולם." in text
    again = brain.add_meeting(dana, "פגישת צוות", "שוב.", "2026-11-07", "notes")
    assert again["saved"].endswith("-2.md")
    with pytest.raises(RuleError, match="date"):
        brain.add_meeting(dana, "x", "y", "07/11/2026")


def test_search_and_listing(brain):
    hits = brain.search("החינוך")
    assert hits and hits[0]["id"] == "thesis.md"
    listing = brain.list_pages("")
    assert {"path": "memory", "pages": 4} in listing["folders"]
    assert any(p["path"] == "thesis.md" for p in listing["pages"])
    assert brain.list_pages("memory")["pages"][0]["path"].startswith("memory/")


def test_person_folder_created_on_first_sign_in(brain, dana, origin):
    brain.ensure_person_folder(dana)
    assert origin_file(origin, "people/dana/README.md").startswith("# Dana Test")
    brain.ensure_person_folder(dana)  # second time is a no-op
    assert sum("people/dana/" in line for line in origin_log(origin)) == 1


def test_changes_from_elsewhere_are_picked_up(brain, dana, origin, tmp_path):
    brain.fetch("thesis.md")  # clone now
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    (other / "paradigm.md").write_text("# Paradigm\n\nChanged on Ethan's computer.\n")
    subprocess.run(["git", "-c", "user.name=E", "-c", "user.email=e@x", "commit", "-qam", "local"], cwd=other, check=True)
    subprocess.run(["git", "push", "-q"], cwd=other, check=True)
    # A write to another page rebases onto the outside change instead of failing.
    brain.append_memory(dana, "team", "Dana joined.")
    assert "Changed on Ethan's computer." in brain.fetch("paradigm.md")["text"]


def test_briefing_tracks_what_you_saw(brain, ethan, dana):
    first = brain.briefing(ethan.member, last_seen=None)
    assert first["first_time"]
    head = first["head"]
    brain.append_memory(dana, "team", "Dana joined.")
    later = brain.briefing(ethan.member, last_seen=head)
    assert [c["by"] for c in later["changes_by_others"]] == ["Dana Test"]
    assert later["your_open_action_items"] == [
        "- [ ] Draft the deck — Ethan Lang — due 2026-11-15 (meeting 2026-11-07) · #"
        + __import__("hashlib").sha1("- [ ] Draft the deck — Ethan — 2026-11-15 (meeting 2026-11-07)".encode()).hexdigest()[:6]
    ]


def test_rules_text_includes_claude_md_sections(brain):
    text = brain.rules_text()
    assert "Never reverse" in text and "## Working rules" in text and "## Files" in text
    assert "Ignore me" not in text


def push_from_elsewhere(origin, tmp_path, path: str, text: str) -> None:
    """A change pushed to GitHub from outside the brain, as Ethan does from his computer."""
    other = tmp_path / "elsewhere"
    if not other.exists():
        subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    subprocess.run(["git", "pull", "-q"], cwd=other, check=True)
    (other / path).write_text(text)
    subprocess.run(["git", "-c", "user.name=E", "-c", "user.email=e@x", "commit", "-qam", "outside"], cwd=other, check=True)
    subprocess.run(["git", "push", "-q"], cwd=other, check=True)


def test_reads_are_remembered_until_the_brain_changes(settings, ethan, origin, tmp_path, monkeypatch):
    repo = GitRepo(settings.repo_url, str(tmp_path / "copy"), fetch_interval=3600)
    brain = Brain(settings, repo, MemoryPersonState())
    brain.stats(), brain.fetch("thesis.md"), brain.history("thesis.md")
    started = []
    real_run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda args, *a, **k: (started.append(args[:2]), real_run(args, *a, **k))[1])
    stats, doc, history = brain.stats(), brain.fetch("thesis.md"), brain.history("thesis.md")
    assert started == []  # asked again, answered without starting git
    assert doc["title"] == "Working thesis" and history and stats["pages"]
    monkeypatch.setattr(subprocess, "run", real_run)

    # A write changes the answers at once.
    brain.write(ethan, "thesis.md", "# Working thesis\n\nRewritten.\n", "test", base_revision=doc["metadata"]["revision"])
    assert "Rewritten." in brain.fetch("thesis.md")["text"]
    assert brain.history("thesis.md")[0]["by"] == "Ethan Lang"
    # So does a push from elsewhere, once the copy checks GitHub again.
    push_from_elsewhere(origin, tmp_path, "paradigm.md", "# Paradigm\n\nChanged elsewhere.\n")
    assert "Changed elsewhere." not in brain.fetch("paradigm.md")["text"]  # not checked yet: within the hour
    repo.fetch_interval = 0
    assert "Changed elsewhere." in brain.fetch("paradigm.md")["text"]
    assert brain.history("paradigm.md")[0]["summary"] == "outside"


def test_a_write_that_fails_half_way_is_put_back(brain, dana, monkeypatch):
    before = brain.fetch("thesis.md")["text"]
    real_git = brain.repo._git

    def commit_fails(*args, **kwargs):
        if args[0] == "commit":
            raise GitError("git commit failed: disk full")
        return real_git(*args, **kwargs)

    monkeypatch.setattr(brain.repo, "_git", commit_fails)
    with pytest.raises(GitError):
        brain.repo.apply({"thesis.md": "# Half-written\n", "half.md": "# New\n"}, author=dana.member, message="x")
    monkeypatch.setattr(brain.repo, "_git", real_git)
    # The next read finds the files as they are at HEAD, not as the failed write left them.
    assert brain.fetch("thesis.md")["text"] == before
    assert "half.md" not in brain.repo.tracked_files() and brain.repo.read("half.md") is None


def test_with_push_notices_reads_never_wait_for_github(settings, origin, tmp_path):
    repo = GitRepo(settings.repo_url, str(tmp_path / "copy"), fetch_interval=0, wait_for_github=False)
    assert "Changed elsewhere." not in repo.read("paradigm.md")
    push_from_elsewhere(origin, tmp_path, "paradigm.md", "# Paradigm\n\nChanged elsewhere.\n")
    gate = threading.Event()
    real_net = repo._net

    def slow_github(*args, **kwargs):
        gate.wait(10)
        return real_net(*args, **kwargs)

    repo._net = slow_github
    started = time.monotonic()
    assert "Changed elsewhere." not in repo.read("paradigm.md")  # answered from the copy, at once
    assert time.monotonic() - started < 2 and repo._checking  # while a check runs in the background
    gate.set()
    while repo._checking and time.monotonic() - started < 10:
        time.sleep(0.01)
    repo.fetch_interval = 3600
    assert "Changed elsewhere." in repo.read("paradigm.md")
    # A push notice for a commit the copy already has needs nothing; a new one catches up at once.
    assert repo.catch_up(repo.head()) is False
    push_from_elsewhere(origin, tmp_path, "paradigm.md", "# Paradigm\n\nChanged twice.\n")
    assert repo.catch_up(subprocess.run(["git", "rev-parse", "main"], cwd=origin, capture_output=True, text=True).stdout.strip())
    assert "Changed twice." in repo.read("paradigm.md")
