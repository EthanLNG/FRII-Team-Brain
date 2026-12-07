import json
import subprocess
from pathlib import Path

import pytest

from app.brain import Actor, Brain
from app.config import Member, Settings, parse_team
from app.repo import GitRepo
from app.state import MemoryPersonState

TEAM_JSON = json.dumps(
    [
        {"name": "Ethan Lang", "email": "ethan@example.com", "slug": "ethan", "admin": True},
        {"name": "Dana Test", "email": "dana@example.com", "slug": "dana"},
        {"name": "Noa Test", "email": "noa@example.com", "slug": "noa"},
        {"name": "Ilan Mentor", "email": "ilan@example.com", "slug": "ilan", "role": "mentor"},
    ]
)

MEMORY_PAGE = """# {title}

Intro line.

{extra}_Nothing yet._

<!-- timeline -->

## Log

The log only grows. Each entry is signed and dated.
"""

SEED = {
    "BRAIN.md": "# FRII Brain: rules for every AI\n\nNever reverse someone else's position.\n",
    "CLAUDE.md": "# FRII\n\n## Files\n\n- `thesis.md`: the core.\n\n## Working rules\n\n- Never edit the brain dump.\n\n## Other\n\nIgnore me.\n",
    "thesis.md": "# Working thesis\n\nWe will make Israel's education system the best in the world.\n\nבני חורין: החינוך בישראל צריך לגדל אנשים חופשיים.\n",
    "strategy.md": "# Strategy\n\nFrom milestones to clear trade-offs. Focus is our compass.\n",
    "paradigm.md": "# Paradigm\n\nFrom workers to free people. PISA is a smoke alarm.\n",
    "no-scores.md": (
        "# School without scores\n\n**Discussion draft, updated 4 Nov 2026.** Twelve problems, worked through one at a time.\n\n"
        "## What a score really is\n\nA score is three things packed into one number.\n"
    ),
    "materials/00-brain-dump-2026-11-02.md": "# Brain dump\n\nOriginal intent.\n",
    "people/README.md": "# People\n",
    "people/ethan/README.md": "# Ethan Lang\n\nNotes.\n",
    "meetings/README.md": "# Meetings\n",
    "discussion/README.md": "# Discussion\n",
    "memory/decisions.md": "# Decisions\n\nIntro.\n\n<!-- decisions: newest first -->\n_No decisions recorded in the brain yet._\n\n<!-- timeline -->\n\n## Log\n\nThe log only grows. Each entry is signed and dated.\n",
    "memory/open-questions.md": MEMORY_PAGE.format(title="Open questions", extra=""),
    "memory/action-items.md": MEMORY_PAGE.format(title="Action items", extra="- [ ] Draft the deck — Ethan — 2026-11-15 (meeting 2026-11-07)\n"),
    "memory/team.md": MEMORY_PAGE.format(title="Team", extra=""),
    "data/pisa.csv": "country,score\nIsrael,436\n",
    "futures.md": (
        "# Three futures, one school\n\n<!-- meta: Draft v0.8 · 9 Nov 2026 · A proposal for the team -->\n\n"
        "<!-- .dek -->\nMaya and Noam leave school in 2048.\n\n## One question instead of a forecast\n\n"
        "Will Israel's economy need all of us, some of us, or none of us?\n"
    ),
    "evidence-log.md": "# Evidence log\n\nEvery factual claim that might reach the final plan goes here first.\n",
    "web/futures.html": "<!doctype html><title>Reading page</title><p>Interactive futures</p><script>document.title = 'ready'</script>\n",
}


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    work = tmp_path / "seed"
    work.mkdir()
    git("init", "-q", "-b", "main", cwd=work)
    for path, text in SEED.items():
        file = work / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    git("add", "-A", cwd=work)
    git("-c", "user.name=Ethan Lang", "-c", "user.email=ethan@example.com", "commit", "-q", "-m", "Seed", cwd=work)
    bare = tmp_path / "origin.git"
    git("clone", "-q", "--bare", str(work), str(bare), cwd=tmp_path)
    return bare


@pytest.fixture
def settings(origin: Path, tmp_path: Path) -> Settings:
    return Settings(
        base_url="http://testserver",
        repo_url=str(origin),
        repo_dir=str(tmp_path / "clone"),
        branch="main",
        team=parse_team(TEAM_JSON),
        google_client_id="id",
        google_client_secret="secret",
        jwt_signing_key="jwt",
        storage_encryption_key="key",
        session_secret="session",
        deploy_key="",
        firestore_database="(default)",
        gcp_project="",
        dev_mode=True,
        dev_user="ethan",
    )


@pytest.fixture
def brain(settings: Settings) -> Brain:
    repo = GitRepo(settings.repo_url, settings.repo_dir, fetch_interval=0)
    return Brain(settings, repo, MemoryPersonState())


@pytest.fixture
def ethan(settings: Settings) -> Actor:
    return Actor(settings.team.by_slug("ethan"), "Claude")


@pytest.fixture
def dana(settings: Settings) -> Actor:
    return Actor(settings.team.by_slug("dana"), "ChatGPT")


@pytest.fixture
def noa(settings: Settings) -> Actor:
    return Actor(settings.team.by_slug("noa"), "the website")


@pytest.fixture
def ilan(settings: Settings) -> Actor:
    return Actor(settings.team.by_slug("ilan"), "the website")


def origin_log(origin: Path) -> list[str]:
    return git("log", "--format=%an|%ae|%s", "main", cwd=origin).splitlines()


def origin_file(origin: Path, path: str) -> str:
    return git("show", f"main:{path}", cwd=origin)
