"""Small per-person state and dynamic mentor registry."""

from __future__ import annotations

import asyncio
import re
import secrets
import threading
import time
import unicodedata
from collections.abc import Collection
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Protocol

from key_value.aio.protocols import AsyncKeyValue

from .config import Member, Team
from .rules import RuleError

COLLECTION = "brain-people"
MENTORS_COLLECTION = "brain-mentors"
MENTORS_KEY = "_registry"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_RE = re.compile(r"^MNT-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")


class RateLimiter:
    """Thread-safe in-memory per-key sliding-window rate limiter."""

    def __init__(self, limit: int, window_seconds: float, *, max_keys: int = 4096) -> None:
        self.limit = limit
        self.window = float(window_seconds)
        self.max_keys = max_keys
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window
        with self._lock:
            if len(self._hits) >= self.max_keys and key not in self._hits:
                stale = [k for k, v in self._hits.items() if not any(t > cutoff for t in v)]
                for k in stale:
                    self._hits.pop(k, None)
                if len(self._hits) >= self.max_keys:
                    oldest = next(iter(self._hits))
                    self._hits.pop(oldest, None)
            bucket = [t for t in self._hits.get(key, ()) if t > cutoff]
            if len(bucket) >= self.limit:
                self._hits[key] = bucket
                return False
            bucket.append(ts)
            self._hits[key] = bucket
            return True


def client_ip(request: Any) -> str:
    """Best-effort client IP using the rightmost X-Forwarded-For entry (Cloud Run appends it)."""
    headers = getattr(request, "headers", None)
    xff = headers.get("x-forwarded-for", "") if headers is not None else ""
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[-1]
    client = getattr(request, "client", None)
    if client and getattr(client, "host", None):
        return str(client.host)
    return "unknown"


class PersonState(Protocol):
    async def get(self, slug: str) -> dict[str, Any]: ...

    async def set(self, slug: str, data: dict[str, Any]) -> None: ...


class MemoryPersonState:
    """For tests and local runs."""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}

    async def get(self, slug: str) -> dict[str, Any]:
        return dict(self._data.get(slug, {}))

    async def set(self, slug: str, data: dict[str, Any]) -> None:
        self._data[slug] = dict(data)


class KeyValuePersonState:
    """Kept in the same Firestore database as the sign-in records."""

    def __init__(self, store: AsyncKeyValue) -> None:
        self._store = store

    async def get(self, slug: str) -> dict[str, Any]:
        return dict(await self._store.get(slug, collection=COLLECTION) or {})

    async def set(self, slug: str, data: dict[str, Any]) -> None:
        await self._store.put(slug, dict(data), collection=COLLECTION)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def generate_mentor_code() -> str:
    """Generate a personal mentor access code (MNT-XXXX-XXXX-XXXX, 60 bits of entropy)."""
    groups = ["".join(secrets.choice(CODE_ALPHABET) for _ in range(4)) for _ in range(3)]
    return f"MNT-{'-'.join(groups)}"


def normalize_mentor_code(raw: str) -> str:
    """Strip whitespace, uppercase, and collapse any interior spaces."""
    return re.sub(r"\s+", "", str(raw or "").strip().upper())


def slugify_mentor(name: str, taken: Collection[str] = ()) -> str:
    """Create a lowercase ASCII slug matching [a-z0-9][a-z0-9-]{0,30}, avoiding collisions."""
    ascii_name = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode("ascii").lower()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    base = base[:31].strip("-")
    if not base or not _SLUG_RE.fullmatch(base):
        base = "mentor"
    used = {str(s).strip().lower() for s in taken}
    if base not in used:
        return base
    n = 2
    while True:
        suffix = f"-{n}"
        prefix = base[: 31 - len(suffix)].rstrip("-") or "m"
        candidate = f"{prefix}{suffix}"
        if candidate not in used:
            return candidate
        n += 1


