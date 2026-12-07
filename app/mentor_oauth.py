"""OAuth 2.1 Authorization Server for mentors authenticating with one-time codes.

Issues opaque, revocable OAuth access and refresh tokens after a mentor redeems
their personal one-time code on /mentor-oauth/login. Once redeemed, the mentor
code is permanently burned while the connected AI agent keeps working until the
admin revokes the mentor's access.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from typing import Any
from urllib.parse import urlsplit

from fastmcp.server.auth import AccessToken, OAuthProvider
from fastmcp.server.auth.auth import TokenHandler as FastMCPTokenHandler
from key_value.aio.protocols import AsyncKeyValue
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.revoke import RevocationErrorResponse
from mcp.server.auth.json_response import PydanticJSONResponse
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import (
    _body_limited,
    _cors,
    build_metadata,
    cors_middleware,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route, request_response

from .auth import CONSENT_CSP, TEMPLATES, welcome_response
from .config import Settings
from .state import MentorStore, RateLimiter, client_ip
from .ui import icon

NATIVE_CALLBACK_SCHEMES = frozenset(
    {
        "claude",
        "cursor",
        "codex",
        "vscode",
        "vscode-insiders",
        "gemini",
        "antigravity",
    }
)
WELCOME_CALLBACK_SCHEMES = frozenset({"http", "https", *NATIVE_CALLBACK_SCHEMES})
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})

LOGIN_SECURITY_HEADERS = {
    "Content-Security-Policy": CONSENT_CSP,
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


class MentorAuthCode(AuthorizationCode):
    slug: str
    access_version: int


class MentorRefreshToken(RefreshToken):
    slug: str
    access_version: int


class _MentorRevocationHandler:
    """RFC 7009 revocation handler supporting both public (none) and confidential clients."""

    def __init__(
        self,
        provider: MentorOAuthProvider,
        client_authenticator: ClientAuthenticator,
    ) -> None:
        self.provider = provider
        self.client_authenticator = client_authenticator

    async def handle(self, request: Request) -> Response:
        try:
            client = await self.client_authenticator.authenticate_request(request)
        except AuthenticationError as exc:
            return PydanticJSONResponse(
                status_code=401,
                content=RevocationErrorResponse(
                    error="unauthorized_client",
                    error_description=exc.message,
                ),
            )

        form_data = await request.form()
        raw_token = str(form_data.get("token") or "").strip()
        if not raw_token:
            return PydanticJSONResponse(
                status_code=400,
                content=RevocationErrorResponse(
                    error="invalid_request",
                    error_description="token is required",
                ),
            )
        hint = str(form_data.get("token_type_hint") or "").strip()
        if hint and hint not in ("access_token", "refresh_token"):
            return PydanticJSONResponse(
                status_code=400,
                content=RevocationErrorResponse(
                    error="invalid_request",
                    error_description="token_type_hint must be access_token or refresh_token",
                ),
            )

        loaders = [
            lambda t: self.provider.load_access_token(t),
            lambda t: self.provider.load_refresh_token(client, t),
        ]
        if hint == "refresh_token":
            loaders.reverse()

        found: AccessToken | MentorRefreshToken | None = None
        for loader in loaders:
            found = await loader(raw_token)
            if found is not None:
                break

        if found is not None and found.client_id == client.client_id:
            await self.provider.revoke_token(found)

        return Response(
            status_code=200,
            headers={
                "Cache-Control": "no-store",
                "Pragma": "no-cache",
            },
        )


def _validate_redirect_uri(uri: str) -> None:
    parsed = urlsplit(str(uri))
    if not parsed.scheme:
        raise RegistrationError(
            error="invalid_redirect_uri",
            error_description=f"Redirect URI must include a scheme: {uri}",
        )
    if parsed.fragment:
        raise RegistrationError(
            error="invalid_redirect_uri",
            error_description="Redirect URI must not contain a fragment.",
        )
    scheme = parsed.scheme.lower()
    if scheme == "https":
        if not parsed.hostname:
            raise RegistrationError(
                error="invalid_redirect_uri",
                error_description=f"HTTPS redirect URI must include a host: {uri}",
            )
        return
    if scheme == "http":
        if parsed.hostname in LOOPBACK_HOSTS:
            return
        raise RegistrationError(
            error="invalid_redirect_uri",
            error_description="HTTP redirect URIs are only allowed for localhost or 127.0.0.1.",
        )
    if scheme in NATIVE_CALLBACK_SCHEMES:
        return
    raise RegistrationError(
        error="invalid_redirect_uri",
        error_description=f"Unsupported redirect URI scheme: {parsed.scheme}",
    )


class MentorOAuthProvider(OAuthProvider):
    """OAuth 2.1 provider mounted under /mentor-oauth protecting /mentor/mcp."""

    CLIENTS_COLLECTION = "mentor-oauth-clients"
    TXNS_COLLECTION = "mentor-oauth-txns"
    CODES_COLLECTION = "mentor-oauth-codes"
    TOKENS_COLLECTION = "mentor-oauth-tokens"
    REFRESH_COLLECTION = "mentor-oauth-refresh"

    PREFIX = "/mentor-oauth"
    CLIENT_TTL = 90 * 24 * 3600
    TXN_TTL = 10 * 60
    CODE_TTL = 5 * 60
    TOKEN_TTL = 90 * 24 * 3600
    REFRESH_TTL = 90 * 24 * 3600
    MAX_LOGIN_ATTEMPTS = 5

    def __init__(
        self,
        settings: Settings,
        mentors: MentorStore,
        store: AsyncKeyValue,
        *,
        base_url: str | None = None,
        issuer_url: str | None = None,
        resource_base_url: str | None = None,
        brand_name: str | None = None,
    ) -> None:
        self.settings = settings
        self._dev_mode = bool(settings.dev_mode)
        self.mentors = mentors
        self.base_team = settings.team
        self.brand_name = (brand_name or "").strip() or settings.brain_name
        self._store = store
        self._token_lock = asyncio.Lock()
        self._login_limiter = RateLimiter(20, 300)
        self._register_limiter = RateLimiter(30, 600)
        self._authorize_limiter = RateLimiter(30, 600)

        root_url = (resource_base_url or settings.base_url).rstrip("/")
        oauth_base = (base_url or f"{root_url}{self.PREFIX}").rstrip("/")
        oauth_issuer = (issuer_url or oauth_base).rstrip("/")

        super().__init__(
            base_url=oauth_base,
            issuer_url=oauth_issuer,
            resource_base_url=root_url,
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=["mentor"],
                default_scopes=["mentor"],
            ),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=["mentor"],
        )

    # -- Dynamic Client Registration ------------------------------------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if not client_id:
            return None
        data = await self._store.get(client_id, collection=self.CLIENTS_COLLECTION)
        if not isinstance(data, dict):
            return None
        return OAuthClientInformationFull.model_validate(data)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not client_info.redirect_uris:
            raise RegistrationError(
                error="invalid_redirect_uri",
                error_description="At least one redirect_uri is required.",
            )
        for uri in client_info.redirect_uris:
            _validate_redirect_uri(str(uri))
        await self._store.put(
            client_info.client_id,
            client_info.model_dump(mode="json"),
            collection=self.CLIENTS_COLLECTION,
            ttl=self.CLIENT_TTL,
        )

    # -- Authorization Flow ---------------------------------------------------------------

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        txn_id = secrets.token_urlsafe(24)
        scopes = list(params.scopes) if params.scopes else ["mentor"]
        record = {
            "txn_id": txn_id,
            "client_id": client.client_id,
            "client_name": client.client_name or client.client_id,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": bool(params.redirect_uri_provided_explicitly),
            "state": params.state,
            "code_challenge": params.code_challenge,
            "scopes": scopes,
            "resource": params.resource,
            "created_at": time.time(),
            "attempts": 0,
        }
        await self._store.put(
            txn_id,
            record,
            collection=self.TXNS_COLLECTION,
            ttl=self.TXN_TTL,
        )
        return f"{str(self.base_url).rstrip('/')}/login?txn={txn_id}"

    async def _load_txn(self, txn_id: str) -> dict[str, Any] | None:
        if not txn_id:
            return None
        data = await self._store.get(txn_id, collection=self.TXNS_COLLECTION)
        if not isinstance(data, dict):
            return None
        created_at = float(data.get("created_at") or 0)
        if time.time() - created_at > self.TXN_TTL:
            await self._store.delete(txn_id, collection=self.TXNS_COLLECTION)
            return None
        return data

    async def _signed_in_mentor_with_unclaimed_code(
        self, request: Request
    ) -> dict[str, Any] | None:
        mslug = request.session.get("mentor_slug")
        mver = request.session.get("mentor_code_version")
        if not mslug or mver is None:
            return None
        member = await self.mentors.resolve_session_mentor(
            str(mslug), mver, base_team=self.base_team, force=True
        )
        if member is None:
            return None
        rec = await self.mentors.record_for(member.slug, base_team=self.base_team, force=True)
        if not rec:
            return None
        if rec.get("code") and not rec.get("code_ai_used"):
            return rec
        return None

    def _render_login(
        self,
        txn: dict[str, Any],
        csrf_token: str,
        signed_in_mentor: dict[str, Any] | None,
        *,
        error: str = "",
        status_code: int = 200,
    ) -> HTMLResponse:
        from .portal import ASSET_VERSION

        html = TEMPLATES.get_template("mentor_oauth_login.html").render(
            asset_version=ASSET_VERSION,
            icon=icon,
            brand_name=self.brand_name,
            txn_id=txn["txn_id"],
            csrf_token=csrf_token,
            client_name=txn.get("client_name") or txn["client_id"],
            redirect_uri=txn["redirect_uri"],
            signed_in_mentor=signed_in_mentor,
            error=error,
        )
        return HTMLResponse(html, status_code=status_code, headers=LOGIN_SECURITY_HEADERS)

    async def _handle_login(self, request: Request) -> Response:
        if request.method == "GET":
            txn_id = (request.query_params.get("txn") or "").strip()
            txn = await self._load_txn(txn_id)
            if txn is None:
                return PlainTextResponse(
                    "Authorization session expired or not found. Start connecting again from your AI app.",
                    status_code=400,
                    headers=LOGIN_SECURITY_HEADERS,
                )
            csrf_token = secrets.token_urlsafe(32)
            request.session["mentor_oauth_csrf"] = csrf_token
            signed_in_mentor = await self._signed_in_mentor_with_unclaimed_code(request)
            return self._render_login(txn, csrf_token, signed_in_mentor)

        if not self._login_limiter.allow(client_ip(request)):
            return PlainTextResponse(
                "Too many sign-in attempts. Please wait a few minutes and try again.",
                status_code=429,
                headers=LOGIN_SECURITY_HEADERS,
            )

        form = await request.form()
        txn_id = str(form.get("txn") or "").strip()
        csrf_token = str(form.get("csrf_token") or "")
        action = str(form.get("action") or "approve").strip().lower()
        use_session = str(form.get("use_session") or "").strip()
        code = str(form.get("code") or "")

        txn = await self._load_txn(txn_id)
        if txn is None:
            return PlainTextResponse(
                "Authorization session expired or not found. Start connecting again from your AI app.",
                status_code=400,
                headers=LOGIN_SECURITY_HEADERS,
            )

        expected_csrf = str(request.session.get("mentor_oauth_csrf") or "")
        if not expected_csrf or not csrf_token or not secrets.compare_digest(expected_csrf, csrf_token):
            return PlainTextResponse(
                "Invalid or missing security token. Please start connecting again from your AI app.",
                status_code=400,
                headers=LOGIN_SECURITY_HEADERS,
            )

        if action == "deny":
            await self._store.delete(txn_id, collection=self.TXNS_COLLECTION)
            request.session.pop("mentor_oauth_csrf", None)
            deny_url = construct_redirect_uri(
                txn["redirect_uri"],
                error="access_denied",
                error_description="Mentor canceled sign-in.",
                state=txn.get("state"),
            )
            return RedirectResponse(
                deny_url,
                status_code=302,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )

        hit = None
        if use_session == "1":
            mslug = request.session.get("mentor_slug")
            mver = request.session.get("mentor_code_version")
            if mslug and mver is not None:
                hit = await self.mentors.consume_session_ai_code(
                    str(mslug), mver, base_team=self.base_team
                )
        else:
            hit = await self.mentors.consume_ai_code(code, base_team=self.base_team)

        if hit is None:
            if not self._dev_mode:
                await asyncio.sleep(0.35)
            attempts = int(txn.get("attempts") or 0) + 1
            if attempts >= self.MAX_LOGIN_ATTEMPTS:
                await self._store.delete(txn_id, collection=self.TXNS_COLLECTION)
                request.session.pop("mentor_oauth_csrf", None)
                return PlainTextResponse(
                    "Too many invalid mentor code attempts. Start connecting again from your AI app.",
                    status_code=401,
                    headers=LOGIN_SECURITY_HEADERS,
                )
            txn["attempts"] = attempts
            remaining = max(1, int(self.TXN_TTL - (time.time() - float(txn.get("created_at") or time.time()))))
            await self._store.put(
                txn_id,
                txn,
                collection=self.TXNS_COLLECTION,
                ttl=remaining,
            )
            signed_in_mentor = await self._signed_in_mentor_with_unclaimed_code(request)
            return self._render_login(
                txn,
                expected_csrf,
                signed_in_mentor,
                error="That one-time mentor code is invalid or has already been used. Ask the admin for a new code.",
                status_code=401,
            )

        member, rec = hit
        await self._store.delete(txn_id, collection=self.TXNS_COLLECTION)
        request.session.clear()

        # Log the mentor's browser into the website at the same time.
        request.session["mentor_slug"] = rec["slug"]
        request.session["mentor_code_version"] = int(rec["access_version"])
        request.session["csrf"] = secrets.token_urlsafe(24)

        auth_code = secrets.token_urlsafe(32)
        expires_at = time.time() + self.CODE_TTL
        await self._store.put(
            auth_code,
            {
                "code": auth_code,
                "slug": member.slug,
                "access_version": int(rec["access_version"]),
                "client_id": txn["client_id"],
                "scopes": list(txn.get("scopes") or ["mentor"]),
                "expires_at": expires_at,
                "code_challenge": txn["code_challenge"],
                "redirect_uri": txn["redirect_uri"],
                "redirect_uri_provided_explicitly": bool(
                    txn.get("redirect_uri_provided_explicitly", True)
                ),
                "resource": txn.get("resource"),
            },
            collection=self.CODES_COLLECTION,
            ttl=self.CODE_TTL,
        )

        callback_url = construct_redirect_uri(
            txn["redirect_uri"],
            code=auth_code,
            state=txn.get("state"),
            iss=str(self.issuer_url),
        )
        if urlsplit(callback_url).scheme.lower() in WELCOME_CALLBACK_SCHEMES:
            return welcome_response(callback_url, brand_name=self.brand_name)
        return RedirectResponse(
            callback_url,
            status_code=302,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    # -- Token Issuance, Refresh, Verification & Revocation -------------------------------

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> MentorAuthCode | None:
        if not authorization_code:
            return None
        data = await self._store.get(authorization_code, collection=self.CODES_COLLECTION)
        if not isinstance(data, dict):
            return None
        if data.get("client_id") != client.client_id:
            return None
        if float(data.get("expires_at") or 0) < time.time():
            await self._store.delete(authorization_code, collection=self.CODES_COLLECTION)
            return None
        return MentorAuthCode(
            code=str(data["code"]),
            slug=str(data["slug"]),
            access_version=int(data["access_version"]),
            client_id=str(data["client_id"]),
            scopes=list(data.get("scopes") or ["mentor"]),
            expires_at=float(data["expires_at"]),
            code_challenge=str(data["code_challenge"]),
            redirect_uri=AnyUrl(str(data["redirect_uri"])),
            redirect_uri_provided_explicitly=bool(
                data.get("redirect_uri_provided_explicitly", True)
            ),
            resource=data.get("resource"),
            subject=str(data["slug"]),
        )

    async def _mint_token_pair(
        self,
        *,
        slug: str,
        access_version: int,
        client_id: str,
        scopes: list[str],
        resource: str | None,
    ) -> OAuthToken:
        now = int(time.time())
        access_token = secrets.token_urlsafe(32)
        refresh_token = secrets.token_urlsafe(32)
        access_expires_at = now + self.TOKEN_TTL
        refresh_expires_at = now + self.REFRESH_TTL
        clean_scopes = list(scopes) if scopes else ["mentor"]

        await self._store.put(
            access_token,
            {
                "token": access_token,
                "slug": slug,
                "access_version": access_version,
                "client_id": client_id,
                "scopes": clean_scopes,
                "expires_at": access_expires_at,
                "resource": resource,
                "refresh_token": refresh_token,
            },
            collection=self.TOKENS_COLLECTION,
            ttl=self.TOKEN_TTL,
        )
        await self._store.put(
            refresh_token,
            {
                "token": refresh_token,
                "slug": slug,
                "access_version": access_version,
                "client_id": client_id,
                "scopes": clean_scopes,
                "expires_at": refresh_expires_at,
                "resource": resource,
                "access_token": access_token,
            },
            collection=self.REFRESH_COLLECTION,
            ttl=self.REFRESH_TTL,
        )
        return OAuthToken(
            access_token=access_token,
            token_type="Bearer",
            expires_in=self.TOKEN_TTL,
            refresh_token=refresh_token,
            scope=" ".join(clean_scopes),
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: MentorAuthCode
    ) -> OAuthToken:
        async with self._token_lock:
            existing = await self._store.get(
                authorization_code.code, collection=self.CODES_COLLECTION
            )
            if not isinstance(existing, dict):
                raise TokenError(
                    error="invalid_grant",
                    error_description="Authorization code has already been used or expired.",
                )
            await self._store.delete(authorization_code.code, collection=self.CODES_COLLECTION)

        member = await self.mentors.verify_token_mentor(
            authorization_code.slug,
            authorization_code.access_version,
            base_team=self.base_team,
            force=True,
        )
        if member is None:
            raise TokenError(
                error="invalid_grant",
                error_description="Mentor access has been revoked.",
            )

        return await self._mint_token_pair(
            slug=member.slug,
            access_version=authorization_code.access_version,
            client_id=client.client_id,
            scopes=list(authorization_code.scopes) if authorization_code.scopes else ["mentor"],
            resource=authorization_code.resource,
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> MentorRefreshToken | None:
        if not refresh_token:
            return None
        data = await self._store.get(refresh_token, collection=self.REFRESH_COLLECTION)
        if not isinstance(data, dict):
            return None
        if data.get("client_id") != client.client_id:
            return None
        exp = data.get("expires_at")
        if exp is not None and float(exp) < time.time():
            await self._store.delete(refresh_token, collection=self.REFRESH_COLLECTION)
            return None
        return MentorRefreshToken(
            token=str(data["token"]),
            slug=str(data["slug"]),
            access_version=int(data["access_version"]),
            client_id=str(data["client_id"]),
            scopes=list(data.get("scopes") or ["mentor"]),
            expires_at=int(exp) if exp is not None else None,
            resource=data.get("resource"),
            subject=str(data["slug"]),
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: MentorRefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        async with self._token_lock:
            existing = await self._store.get(
                refresh_token.token, collection=self.REFRESH_COLLECTION
            )
            if not isinstance(existing, dict):
                raise TokenError(
                    error="invalid_grant",
                    error_description="Refresh token has already been used or revoked.",
                )
            await self._store.delete(refresh_token.token, collection=self.REFRESH_COLLECTION)
            old_access = existing.get("access_token")
            if old_access:
                await self._store.delete(str(old_access), collection=self.TOKENS_COLLECTION)

        member = await self.mentors.verify_token_mentor(
            refresh_token.slug,
            refresh_token.access_version,
            base_team=self.base_team,
            force=True,
        )
        if member is None:
            raise TokenError(
                error="invalid_grant",
                error_description="Mentor access has been revoked.",
            )

        # Extend the registered client TTL alongside active refresh activity.
        await self._store.put(
            client.client_id,
            client.model_dump(mode="json"),
            collection=self.CLIENTS_COLLECTION,
            ttl=self.CLIENT_TTL,
        )

        next_scopes = list(scopes) if scopes else list(refresh_token.scopes) or ["mentor"]
        return await self._mint_token_pair(
            slug=member.slug,
            access_version=refresh_token.access_version,
            client_id=client.client_id,
            scopes=next_scopes,
            resource=refresh_token.resource,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        if not token:
            return None
        data = await self._store.get(token, collection=self.TOKENS_COLLECTION)
        if not isinstance(data, dict):
            return None
        exp = data.get("expires_at")
        if exp is not None and float(exp) < time.time():
            await self._store.delete(token, collection=self.TOKENS_COLLECTION)
            return None
        slug = str(data.get("slug") or "")
        access_version = int(data.get("access_version") or 0)
        member = await self.mentors.verify_token_mentor(
            slug, access_version, base_team=self.base_team
        )
        if member is None:
            await self._store.delete(token, collection=self.TOKENS_COLLECTION)
            return None
        return AccessToken(
            token=token,
            client_id=str(data["client_id"]),
            scopes=list(data.get("scopes") or ["mentor"]),
            expires_at=int(exp) if exp is not None else None,
            resource=data.get("resource"),
            claims={
                "mentor_slug": member.slug,
                "access_version": access_version,
            },
        )

    async def revoke_token(self, token: AccessToken | MentorRefreshToken) -> None:
        if isinstance(token, RefreshToken):
            existing = await self._store.get(token.token, collection=self.REFRESH_COLLECTION)
            if isinstance(existing, dict) and existing.get("access_token"):
                await self._store.delete(
                    str(existing["access_token"]), collection=self.TOKENS_COLLECTION
                )
            await self._store.delete(token.token, collection=self.REFRESH_COLLECTION)
            return
        existing = await self._store.get(token.token, collection=self.TOKENS_COLLECTION)
        if isinstance(existing, dict) and existing.get("refresh_token"):
            await self._store.delete(
                str(existing["refresh_token"]), collection=self.REFRESH_COLLECTION
            )
        await self._store.delete(token.token, collection=self.TOKENS_COLLECTION)

    # -- Scoped OAuth 2.1 & Discovery Routes ----------------------------------------------

    def get_routes(self, mcp_path: str | None = None) -> list[Route]:
        self.set_mcp_path(mcp_path)
        assert self.base_url is not None
        assert self.issuer_url is not None

        client_reg_opts = self.client_registration_options or ClientRegistrationOptions()
        rev_opts = self.revocation_options or RevocationOptions()

        metadata = build_metadata(
            self.base_url,
            self.service_documentation_url,
            client_reg_opts,
            rev_opts,
        )
        metadata.issuer = self.issuer_url
        metadata.authorization_response_iss_parameter_supported = True
        metadata.token_endpoint_auth_methods_supported = [
            "none",
            "client_secret_post",
            "client_secret_basic",
        ]
        if rev_opts.enabled:
            metadata.revocation_endpoint_auth_methods_supported = [
                "none",
                "client_secret_post",
                "client_secret_basic",
            ]

        metadata_endpoint = cors_middleware(MetadataHandler(metadata).handle, ["GET", "OPTIONS"])
        prefix = urlsplit(str(self.base_url)).path.rstrip("/")
        issuer_path = urlsplit(str(self.issuer_url)).path.rstrip("/")

        client_authenticator = ClientAuthenticator(self)
        token_handler = FastMCPTokenHandler(
            provider=self,
            client_authenticator=client_authenticator,
        )

        authz_handler = AuthorizationHandler(self)

        async def _handle_authorize(request: Request) -> Response:
            if not self._authorize_limiter.allow(client_ip(request)):
                return PlainTextResponse(
                    "Too many authorization requests. Please wait a few minutes and try again.",
                    status_code=429,
                    headers=LOGIN_SECURITY_HEADERS,
                )
            return await authz_handler.handle(request)

        routes: list[Route] = [
            Route(
                f"/.well-known/oauth-authorization-server{issuer_path}",
                endpoint=metadata_endpoint,
                methods=["GET", "OPTIONS"],
            ),
            Route(
                f"/.well-known/openid-configuration{issuer_path}",
                endpoint=metadata_endpoint,
                methods=["GET", "OPTIONS"],
            ),
            Route(
                f"{issuer_path}/.well-known/oauth-authorization-server",
                endpoint=metadata_endpoint,
                methods=["GET", "OPTIONS"],
            ),
            Route(
                f"{issuer_path}/.well-known/openid-configuration",
                endpoint=metadata_endpoint,
                methods=["GET", "OPTIONS"],
            ),
            Route(
                f"{prefix}/authorize",
                endpoint=_body_limited(request_response(_handle_authorize)),
                methods=["GET", "POST"],
            ),
            Route(
                f"{prefix}/token",
                endpoint=_cors(
                    _body_limited(request_response(token_handler.handle)),
                    ["POST", "OPTIONS"],
                ),
                methods=["POST", "OPTIONS"],
            ),
            Route(
                f"{prefix}/login",
                endpoint=self._handle_login,
                methods=["GET", "POST"],
            ),
        ]

        if client_reg_opts.enabled:
            registration_handler = RegistrationHandler(self, options=client_reg_opts)

            async def _handle_register(request: Request) -> Response:
                if request.method == "POST" and not self._register_limiter.allow(client_ip(request)):
                    return JSONResponse(
                        {
                            "error": "too_many_requests",
                            "error_description": "Too many registration requests. Please wait a few minutes and try again.",
                        },
                        status_code=429,
                        headers={"Cache-Control": "no-store"},
                    )
                return await registration_handler.handle(request)

            routes.append(
                Route(
                    f"{prefix}/register",
                    endpoint=_cors(
                        _body_limited(request_response(_handle_register)),
                        ["POST", "OPTIONS"],
                    ),
                    methods=["POST", "OPTIONS"],
                )
            )

        if rev_opts.enabled:
            revocation_handler = _MentorRevocationHandler(self, client_authenticator)
            routes.append(
                Route(
                    f"{prefix}/revoke",
                    endpoint=_cors(
                        _body_limited(request_response(revocation_handler.handle)),
                        ["POST", "OPTIONS"],
                    ),
                    methods=["POST", "OPTIONS"],
                )
            )

        if self._resource_url:
            routes.extend(
                create_protected_resource_routes(
                    resource_url=self._resource_url,
                    authorization_servers=[self.issuer_url],
                    scopes_supported=self.scopes_supported,
                )
            )

        return routes

    def get_well_known_routes(self, mcp_path: str | None = None) -> list[Route]:
        return [
            route
            for route in self.get_routes(mcp_path)
            if isinstance(route, Route) and "/.well-known/" in route.path
        ]
