"""Settings for the Team Brain server, read from environment variables."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Mapping

ROLES = ("member", "mentor")


@dataclass(frozen=True)
class Member:
    """Someone who may sign in to the brain: a teammate, or a mentor.

    A mentor reads the brain from time to time and comments. They are not one of the team: @everyone
    and tasks for everyone don't include them, they don't approve or decide anything, and the bell
    rings for them only when someone @mentions them by name.
    """

    name: str
    email: str
    slug: str
    admin: bool = False
    aliases: tuple[str, ...] = ()  # other emails this person commits with, such as a GitHub address
    role: str = "member"
    full_access: bool = False

    @property
    def mentor(self) -> bool:
        return self.role == "mentor"

    @property
    def restricted_mentor(self) -> bool:
        return self.mentor and not self.full_access

    @property
    def can_sign_in(self) -> bool:
        """False until they have an email on the team list (a mentor may be added before that)."""
        return bool(self.email)

    @property
    def commit_email(self) -> str:
        """The address on their commits: their sign-in address, or a stand-in until they have one."""
        return self.email or f"{self.slug}@no-email.invalid"

    @property
    def emails(self) -> frozenset[str]:
        return frozenset((self.commit_email, *self.aliases))


@dataclass(frozen=True)
class Team:
    members: tuple[Member, ...]

    def by_email(self, email: str | None) -> Member | None:
        """The member who signs in with this Google address."""
        if not email:
            return None
        email = email.strip().lower()
        return next((m for m in self.members if m.email == email), None)

    def who(self, email: str | None) -> Member | None:
        """The member behind a commit email: their sign-in address or one of their aliases."""
        if not email:
            return None
        email = email.strip().lower()
        return next((m for m in self.members if email in m.emails), None)

    @property
    def teammates(self) -> tuple[Member, ...]:
        """The team itself: everyone but mentors. This is who "everyone" means."""
        return tuple(m for m in self.members if not m.mentor)

    def by_slug(self, slug: str | None) -> Member | None:
        if not slug:
            return None
        return next((m for m in self.members if m.slug == slug), None)


_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")


def parse_team(raw: str) -> Team:
    """Parse TEAM_JSON: a list of {"name", "email", "slug", "admin", "role"} objects. role is "member"
    (the default) or "mentor". email may be left out or empty for someone who can't sign in yet: they
    show on the People page and can be @mentioned, and sign in once their Google address is added."""
    items = json.loads(raw) if raw.strip() else []
    members: list[Member] = []
    for item in items:
        member = Member(
            name=str(item["name"]).strip(),
            email=str(item.get("email") or "").strip().lower(),
            slug=str(item["slug"]).strip().lower(),
            admin=bool(item.get("admin", False)),
            aliases=tuple(str(a).strip().lower() for a in item.get("aliases", []) if str(a).strip()),
            role=str(item.get("role", "member")).strip().lower(),
            full_access=bool(item.get("full_access", False)),
        )
        if member.role not in ROLES:
            raise ValueError(f"role must be one of {', '.join(ROLES)}: {item!r}")
        if member.mentor and member.admin:
            raise ValueError(f"A mentor cannot also be an admin: {item!r}")
        if not member.name:
            raise ValueError(f"Team member needs a name: {item!r}")
        if member.email and "@" not in member.email:
            raise ValueError(f"Not an email address: {member.email!r}")
        if not _SLUG.fullmatch(member.slug):
            raise ValueError(f"Folder name must be lowercase letters, digits or '-': {member.slug!r}")
        if any((member.email and m.email == member.email) or m.slug == member.slug for m in members):
            raise ValueError(f"Duplicate team member: {member.email} / {member.slug}")
        members.append(member)
    return Team(tuple(members))


@dataclass(frozen=True)
class Settings:
    base_url: str
    repo_url: str
    repo_dir: str
    branch: str
    team: Team
    google_client_id: str
    google_client_secret: str
    jwt_signing_key: str
    storage_encryption_key: str
    session_secret: str
    deploy_key: str
    firestore_database: str
    gcp_project: str
    dev_mode: bool
    dev_user: str
    timezone: str = "UTC"
    # Shared with the brain repo's GitHub webhook, which tells the server about every push. When it's set,
    # reads stop waiting for GitHub (see app/repo.py).
    github_webhook_secret: str = ""
    brain_name: str = "Team Brain"
    team_tagline: str = "Shared Team Workspace"
    team_mission: str = "Our shared knowledge bank for plans, research, meetings, and team memory."
    approvals_needed: int = 0

    @property
    def mcp_url(self) -> str:
        return f"{self.base_url}/mcp"


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    dev = env.get("BRAIN_DEV_MODE") == "1"

    def get(name: str, dev_default: str = "") -> str:
        value = env.get(name, "")
        if value:
            return value
        if dev:
            return dev_default
        raise RuntimeError(f"Missing setting: {name}")

    raw_approvals = (env.get("APPROVALS_NEEDED") or "").strip()
    if raw_approvals:
        try:
            approvals_needed = max(0, int(raw_approvals))
        except ValueError as exc:
            raise ValueError(f"APPROVALS_NEEDED must be an integer: {raw_approvals!r}") from exc
    else:
        approvals_needed = 0

    return Settings(
        base_url=get("BASE_URL", "http://localhost:8080").rstrip("/"),
        repo_url=get("REPO_URL"),
        repo_dir=env.get("REPO_DIR", "/tmp/team-brain-repo"),
        branch=env.get("REPO_BRANCH", "main"),
        team=parse_team(get("TEAM_JSON", "[]")),
        google_client_id=get("GOOGLE_CLIENT_ID", "dev-client-id"),
        google_client_secret=get("GOOGLE_CLIENT_SECRET", "dev-client-secret"),
        jwt_signing_key=get("JWT_SIGNING_KEY", "dev-jwt-signing-key"),
        storage_encryption_key=get("STORAGE_ENCRYPTION_KEY", "dev-storage-key"),
        session_secret=get("SESSION_SECRET", "dev-session-secret"),
        deploy_key=env.get("DEPLOY_KEY", ""),
        firestore_database=env.get("FIRESTORE_DATABASE", "(default)"),
        gcp_project=env.get("GOOGLE_CLOUD_PROJECT", ""),
        dev_mode=dev,
        dev_user=env.get("BRAIN_DEV_USER", ""),
        timezone=env.get("BRAIN_TIMEZONE", "UTC"),
        github_webhook_secret=env.get("GITHUB_WEBHOOK_SECRET", ""),
        brain_name=(env.get("BRAIN_NAME") or "").strip() or "Team Brain",
        team_tagline=(env.get("TEAM_TAGLINE") or "").strip() or "Shared Team Workspace",
        team_mission=(env.get("TEAM_MISSION") or "").strip()
        or "Our shared knowledge bank for plans, research, meetings, and team memory.",
        approvals_needed=approvals_needed,
    )
