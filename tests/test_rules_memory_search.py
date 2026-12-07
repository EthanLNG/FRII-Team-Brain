import pytest

from app import memory
from app.config import parse_team
from app.rules import RuleError, check_write, normalize_path
from app.search import Index, normalize, variants
from tests.conftest import TEAM_JSON

TEAM = parse_team(TEAM_JSON)
ETHAN = TEAM.by_slug("ethan")
DANA = TEAM.by_slug("dana")


@pytest.mark.parametrize(
    "raw,clean",
    [
        ("thesis.md", "thesis.md"),
        ("/thesis.md", "thesis.md"),
        ("./people/ethan/notes.md", "people/ethan/notes.md"),
        ("https://brain.example/page/memory/team.md", "memory/team.md"),
        ("people/ethan/", "people/ethan"),
    ],
)
def test_normalize_path(raw, clean):
    assert normalize_path(raw) == clean


@pytest.mark.parametrize("bad", ["", "../etc/passwd", "a/../b.md", ".git/config", "people/.secret.md", "a//b.md"])
def test_normalize_path_refuses(bad):
    with pytest.raises(RuleError):
        normalize_path(bad)


def test_own_folder_only():
    check_write("people/ethan/notes.md", ETHAN, TEAM, how="write")
    check_write("people/dana/notes.md", DANA, TEAM, how="write")
    with pytest.raises(RuleError, match="Only Ethan Lang"):
        check_write("people/ethan/notes.md", DANA, TEAM, how="edit")
    with pytest.raises(RuleError, match="Only Ethan Lang"):
        check_write("people/ethan/notes.md", DANA, TEAM, how="accept")


def test_shared_docs_direct_edits_are_admin_only():
    check_write("thesis.md", ETHAN, TEAM, how="write")
    check_write("thesis.md", ETHAN, TEAM, how="edit")
    with pytest.raises(RuleError, match="Only Ethan Lang can edit shared documents.*suggest_edit"):
        check_write("thesis.md", DANA, TEAM, how="write")
    with pytest.raises(RuleError, match="Only Ethan Lang can edit shared documents.*suggest_edit"):
        check_write("thesis.md", DANA, TEAM, how="edit")
    # Applying an approved suggestion is still allowed for any teammate.
    check_write("thesis.md", DANA, TEAM, how="accept")


@pytest.mark.parametrize(
    "path,match",
    [
        ("brain.config.json", "Nobody can change"),
        ("memory/brain-settings.json", "Nobody can change"),
        ("BRAIN.md", "Nobody can change"),
        ("data/pisa.csv", "Nobody can change"),
        ("web/template.html", "Nobody can change"),
        ("discussion/thesis.md", "only grow through reply"),
        ("tool.py", "only writes .md and .txt"),
        ("people/notes.md", "own folder"),
    ],
)
def test_refused_writes(path, match):
    with pytest.raises(RuleError, match=match):
        check_write(path, ETHAN, TEAM, how="write")


def test_memory_pages_are_not_rewritten_but_can_be_edited():
    with pytest.raises(RuleError, match="can't be rewritten"):
        check_write("memory/team.md", ETHAN, TEAM, how="write")
    check_write("memory/team.md", ETHAN, TEAM, how="edit")


PAGE = "# Team\n\n- **Ethan:** lead.\n\n<!-- timeline -->\n\n## Log\n\nThe log only grows.\n"


def test_append_entry_formats_and_keeps_log_growing():
    entry = memory.format_entry("2026-11-07", "Ethan Lang (Claude)", "First line\nsecond line")
    assert entry == "- 2026-11-07 · Ethan Lang (Claude): First line\n  second line"
    once = memory.append_entry(PAGE, entry)
    assert once.endswith("The log only grows.\n\n" + entry + "\n")
    twice = memory.append_entry(once, "- 2026-11-08 · X: more")
    assert twice.endswith(entry + "\n- 2026-11-08 · X: more\n")


def test_agreed_edits_stay_above_the_log():
    memory.check_agreed_edit(PAGE, "- **Ethan:** lead.", "- **Ethan:** leads.")
    with pytest.raises(RuleError, match="only grows"):
        memory.check_agreed_edit(PAGE, "The log only grows.", "Rewritten.")
    with pytest.raises(RuleError, match="log line"):
        memory.check_agreed_edit(PAGE, "<!-- timeline -->", "")


def test_add_decision_newest_first():
    page = "# D\n\n<!-- decisions: newest first -->\n_No decisions recorded in the brain yet._\n\n<!-- timeline -->\n"
    one = memory.add_decision(page, "- **A** first")
    two = memory.add_decision(one, "- **B** second")
    assert "_No decisions" not in two
    assert two.index("- **B**") < two.index("- **A**")


def test_hebrew_normalization_and_prefixes():
    assert normalize("בְּנֵי חוֹרִין") == "בני חורינ"
    assert variants(normalize("והחינוך")) == ["והחינוכ", "החינוכ", "חינוכ"]
    assert variants("smoke") == ["smoke"]


def test_search_finds_hebrew_with_prefixes_and_english():
    index = Index()
    index.update("a.md", "1", "# Alpha\n\nהחינוך בישראל צריך לגדל אנשים חופשיים.\n")
    index.update("b.md", "1", "# Beta\n\nPISA is a smoke alarm, not a ruler.\n")
    assert index.search("חינוך")[0].path == "a.md"
    assert index.search("ובישראל")[0].path == "a.md"
    assert index.search("smoke alarm")[0].path == "b.md"
    assert index.search('"not a ruler"')[0].path == "b.md"
    assert index.search("nothing-like-this") == []
