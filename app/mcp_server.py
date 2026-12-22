import asyncio
import json
from urllib.parse import urlsplit

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from app.auth import token_owner
from app.config import Settings
from app.tools import INSTRUCTIONS, TOOLS, call_tool


def _entries(value: str) -> list[str]:
    return [entry.strip() for entry in value.split(",") if entry.strip()]


def session_manager(sessions: sessionmaker, settings: Settings) -> StreamableHTTPSessionManager:
    tools = {
        name: types.Tool(
            name=name, title=spec.title, description=spec.description,
            annotations=types.ToolAnnotations(
                readOnlyHint=spec.read_only, destructiveHint=spec.destructive, openWorldHint=False,
            ),
            inputSchema=spec.inputs.model_json_schema(), outputSchema=spec.output.model_json_schema(),
        )
        for name, spec in TOOLS.items()
    }

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=list(tools.values()))

    async def invoke(ctx, params):
        data = await asyncio.to_thread(
            call_tool, sessions, ctx.request.state.user_id, params.name, params.arguments or {},
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
            structuredContent=data, isError="error" in data,
        )

    server = Server(
        "Twiggy Genie", version="0.1.0", instructions=INSTRUCTIONS,
        on_list_tools=list_tools, on_call_tool=invoke,
        get_tool_input_schema=lambda name: tools[name].input_schema if name in tools else None,
    )
    hosts = _entries(settings.mcp_allowed_hosts)
    origins = _entries(settings.mcp_allowed_origins)
    if settings.public_url:
        if "mcp_allowed_hosts" not in settings.model_fields_set:
            hosts = [urlsplit(settings.public_url).netloc]
        if "mcp_allowed_origins" not in settings.model_fields_set:
            origins = [settings.public_url]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=origins,
    )
    return StreamableHTTPSessionManager(
        server, stateless=True, json_response=True, security_settings=security,
    )


class BearerEndpoint:
    """Authenticate every HTTP method before handing the request to the transport."""

    def __init__(self, sessions: sessionmaker):
        self.sessions = sessions

    def _owner(self, header: str) -> int | None:
        scheme, _, token = header.partition(" ")
        if scheme.casefold() != "bearer" or not token:
            return None
        with self.sessions() as db:
            return token_owner(db, token, ("eval", "mcp"))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        headers = request.headers.getlist("authorization")
        uid = await asyncio.to_thread(self._owner, headers[0]) if len(headers) == 1 else None
        if uid is None:
            response = JSONResponse(
                {"error": {"code": "UNAUTHORIZED", "message": "Valid bearer token required."}},
                status_code=401, headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        request.state.user_id = uid
        # The SDK only needs the authenticated identity, never the credentials.
        scope["headers"] = [
            (key, value) for key, value in scope["headers"] if key not in (b"authorization", b"cookie")
        ]
        await request.app.state.manager.handle_request(scope, receive, send)
