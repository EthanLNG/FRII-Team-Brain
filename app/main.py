"""The ASGI app: the MCP server at /mcp and the website everywhere else.

Run locally:   BRAIN_DEV_MODE=1 REPO_URL=<path to a git repo> TEAM_JSON='[...]' uvicorn app.main:app
In production, Cloud Run sets the settings from environment variables and Secret Manager.
"""

from __future__ import annotations

import logging
import subprocess
import threading

# Only light modules up here: create_app starts fetching the brain before the heavy ones load.
from .config import Settings, load_settings
from .repo import GitError, GitRepo

log = logging.getLogger(__name__)


def build_store(settings: Settings):
    from key_value.aio.stores.firestore import (
        FirestoreStore,
        FirestoreV1CollectionSanitizationStrategy,
        FirestoreV1KeySanitizationStrategy,
    )

    return FirestoreStore(
        project=settings.gcp_project or None,
        database=settings.firestore_database,
        default_collection="mcp-oauth",
        key_sanitization_strategy=FirestoreV1KeySanitizationStrategy(),
        collection_sanitization_strategy=FirestoreV1CollectionSanitizationStrategy(),
    )


def _clone_early(repo: GitRepo) -> None:
    try:
        repo.ensure()
    except (GitError, OSError, subprocess.SubprocessError) as exc:  # the warm-up and the first request try again
        log.error("early clone failed: %s", exc)


def create_app(settings: Settings | None = None):
    settings = settings or load_settings()
    logging.basicConfig(level=logging.INFO)
    # With GitHub's push notices set up, reads don't wait for GitHub (see app/repo.py).
    repo = GitRepo(
        settings.repo_url,
        settings.repo_dir,
        settings.branch,
        settings.deploy_key,
        wait_for_github=not settings.github_webhook_secret,
        committer_name=settings.brain_name,
    )
    # On a cold start, clone the brain from GitHub while the libraries below load, not after them.
    threading.Thread(target=_clone_early, args=(repo,), name="early-clone", daemon=True).start()

    from contextlib import AsyncExitStack, asynccontextmanager

    from cryptography.fernet import Fernet
    from key_value.aio.stores.memory import MemoryStore
    from key_value.aio.wrappers.encryption import FernetEncryptionWrapper
    from starlette.middleware import Middleware
    from starlette.middleware.sessions import SessionMiddleware
    from starlette.routing import Route

    from .brain import Brain
    from .mcp_server import build_mcp, build_mentor_mcp
    from .mentor_oauth import MentorOAuthProvider
    from .portal import register_portal
    from .state import KeyValuePersonState, MemoryPersonState, build_mentor_store

    store = None if settings.dev_mode else build_store(settings)
    people = MemoryPersonState() if store is None else KeyValuePersonState(store)
    mentors = build_mentor_store(store, settings.storage_encryption_key)
    brain = Brain(settings, repo, people, mentors=mentors)
    mcp = build_mcp(settings, brain, store)
    mentor_oauth_store = (
        FernetEncryptionWrapper(key_value=store, fernet=Fernet(settings.storage_encryption_key))
        if store is not None
        else MemoryStore()
    )
    mentor_auth = MentorOAuthProvider(
        settings, mentors, mentor_oauth_store, brand_name=settings.brain_name
    )
    mentor_mcp = build_mentor_mcp(settings, brain, mentor_auth)
    mentor_mcp_app = mentor_mcp.http_app(path="/mentor/mcp", stateless_http=True)
    register_portal(mcp, brain, settings)

    class _MentorMCPDispatch:
        """Dispatch /mentor/mcp requests to the mentor FastMCP app with isolated auth scope."""

        def __init__(self, target_app) -> None:
            self._target = target_app

        async def __call__(self, scope, receive, send) -> None:
            sub_scope = dict(scope)
            sub_scope["path"] = "/mentor/mcp"
            sub_scope["raw_path"] = b"/mentor/mcp"
            sub_scope.pop("route", None)
            sub_scope.pop("path_params", None)
            sub_scope.pop("user", None)
            sub_scope.pop("auth", None)
            await self._target(sub_scope, receive, send)

    middleware = [
        Middleware(
            SessionMiddleware,
            secret_key=settings.session_secret,
            session_cookie="team_brain",
            max_age=90 * 24 * 3600,
            same_site="lax",
            https_only=not settings.dev_mode,
        ),
    ]
    app = mcp.http_app(path="/mcp", stateless_http=True, middleware=middleware)

    mentor_dispatch = _MentorMCPDispatch(mentor_mcp_app)
    mentor_routes = [
        *mentor_auth.get_routes(mcp_path="/mentor/mcp"),
        Route("/mentor/mcp", endpoint=mentor_dispatch, methods=["GET", "POST", "DELETE", "OPTIONS"]),
        Route("/mentor/mcp/", endpoint=mentor_dispatch, methods=["GET", "POST", "DELETE", "OPTIONS"]),
    ]
    insert_at = next(
        (i + 1 for i, route in enumerate(app.router.routes) if getattr(route, "path", None) == "/mcp"),
        len(app.router.routes),
    )
    app.router.routes[insert_at:insert_at] = mentor_routes

    orig_lifespan = app.router.lifespan_context
    mentor_lifespan = mentor_mcp_app.router.lifespan_context

    @asynccontextmanager
    async def combined_lifespan(starlette_app):
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(orig_lifespan(starlette_app))
            await stack.enter_async_context(mentor_lifespan(mentor_mcp_app))
            try:
                await mentors.refresh(force=True)
            except Exception as exc:  # noqa: BLE001 - retry on first request if backend is unavailable
                log.warning("initial mentor refresh failed: %s", exc)
            yield

    app.router.lifespan_context = combined_lifespan
    app.state.brain = brain
    app.state.mentors = mentors
    app.state.mentor_oauth = mentor_auth
    return app


def __getattr__(name: str):
    # `uvicorn app.main:app` builds the app on first access, so tests can import this module freely.
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