def code_status(rec: dict[str, Any] | None) -> str:
    """Return 'unused', 'web_only', 'used', or 'revoked' for a mentor record."""
    if not rec:
        return "revoked"
    has_code = bool(str(rec.get("code") or "").strip())
    web_used = bool(rec.get("code_web_used", False))
    ai_used = bool(rec.get("code_ai_used", False))
    ai_connected = bool(rec.get("ai_connected", False))
    if has_code and not ai_used:
        return "web_only" if web_used else "unused"
    if ai_connected:
        return "used"
    return "revoked"


def _access_version(rec: dict[str, Any] | None) -> int:
    if not rec:
        return 0
    raw = rec.get("access_version", rec.get("code_version", 1))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 1


class MentorStore:
    """Registry of mentors, their one-time personal codes, access versions, and live full-access flags.

    Maintains a thread-safe in-memory snapshot so synchronous code (such as Brain.team) can read
    current mentors without awaiting network I/O.
    """

    def __init__(self, store: AsyncKeyValue | None = None, *, ttl: float = 2.0) -> None:
        self._store = store
        self._ttl = ttl
        self._lock = threading.RLock()
        self._mutation_lock = asyncio.Lock()
        self._records: dict[str, dict[str, Any]] = {}
        self._loaded_at: float = 0.0
        self._loaded: bool = False

    @staticmethod
    def code_status(rec: dict[str, Any] | None) -> str:
        return code_status(rec)

    async def refresh(self, *, force: bool = False) -> dict[str, dict[str, Any]]:
        if self._store is None:
            return self.snapshot()
        with self._lock:
            if self._loaded and not force and (time.monotonic() - self._loaded_at) < self._ttl:
                return {k: dict(v) for k, v in self._records.items()}
        raw = await self._store.get(MENTORS_KEY, collection=MENTORS_COLLECTION)
        mentors_raw = raw.get("mentors") if isinstance(raw, dict) else None
        records: dict[str, dict[str, Any]] = (
            {str(k): dict(v) for k, v in mentors_raw.items() if isinstance(v, dict)}
            if isinstance(mentors_raw, dict)
            else {}
        )
        with self._lock:
            self._records = records
            self._loaded = True
            self._loaded_at = time.monotonic()
            return {k: dict(v) for k, v in self._records.items()}

    async def _save(self, records: dict[str, dict[str, Any]]) -> None:
        payload = {"mentors": {k: dict(v) for k, v in records.items()}}
        if self._store is not None:
            await self._store.put(MENTORS_KEY, payload, collection=MENTORS_COLLECTION)
        with self._lock:
            self._records = {k: dict(v) for k, v in records.items()}
            self._loaded = True
            self._loaded_at = time.monotonic()

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._records.items()}

    def _member_from_record(self, slug: str, rec: dict[str, Any], base_team: Team) -> Member | None:
        static = base_team.by_slug(slug)
        if static is not None:
            if not static.mentor:
                return None
            return replace(static, full_access=bool(rec.get("full_access", static.full_access)))
        if rec.get("source") == "env":
            return None
        return Member(
            name=str(rec.get("name") or slug),
            email="",
            slug=slug,
            admin=False,
            role="mentor",
            full_access=bool(rec.get("full_access", False)),
        )

    def _format_entry(
        self, slug: str, rec: dict[str, Any] | None, static: Member | None
    ) -> dict[str, Any]:
        version = _access_version(rec)
        if static is not None:
            return {
                "slug": static.slug,
                "name": static.name,
                "note": str(rec.get("note", "")) if rec else "",
                "source": "env",
                "email": static.email,
                "has_email": bool(static.email),
                "code": str(rec.get("code", "")) if rec else "",
                "code_web_used": bool(rec.get("code_web_used", False)) if rec else False,
                "code_ai_used": bool(rec.get("code_ai_used", False)) if rec else False,
                "ai_connected": bool(rec.get("ai_connected", False)) if rec else False,
                "code_version": version,
                "access_version": version,
                "status": code_status(rec),
                "full_access": bool(rec.get("full_access", static.full_access)) if rec else static.full_access,
                "created_at": str(rec.get("created_at", "")) if rec else "",
                "updated_at": str(rec.get("updated_at", "")) if rec else "",
            }
        assert rec is not None
        return {
            "slug": slug,
            "name": str(rec.get("name") or slug),
            "note": str(rec.get("note", "")),
            "source": "settings",
            "email": "",
            "has_email": False,
            "code": str(rec.get("code", "")),
            "code_web_used": bool(rec.get("code_web_used", False)),
            "code_ai_used": bool(rec.get("code_ai_used", False)),
            "ai_connected": bool(rec.get("ai_connected", False)),
            "code_version": version,
            "access_version": version,
            "status": code_status(rec),
            "full_access": bool(rec.get("full_access", False)),
            "created_at": str(rec.get("created_at", "")),
            "updated_at": str(rec.get("updated_at", "")),
        }

    def merge_team(self, base_team: Team) -> Team:
        """Synchronously merge snapshot mentors and full_access overrides into base_team."""
        snap = self.snapshot()
        base_slugs = {m.slug for m in base_team.members}
        members: list[Member] = []
        for m in base_team.members:
            if m.mentor and m.slug in snap:
                rec = snap[m.slug]
                members.append(replace(m, full_access=bool(rec.get("full_access", m.full_access))))
            else:
                members.append(m)
        for slug, rec in sorted(snap.items(), key=lambda kv: (str(kv[1].get("name", "")).lower(), kv[0])):
            if rec.get("source") == "env" or slug in base_slugs:
                continue
            members.append(
                Member(
                    name=str(rec.get("name") or slug),
                    email="",
                    slug=slug,
                    admin=False,
                    role="mentor",
                    full_access=bool(rec.get("full_access", False)),
                )
            )
        return Team(tuple(members))

    async def list_mentors(self, base_team: Team, *, force: bool = True) -> list[dict[str, Any]]:
        records = await self.refresh(force=force)
        base_slugs = {m.slug for m in base_team.members}
        entries: list[dict[str, Any]] = []
        for m in base_team.members:
            if m.mentor:
                entries.append(self._format_entry(m.slug, records.get(m.slug), m))
        for slug, rec in records.items():
            if rec.get("source") == "env" or slug in base_slugs:
                continue
            entries.append(self._format_entry(slug, rec, None))
        return sorted(entries, key=lambda item: (item["name"].lower(), item["slug"]))

    async def add_mentor(
        self, name: str, note: str = "", full_access: bool = False, *, base_team: Team
    ) -> dict[str, Any]:
        clean_name = " ".join(str(name or "").split())
        if not clean_name:
            raise RuleError("Give the mentor's name.")
        if "<" in clean_name or ">" in clean_name:
            raise RuleError("Mentor names cannot contain '<' or '>'.")
        if len(clean_name) > 80:
            raise RuleError("Keep the mentor's name under 80 characters.")
        clean_note = " ".join(str(note or "").split())
        if len(clean_note) > 200:
            raise RuleError("Keep the note under 200 characters.")

        async with self._mutation_lock:
            records = await self.refresh(force=True)
            taken = {m.slug for m in base_team.members} | set(records.keys())
            slug = slugify_mentor(clean_name, taken=taken)
            existing_codes = {normalize_mentor_code(str(r.get("code") or "")) for r in records.values()}
            code = generate_mentor_code()
            while code in existing_codes:
                code = generate_mentor_code()
            now = _now_iso()
            rec: dict[str, Any] = {
                "slug": slug,
                "name": clean_name,
                "note": clean_note,
                "source": "settings",
                "code": code,
                "code_web_used": False,
                "code_ai_used": False,
                "ai_connected": False,
                "code_version": 1,
                "access_version": 1,
                "full_access": bool(full_access),
                "created_at": now,
                "updated_at": now,
            }
            next_records = {**records, slug: rec}
            await self._save(next_records)
            return {**rec, "status": code_status(rec)}

    def _resolve_target(
        self, slug: str, records: dict[str, dict[str, Any]], base_team: Team
    ) -> tuple[str, dict[str, Any] | None, Member | None]:
        key = (slug or "").strip().lower()
        if not key:
            raise RuleError("Choose a mentor first.")
        static = base_team.by_slug(key)
        if static is not None and not static.mentor:
            raise RuleError(f"{static.name} is a teammate, not a mentor.")
        existing = records.get(key)
        if existing is None:
            if static is None:
                raise RuleError(f"There is no mentor {slug!r}.")
        elif existing.get("source") == "env" and static is None:
            raise RuleError(f"There is no mentor {slug!r}.")
        return key, existing, static

    async def regenerate_code(
        self, slug: str, *, base_team: Team, revoke_existing: bool = False
    ) -> dict[str, Any]:
        async with self._mutation_lock:
            records = await self.refresh(force=True)
            key, existing, static = self._resolve_target(slug, records, base_team)
            now = _now_iso()
            existing_codes = {normalize_mentor_code(str(r.get("code") or "")) for r in records.values()}
            new_code = generate_mentor_code()
            while new_code in existing_codes:
                new_code = generate_mentor_code()
            if existing is None:
                assert static is not None
                rec: dict[str, Any] = {
                    "slug": static.slug,
                    "name": static.name,
                    "note": "",
                    "source": "env",
                    "code": new_code,
                    "code_web_used": False,
                    "code_ai_used": False,
                    "ai_connected": False,
                    "code_version": 1,
                    "access_version": 1,
                    "full_access": bool(static.full_access),
                    "created_at": now,
                    "updated_at": now,
                }
            else:
                prev_ver = _access_version(existing)
                if revoke_existing:
                    next_ver = prev_ver + 1
                    ai_connected = False
                else:
                    next_ver = prev_ver if prev_ver > 0 else 1
                    ai_connected = bool(existing.get("ai_connected", False))
                rec = {
                    **existing,
                    "code": new_code,
                    "code_web_used": False,
                    "code_ai_used": False,
                    "ai_connected": ai_connected,
                    "code_version": next_ver,
                    "access_version": next_ver,
                    "updated_at": now,
                }
                if static is not None:
                    rec["name"] = static.name
                    rec["source"] = "env"
            next_records = {**records, key: rec}
            await self._save(next_records)
            return {**rec, "status": code_status(rec)}

    async def revoke_code(self, slug: str, *, base_team: Team) -> dict[str, Any]:
        async with self._mutation_lock:
            records = await self.refresh(force=True)
            key, existing, static = self._resolve_target(slug, records, base_team)
            now = _now_iso()
            if existing is None:
                assert static is not None
                rec: dict[str, Any] = {
                    "slug": static.slug,
                    "name": static.name,
                    "note": "",
                    "source": "env",
                    "code": "",
                    "code_web_used": True,
                    "code_ai_used": True,
                    "ai_connected": False,
                    "code_version": 1,
                    "access_version": 1,
                    "full_access": bool(static.full_access),
                    "created_at": now,
                    "updated_at": now,
                }
            else:
                next_ver = _access_version(existing) + 1
                rec = {
                    **existing,
                    "code": "",
                    "code_web_used": True,
                    "code_ai_used": True,
                    "ai_connected": False,
                    "code_version": next_ver,
                    "access_version": next_ver,
                    "updated_at": now,
                }
                if static is not None:
                    rec["name"] = static.name
                    rec["source"] = "env"
            next_records = {**records, key: rec}
            await self._save(next_records)
            return {**rec, "status": code_status(rec)}

    revoke_access = revoke_code

    async def set_full_access(self, slug: str, full_access: bool, *, base_team: Team) -> dict[str, Any]:
        async with self._mutation_lock:
            records = await self.refresh(force=True)
            key, existing, static = self._resolve_target(slug, records, base_team)
            now = _now_iso()
            if existing is None:
                assert static is not None
                rec: dict[str, Any] = {
                    "slug": static.slug,
                    "name": static.name,
                    "note": "",
                    "source": "env",
                    "code": "",
                    "code_web_used": False,
                    "code_ai_used": False,
                    "ai_connected": False,
                    "code_version": 0,
                    "access_version": 0,
                    "full_access": bool(full_access),
                    "created_at": now,
                    "updated_at": now,
                }
            else:
                ver = _access_version(existing)
                rec = {
                    **existing,
                    "code_web_used": bool(existing.get("code_web_used", False)),
                    "code_ai_used": bool(existing.get("code_ai_used", False)),
                    "ai_connected": bool(existing.get("ai_connected", False)),
                    "code_version": ver,
                    "access_version": ver,
                    "full_access": bool(full_access),
                    "updated_at": now,
                }
                if static is not None:
                    rec["name"] = static.name
                    rec["source"] = "env"
            next_records = {**records, key: rec}
            await self._save(next_records)
            return {**rec, "status": code_status(rec)}

    async def remove_mentor(self, slug: str, *, base_team: Team) -> None:
        async with self._mutation_lock:
            records = await self.refresh(force=True)
            key = (slug or "").strip().lower()
            static = base_team.by_slug(key)
            if static is not None:
                raise RuleError(
                    "This mentor is configured in TEAM_JSON. Revoke their code here, or remove them from TEAM_JSON."
                )
            if key not in records:
                raise RuleError(f"There is no mentor {slug!r}.")
            if records[key].get("source") == "env":
                raise RuleError(
                    "This mentor is configured in TEAM_JSON. Revoke their code here, or remove them from TEAM_JSON."
                )
            next_records = {k: v for k, v in records.items() if k != key}
            await self._save(next_records)

    async def claim_web_code(
        self, raw_code: str, *, base_team: Team
    ) -> tuple[Member, dict[str, Any]] | None:
        norm = normalize_mentor_code(raw_code)
        if not _CODE_RE.fullmatch(norm):
            return None
        async with self._mutation_lock:
            records = await self.refresh(force=True)
            matched_slug: str | None = None
            matched_rec: dict[str, Any] | None = None
            for slug, rec in records.items():
                rec_code = normalize_mentor_code(str(rec.get("code") or ""))
                if not rec_code:
                    continue
                if bool(rec.get("code_web_used", False)) or bool(rec.get("code_ai_used", False)):
                    continue
                if secrets.compare_digest(rec_code, norm):
                    matched_slug = slug
                    matched_rec = rec
            if matched_slug is None or matched_rec is None:
                return None
            member = self._member_from_record(matched_slug, matched_rec, base_team)
            if member is None:
                return None
            ver = _access_version(matched_rec)
            if ver <= 0:
                ver = 1
            updated = {
                **matched_rec,
                "code_web_used": True,
                "code_ai_used": bool(matched_rec.get("code_ai_used", False)),
                "ai_connected": bool(matched_rec.get("ai_connected", False)),
                "code_version": ver,
                "access_version": ver,
                "updated_at": _now_iso(),
            }
            next_records = {**records, matched_slug: updated}
            await self._save(next_records)
            rec_out = {**updated, "name": member.name, "status": code_status(updated)}
            return member, rec_out

    async def authenticate_code(
        self, raw_code: str, *, base_team: Team
    ) -> tuple[Member, dict[str, Any]] | None:
        return await self.claim_web_code(raw_code, base_team=base_team)

    async def consume_ai_code(
        self, raw_code: str, *, base_team: Team
    ) -> tuple[Member, dict[str, Any]] | None:
        norm = normalize_mentor_code(raw_code)
        if not _CODE_RE.fullmatch(norm):
            return None
        async with self._mutation_lock:
            records = await self.refresh(force=True)
            matched_slug: str | None = None
            matched_rec: dict[str, Any] | None = None
            for slug, rec in records.items():
                rec_code = normalize_mentor_code(str(rec.get("code") or ""))
                if not rec_code or bool(rec.get("code_ai_used", False)):
                    continue
                if secrets.compare_digest(rec_code, norm):
                    matched_slug = slug
                    matched_rec = rec
            if matched_slug is None or matched_rec is None:
                return None
            member = self._member_from_record(matched_slug, matched_rec, base_team)
            if member is None:
                return None
            ver = _access_version(matched_rec)
            if ver <= 0:
                ver = 1
            updated = {
                **matched_rec,
                "code": "",
                "code_web_used": True,
                "code_ai_used": True,
                "ai_connected": True,
                "code_version": ver,
                "access_version": ver,
                "updated_at": _now_iso(),
            }
            next_records = {**records, matched_slug: updated}
            await self._save(next_records)
            rec_out = {**updated, "name": member.name, "status": code_status(updated)}
            return member, rec_out

    async def consume_session_ai_code(
        self, slug: str, access_version: int, *, base_team: Team
    ) -> tuple[Member, dict[str, Any]] | None:
        key = (slug or "").strip().lower()
        if not key:
            return None
        try:
            expected_version = int(access_version)
        except (TypeError, ValueError):
            return None
        if expected_version <= 0:
            return None
        async with self._mutation_lock:
            records = await self.refresh(force=True)
            rec = records.get(key)
            if rec is None:
                return None
            if _access_version(rec) != expected_version:
                return None
            if not str(rec.get("code") or "").strip() or bool(rec.get("code_ai_used", False)):
                return None
            member = self._member_from_record(key, rec, base_team)
            if member is None:
                return None
            updated = {
                **rec,
                "code": "",
                "code_web_used": True,
                "code_ai_used": True,
                "ai_connected": True,
                "code_version": expected_version,
                "access_version": expected_version,
                "updated_at": _now_iso(),
            }
            next_records = {**records, key: updated}
            await self._save(next_records)
            rec_out = {**updated, "name": member.name, "status": code_status(updated)}
            return member, rec_out

    async def resolve_session_mentor(
        self, slug: str, access_version: int, *, base_team: Team, force: bool = False
    ) -> Member | None:
        key = (slug or "").strip().lower()
        if not key:
            return None
        try:
            expected_version = int(access_version)
        except (TypeError, ValueError):
            return None
        if expected_version <= 0:
            return None
        records = await self.refresh(force=force)
        rec = records.get(key)
        if rec is None:
            return None
        if _access_version(rec) != expected_version:
            return None
        if code_status(rec) == "revoked":
            return None
        return self._member_from_record(key, rec, base_team)

    async def verify_token_mentor(
        self, slug: str, access_version: int, *, base_team: Team, force: bool = False
    ) -> Member | None:
        key = (slug or "").strip().lower()
        if not key:
            return None
        try:
            expected_version = int(access_version)
        except (TypeError, ValueError):
            return None
        if expected_version <= 0:
            return None
        records = await self.refresh(force=force)
        rec = records.get(key)
        if rec is None or not bool(rec.get("ai_connected", False)):
            return None
        if _access_version(rec) != expected_version:
            return None
        return self._member_from_record(key, rec, base_team)

    async def live_member(self, member: Member, *, base_team: Team) -> Member:
        if not member.mentor:
            return member
        records = await self.refresh(force=False)
        rec = records.get(member.slug)
        if rec is None:
            static = base_team.by_slug(member.slug)
            return static if (static is not None and static.mentor) else member
        return replace(member, full_access=bool(rec.get("full_access", member.full_access)))

    async def record_for(
        self, slug: str, *, base_team: Team, force: bool = False
    ) -> dict[str, Any] | None:
        key = (slug or "").strip().lower()
        if not key:
            return None
        records = await self.refresh(force=force)
        static = base_team.by_slug(key)
        rec = records.get(key)
        if static is not None:
            if not static.mentor:
                return None
            return self._format_entry(static.slug, rec, static)
        if rec is None or rec.get("source") == "env":
            return None
        return self._format_entry(key, rec, None)


def build_mentor_store(store: AsyncKeyValue | None, encryption_key: str = "") -> MentorStore:
    """Build a MentorStore, encrypting mentor codes at rest when backed by a store."""
    if store is None:
        return MentorStore(None)
    from cryptography.fernet import Fernet
    from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

    wrapped = FernetEncryptionWrapper(key_value=store, fernet=Fernet(encryption_key))
    return MentorStore(wrapped)
