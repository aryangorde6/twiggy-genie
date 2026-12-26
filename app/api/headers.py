import base64
import hashlib
import logging
import re

from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; "
    "form-action 'self'"
)

SWAGGER = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0"
SCRIPT, STYLE = f"{SWAGGER}/swagger-ui-bundle.js", f"{SWAGGER}/swagger-ui.css"
FINGERPRINTS = {
    SCRIPT: "sha384-fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+",
    STYLE: "sha384-z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc",
}


def docs_page() -> HTMLResponse:
    """The one page that loads something from elsewhere: two files, which the browser refuses if they ever change."""
    page = get_swagger_ui_html(openapi_url="/openapi.json", title="Twiggy commerce API", swagger_js_url=SCRIPT,
                               swagger_css_url=STYLE, swagger_favicon_url="data:,").body.decode()
    for address, fingerprint in FINGERPRINTS.items():
        page = page.replace(f'"{address}"', f'"{address}" integrity="{fingerprint}" crossorigin="anonymous"')
    inline = re.search(r"<script>(.*?)</script>", page, re.S)[1]
    digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
    policy = CSP.replace("script-src 'self'", f"script-src {SCRIPT} 'sha256-{digest}'")
    return HTMLResponse(page, headers={
        "Content-Security-Policy": policy.replace("style-src 'self'", f"style-src {STYLE}")})


class SecretsStayOut(logging.Filter):
    """An address can hold a shared link, a bill's id or, after the "?", what somebody searched for. The access log
    keeps the request without them."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                re.sub(r"(/api/(?:groups|orders/preview)/)[^/?]+", r"\1...", re.sub(r"\?.*", "?...", part, flags=re.S))
                if isinstance(part, str) else part for part in record.args)
        return True


class SecurityHeaders:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        async def add_headers(message: Message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Content-Security-Policy", CSP)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
                if scope["path"].startswith(("/api/", "/mcp")):
                    headers["Cache-Control"] = "no-store"
                else:
                    # Browsers check for a new version each time, so a fix reaches everyone at once.
                    headers.setdefault("Cache-Control", "no-cache")
                if scope["scheme"] == "https" or (scope["app"].state.settings.public_url or "").startswith("https://"):
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        await self.app(scope, receive, add_headers)
