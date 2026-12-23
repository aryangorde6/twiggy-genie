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


def docs_page() -> HTMLResponse:
    """The one page that loads a script from elsewhere. Its inline script is allowed by hash only."""
    page = get_swagger_ui_html(openapi_url="/openapi.json", title="Twiggy commerce API",
                               swagger_favicon_url="data:,")
    inline = re.search(rb"<script>(.*?)</script>", page.body, re.S)[1]
    digest = base64.b64encode(hashlib.sha256(inline).digest()).decode()
    cdn = "https://cdn.jsdelivr.net/npm/"
    policy = CSP.replace("script-src 'self'", f"script-src {cdn} 'sha256-{digest}'")
    page.headers["Content-Security-Policy"] = policy.replace("style-src 'self'", f"style-src {cdn}")
    return page


class SecretsStayOut(logging.Filter):
    """A shared link and a bill's id are part of an address. The access log keeps the request without them."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                re.sub(r"(/api/(?:groups|orders/preview)/)[^/?]+", r"\1...", part) if isinstance(part, str) else part
                for part in record.args)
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
