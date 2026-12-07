"""Use the website's theme for FastMCP's consent screen.

FastMCP owns the form, transaction checks, CSRF tokens, cookies and redirects.
The provider themes consent and shows a welcome command before the final client handoff.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastmcp.server.auth.providers.google import GoogleProvider
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import escape
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

log = logging.getLogger(__name__)
TEMPLATES = Environment(
    loader=FileSystemLoader(Path(__file__).with_name("templates")),
    autoescape=select_autoescape(["html"]),
)
# No scripts or third-party assets are needed. As in FastMCP's default policy,
# form-action is omitted because OAuth redirects may end in a native app scheme.
CONSENT_CSP = (
    "default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self'; "
    "base-uri 'none'; frame-ancestors 'none'"
)


def theme_consent_response(response, *, preview: bool = False, brand_name: str = "Team Brain"):
    if not isinstance(response, HTMLResponse) or response.status_code != 200:
        return response

    html = response.body.decode("utf-8")
    # This is a narrow adapter to FastMCP 4's generated page, not a replacement
    # consent handler. If its markup changes, retain the working stock page.
    heading = '<h1>Application Access Request</h1>'
    if heading not in html or 'id="consentForm"' not in html:
        log.warning("FastMCP consent markup changed; retaining its original page")
        return response

    from .portal import ASSET_VERSION

    brand = (brand_name or "").strip() or "Team Brain"
    safe_brand = str(escape(brand))
    header = TEMPLATES.get_template("oauth_header.html").render(preview=preview, brand_name=brand)
    html = re.sub(r"<style>.*?</style>", "", html, flags=re.DOTALL)
    html = re.sub(r'<img\b[^>]*\bclass="logo"[^>]*>', "", html)
    html = html.replace('<body>', '<body class="oauth-consent">', 1)
    html = html.replace('<div class="container">', '<div class="container" role="main">', 1)
    html = html.replace(heading, header + '<div class="auth-content">', 1)
    html = html.replace('</form>', '</form></div>', 1)
    html = html.replace("The application <strong>", "<strong>", 1)
    html = html.replace("wants to access the MCP server", "would like to connect to", 1)
    html = html.replace(
        "Please ensure you recognize the callback address below.",
        "Continue only if you recognize this app and the return address below.",
        1,
    )
    html = html.replace("Credentials will be sent to:", "Return address for your AI app:", 1)
    html = html.replace('class="btn-approve"', 'class="btn btn-approve"', 1)
    html = html.replace('class="btn-deny"', 'class="btn ghost btn-deny"', 1)
    html = html.replace("Allow Access</button>", "Allow and continue</button>", 1)
    html = html.replace("Deny</button>", "Cancel</button>", 1)
    html = html.replace('<div class="button-group">', (
        '<p class="auth-next">Next, sign in with the Google account on the team list.</p>'
        '<div class="button-group">'
    ), 1)
    html = re.sub(r'<div class="help-link-container">.*?</div>', (
        f'<p class="auth-foot">You choose which AI apps can connect to {safe_brand}. '
        'Cancel if you did not start this connection.</p>'
    ), html, flags=re.DOTALL)
    html = html.replace("<title>Application Access Request</title>", f"<title>Connect your AI · {safe_brand}</title>", 1)
    # Replace the stock meta policy as well as setting the response header.
    html = re.sub(r'<meta\s+http-equiv="Content-Security-Policy"[^>]*>', "", html, flags=re.IGNORECASE)
    html = html.replace("</head>", (
        '<meta name="color-scheme" content="light">'
        f'<link rel="icon" href="/static/favicon.svg?v={ASSET_VERSION}" type="image/svg+xml">'
        f'<link rel="stylesheet" href="/static/brain.css?v={ASSET_VERSION}">'
        '</head>'
    ), 1)
    response.body = html.encode("utf-8")
    response.headers["content-length"] = str(len(response.body))
    response.headers["content-security-policy"] = CONSENT_CSP
    return response


def welcome_response(callback_url: str, *, preview: bool = False, brand_name: str = "Team Brain") -> HTMLResponse:
    """The callback URL comes from FastMCP's validated response, or the local preview."""
    from .portal import ASSET_VERSION
    from .onboarding import ONBOARDING_COMMAND
    from .ui import icon

    brand = (brand_name or "").strip() or "Team Brain"
    html = TEMPLATES.get_template("oauth_welcome.html").render(
        callback_url="" if preview else callback_url, preview=preview, asset_version=ASSET_VERSION,
        icon=icon, onboarding_command=ONBOARDING_COMMAND, brand_name=brand,
    )
    return HTMLResponse(html, headers={
        "Content-Security-Policy": CONSENT_CSP + "; script-src 'self'",
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })


class BrainGoogleProvider(GoogleProvider):
    def __init__(self, *args, brand_name: str = "Team Brain", **kwargs) -> None:
        self.brand_name = (brand_name or "").strip() or "Team Brain"
        super().__init__(*args, **kwargs)

    async def _show_consent_page(self, request: Request) -> HTMLResponse | RedirectResponse:
        response = await super()._show_consent_page(request)
        return theme_consent_response(response, brand_name=self.brand_name)

    async def _handle_idp_callback(self, request: Request) -> HTMLResponse | RedirectResponse:
        response = await super()._handle_idp_callback(request)
        if not isinstance(response, RedirectResponse) or response.status_code != 302:
            return response
        callback_url = response.headers.get("location", "")
        callback = urlsplit(callback_url)
        query = parse_qs(callback.query)
        if not query.get("code") or query.get("error"):
            return response
        # Keep unusual callback schemes on FastMCP's existing redirect path.
        if callback.scheme not in {
            "http", "https", "claude", "cursor", "codex", "vscode", "vscode-insiders", "gemini", "antigravity"
        }:
            return response
        welcome = welcome_response(callback_url, brand_name=self.brand_name)
        # Preserve cookie clearing and any other non-content headers from the
        # validated OAuth response. The original client code, state and PKCE
        # binding are unchanged. Copying the prompt uses the original browser context
        # so clients that depend on their authorization popup keep working.
        replaced = {b"content-length", b"content-type", b"location", b"content-security-policy", b"cache-control", b"referrer-policy"}
        welcome.raw_headers.extend((key, value) for key, value in response.raw_headers if key.lower() not in replaced)
        return welcome
