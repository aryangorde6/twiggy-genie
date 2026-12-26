"""The addresses an assistant's app uses to connect itself, and the ones behind the Allow page."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import construct_redirect_uri
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.server.transport_security import RequestBodyLimitMiddleware
from mcp.shared.auth import InvalidRedirectUriError
from pydantic import Field, ValidationError
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route, request_response

from app import auth
from app.api.accounts import Id, Payload, Person, client_ip
from app.connect import CHALLENGE, PER_MINUTE, SCOPE, App, Connections, origin, returns_to

router = APIRouter(prefix="/api", tags=["connect"])
RESOURCE = "/.well-known/oauth-protected-resource"


def _connections(request: Request) -> Connections:
    return Connections(request.app.state.sessions, origin(request))


# For apps. They find these by themselves, starting from the 401 that /mcp answers without a token.

async def _guarded(request: Request) -> Response:
    here = origin(request)
    return JSONResponse({"resource": f"{here}/mcp", "resource_name": "Twiggy", "authorization_servers": [here],
                         "scopes_supported": [SCOPE], "bearer_methods_supported": ["header"]})


async def _server(request: Request) -> Response:
    here = origin(request)
    return JSONResponse({
        "issuer": here, "authorization_endpoint": f"{here}/authorize", "token_endpoint": f"{here}/token",
        "registration_endpoint": f"{here}/register", "scopes_supported": [SCOPE, "offline_access"],
        "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"], "code_challenge_methods_supported": ["S256"],
        "authorization_response_iss_parameter_supported": True,
    })


async def _authorize(request: Request) -> Response:
    reply = await AuthorizationHandler(_connections(request)).handle(request)
    here = origin(request)
    if reply.status_code != 302:
        # Without a known app and return address there is nowhere safe to go back to.
        return RedirectResponse(f"{here}/connect/#broken", 302)
    if not reply.headers["location"].startswith(f"{here}/connect/?"):
        reply.headers["location"] = construct_redirect_uri(reply.headers["location"], iss=here)
    return reply


def _limited(action: str, handler):
    async def handle(request: Request) -> Response:
        def allowed() -> bool:
            with request.app.state.sessions.begin() as db:
                return (auth.allow_request(db, client_ip(request), action, PER_MINUTE)
                        and (action != "register" or auth.allow_request(db, client_ip(request), "register-hour", 120, 3600)))

        if not await asyncio.to_thread(allowed):
            return JSONResponse({"error": "temporarily_unavailable"}, 429, {"Retry-After": "60"})
        return await handler(request)

    return handle


async def _token(request: Request) -> Response:
    connections = _connections(request)
    return await TokenHandler(connections, ClientAuthenticator(connections)).handle(request)


async def _register(request: Request) -> Response:
    return await RegistrationHandler(_connections(request), ClientRegistrationOptions(enabled=True)).handle(request)


def _open(path: str, method: str, handler) -> Route:
    """Pages on other sites may call this. It reads no cookie, so they gain nothing from the visitor."""
    limited = RequestBodyLimitMiddleware(request_response(handler), 64_000)
    return Route(path, CORSMiddleware(limited, allow_origins=["*"], allow_methods=[method], allow_headers=["*"]),
                 methods=[method, "OPTIONS"])


app_routes = [
    _open(RESOURCE, "GET", _guarded),
    _open(f"{RESOURCE}/mcp", "GET", _guarded),
    _open("/.well-known/oauth-authorization-server", "GET", _server),
    Route("/authorize", _authorize, methods=["GET"]),
    _open("/token", "POST", _limited("token", _token)),
    _open("/register", "POST", _limited("register", _register)),
]


# For the person: the Allow page at /connect/ and the list on the profile page.

class Answer(Payload):
    client_id: str = Field(max_length=64)
    redirect_uri: str = Field(max_length=1000)
    state: str | None = Field(None, max_length=4000)
    code_challenge: Annotated[str, Field(pattern=CHALLENGE)]
    allow: bool


def _known(request: Request, client_id: str, redirect_uri: str) -> tuple[Connections, App, str]:
    connections = _connections(request)
    app = connections.find_app(client_id)
    try:
        if app is None:
            raise InvalidRedirectUriError("Unknown app")
        address = str(app.validate_redirect_uri(redirect_uri))
    except (InvalidRedirectUriError, ValidationError):
        raise HTTPException(404, "This link is broken. Go back to the app and connect again.") from None
    return connections, app, address


@router.get("/connect")
def who_is_asking(client_id: str, redirect_uri: str, request: Request):
    _, app, address = _known(request, client_id, redirect_uri)
    place, kind = returns_to(address)
    return {"app": app.client_name, "returns_to": place, "kind": kind}


@router.post("/connect")
def answer(body: Answer, request: Request, uid: Person):
    """Only the signed-in person on Twiggy's own page gets here. A token can't hand out another token."""
    connections, app, address = _known(request, body.client_id, body.redirect_uri)
    if not body.allow:
        return {"go": connections.refuse(address, body.state)}
    return {"go": connections.allow(uid, app, address, body.state, body.code_challenge)}


@router.get("/connections")
def connected_apps(request: Request, uid: Person):
    return {"connections": _connections(request).list_for(uid)}


@router.post("/connections/{connection_id}/disconnect")
def disconnect(connection_id: Id, request: Request, uid: Person):
    if not _connections(request).disconnect(uid, connection_id):
        raise HTTPException(404, "This app is not connected.")
    return {"ok": True}
