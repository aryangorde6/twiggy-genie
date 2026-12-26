import asyncio
import json
from urllib.parse import urlsplit

from mcp import types
from mcp.server.apps import APP_MIME_TYPE
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from mcp.types.version import MODERN_PROTOCOL_VERSIONS
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from app import card, connect
from app.api.accounts import BUSY, may_search, within_pace
from app.auth import valid_token
from app.config import Settings
from app.rows import act_for
from app.services import common, orders
from app.tools import INSTRUCTIONS, TOOLS, call_tool


def _entries(value: str) -> list[str]:
    return [entry.strip() for entry in value.split(",") if entry.strip()]


_DIALOG = types.ClientCapabilities(
    elicitation=types.ElicitationCapability(form=types.FormElicitationCapability()))
_YES = {"type": "object", "required": ["order"], "properties": {
    "order": {"type": "boolean", "title": "Yes, place this order"}}}
# Apps that can show cards read this. Others ignore it. The second key is for apps from before it was settled.
_CARD = {"ui": {"resourceUri": card.ADDRESS}, "ui/resourceUri": card.ADDRESS}


def _can_ask_the_shopper(ctx) -> bool:
    """A person's own token, in an app that shows a server's questions to them."""
    return (ctx.request.state.token_kind == "mcp"
            and ctx.protocol_version in MODERN_PROTOCOL_VERSIONS
            and ctx.session.check_client_capability(_DIALOG))


def _said_yes(answer) -> bool:
    return (isinstance(answer, types.ElicitResult) and answer.action == "accept"
            and (answer.content or {}).get("order") is True)


def _question(sessions: sessionmaker, user_id: int, confirmation_id) -> types.InputRequiredResult | None:
    """The app shows this to the person and sends the answer beside the tool call, out of the model's reach."""
    if not isinstance(confirmation_id, str):
        return None
    with sessions() as db:
        act_for(db, user_id)
        message = orders.question_behind(db, user_id, confirmation_id)
    if message is None:
        return None
    return types.InputRequiredResult(input_requests={"yes": types.ElicitRequest(
        params=types.ElicitRequestFormParams(message=message, requested_schema=_YES))})


def session_manager(sessions: sessionmaker, settings: Settings) -> StreamableHTTPSessionManager:
    tools = {
        name: types.Tool(
            name=name, title=spec.title, description=spec.description,
            annotations=types.ToolAnnotations(
                readOnlyHint=spec.read_only, destructiveHint=spec.destructive, openWorldHint=False,
            ),
            inputSchema=spec.inputs.model_json_schema(), outputSchema=spec.output.model_json_schema(),
            _meta=_CARD if spec.has_card else None,
        )
        for name, spec in TOOLS.items()
    }

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=list(tools.values()))

    async def invoke(ctx, params):
        user_id, arguments = ctx.request.state.user_id, params.arguments or {}
        data = page = None
        if not _can_ask_the_shopper(ctx):
            page = connect.yes_page(ctx.request)
        elif params.name == "place_order":
            answer = (params.input_responses or {}).get("yes")
            if answer is None:
                question = await asyncio.to_thread(
                    _question, sessions, user_id, arguments.get("confirmation_id"))
                if question:
                    return question
            elif not _said_yes(answer):
                data = common.error("DECLINED")
        if params.name == "search_restaurants" and not may_search(ctx.request, user_id):
            data = common.error("RATE_LIMITED")
        if data is None:
            data = await asyncio.to_thread(
                call_tool, sessions, user_id, params.name, arguments, yes_page=page)
        # For the card only: the button that opens the bill. The assistant has the same link in the message.
        bill = data.get("confirmation_id")
        # The output schema describes a success. An app that checks a refusal against it throws our reason away
        # and shows its own complaint, so a refusal is text only.
        refused = "error" in data
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
            **({} if refused else {"structuredContent": data}), isError=refused,
            _meta={"twiggy/approve_at": page + bill} if page and bill else None,
        )

    listed = types.Resource(uri=card.ADDRESS, name="card", title="Twiggy card", mimeType=APP_MIME_TYPE,
                            description="Shows dishes, a bill or an order inside an assistant's chat.")

    async def list_resources(ctx, params):
        return types.ListResourcesResult(resources=[listed])

    async def list_templates(ctx, params):
        # There are none. Apps ask anyway, and some show a missing answer as a fault.
        return types.ListResourceTemplatesResult(resourceTemplates=[])

    async def read_resource(ctx, params):
        if str(params.uri) != card.ADDRESS:
            raise MCPError(code=types.INVALID_PARAMS, message="Unknown resource.")
        return types.ReadResourceResult(contents=[types.TextResourceContents(
            uri=card.ADDRESS, mimeType=APP_MIME_TYPE, text=card.html(), _meta={"ui": {"prefersBorder": True}})])

    icons = [types.Icon(src=f"{settings.public_url}/icon.svg", mimeType="image/svg+xml", sizes=["any"]),
             types.Icon(src=f"{settings.public_url}/icon-512.png", mimeType="image/png", sizes=["512x512"]),
             ] if settings.public_url else None
    server = Server(
        "Twiggy Genie", version="0.1.0", instructions=INSTRUCTIONS, title="Twiggy Genie",
        description="Order food that fits your diet, allergies and budget.",
        website_url=settings.public_url, icons=icons,
        on_list_tools=list_tools, on_call_tool=invoke,
        on_list_resources=list_resources, on_list_resource_templates=list_templates, on_read_resource=read_resource,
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

    def _owner(self, header: str) -> tuple[int, str] | None:
        scheme, _, token = header.partition(" ")
        if scheme.casefold() != "bearer" or not token:
            return None
        with self.sessions() as db:
            found = valid_token(db, token, ("eval", "mcp"))
            if found:
                return found.user_id, found.kind
            uid = connect.token_owner(db, token)
            return (uid, "mcp") if uid else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        headers = request.headers.getlist("authorization")
        busy = not within_pace(request)
        owner = await asyncio.to_thread(self._owner, headers[0]) if len(headers) == 1 and not busy else None
        if busy or owner and not within_pace(request, owner[0]):
            # The official client passes a reason on only when it comes as JSON-RPC.
            response = JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": BUSY}},
                                    429, {"Retry-After": "60"})
            await response(scope, receive, send)
            return
        if owner is None:
            # An app that can connect by itself starts from this address.
            where = f"{connect.origin(request)}/.well-known/oauth-protected-resource/mcp"
            response = JSONResponse(
                {"error": {"code": "UNAUTHORIZED", "message": "Valid bearer token required."}},
                status_code=401,
                headers={"WWW-Authenticate": f'Bearer resource_metadata="{where}", scope="{connect.SCOPE}"'},
            )
            await response(scope, receive, send)
            return
        request.state.user_id, request.state.token_kind = owner
        # The SDK only needs the authenticated identity, never the credentials.
        scope["headers"] = [
            (key, value) for key, value in scope["headers"] if key not in (b"authorization", b"cookie")
        ]
        await request.app.state.manager.handle_request(scope, receive, send)
