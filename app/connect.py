"""Connect an assistant's app without copying a token: the person logs in at Twiggy and presses Allow.

The MCP library checks every request: the exact return address, the proof that the app which asked is
the app that comes back (PKCE), and the form of each message. This file decides what may register, who
allowed what, and which token still counts. Codes and tokens are stored only as hashes.
"""

import asyncio
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from mcp.server.auth.provider import (
    AuthorizationCode, AuthorizationParams, AuthorizeError, RefreshToken, RegistrationError, TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from sqlalchemy import delete, exists, select, update
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request

from app.auth import token_hash
from app.models import ConnectedApp, Connection, ConnectionToken
from app.rows import act_for, hold
from app.services import common

LIFETIMES = {"code": timedelta(minutes=2), "access": timedelta(hours=1), "refresh": timedelta(days=60)}
# An app that never got the answer may send the same refresh token again for this long.
LOST_ANSWER = timedelta(minutes=1)
SCOPE = "order"
PER_MINUTE = 60
CHALLENGE = r"^[A-Za-z0-9_-]{43}$"
_THIS_COMPUTER = {"localhost", "127.0.0.1", "::1"}
# Links that run code, read files or start something other than the app that asked.
_NEVER = {"javascript", "vbscript", "data", "file", "filesystem", "blob", "about", "view-source", "intent",
          "ftp", "ws", "wss", "http", "mailto", "tel", "sms"}


def origin(request: Request) -> str:
    return request.app.state.settings.public_url or f"{request.url.scheme}://{request.url.netloc}"


def yes_page(request: Request) -> str | None:
    """Where a person says yes when their assistant can't show our question.

    None for a test token, which belongs to a script with nobody to ask, and for the shopper's own browser.
    """
    return f"{origin(request)}/yes/#" if request.state.token_kind == "mcp" else None


def returns_to(address: str) -> tuple[str, str]:
    """Where Allow sends the person, for them to read. ValueError for a place nobody should be sent to."""
    url = urlsplit(address)
    if len(address) > 1000 or "#" in address or url.username is not None or not url.hostname:
        raise ValueError("Unsafe return address")
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
    if url.scheme == "https":
        return host, "website"
    if url.scheme == "http" and url.hostname in _THIS_COMPUTER:
        return host, "computer"
    if url.scheme in _NEVER:
        raise ValueError("Unsafe return address")
    return url.scheme, "app"


class App(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        """The registered address this one stands for, written the way a browser reads it.

        Only this answer may be shown or used. Python and browsers disagree about addresses such as
        https://one.example\\@two.example, so the raw text could show one place and lead to another.
        """
        if redirect_uri is None:
            raise InvalidRedirectUriError("redirect_uri is required")
        asked = AnyUrl(str(redirect_uri))
        here = asked.scheme == "http" and (asked.host or "").strip("[]") in _THIS_COMPUTER
        for known in map(AnyUrl, map(str, self.redirect_uris or [])):
            # A program on this computer gets a new port each time it starts.
            if asked == known or here and _without_port(asked) == _without_port(known):
                return asked
        raise InvalidRedirectUriError("This return address was not registered.")


def _without_port(address: AnyUrl) -> tuple:
    return address.scheme, address.username, address.host, address.path, address.query, address.fragment


def _clean_name(name: str | None) -> str:
    """Anyone can register any name, so at least keep out invisible and text-reversing characters."""
    seen = "".join(letter if letter.isprintable() else " " * letter.isspace() for letter in name or "")
    return " ".join(seen.split())[:60].strip() or "An app without a name"


def _add_token(db: Session, connection: str, kind: str, now: datetime, **details: str) -> str:
    raw = secrets.token_urlsafe(32)
    db.add(ConnectionToken(token_hash=token_hash(raw), connection_id=connection, kind=kind,
                           expires_at=now + LIFETIMES[kind], details=details))
    return raw


def _behind(db: Session, raw: str) -> tuple[ConnectionToken, Connection] | None:
    """A code or token, and the moment somebody pressed Allow for it. From here the transaction works for them."""
    hold(db, token_hash(raw))
    token = db.get(ConnectionToken, token_hash(raw), populate_existing=True)
    if token is None:
        return None
    hold(db, token.connection_id)
    connection = db.get_one(Connection, token.connection_id)
    act_for(db, connection.user_id)
    return token, connection


class Connections:
    """What the MCP library asks while an app connects, and what the Allow page and the profile need."""

    def __init__(self, sessions: sessionmaker, origin: str):
        self.sessions, self.origin = sessions, origin

    # Registering

    def find_app(self, app_id: str) -> App | None:
        if not re.fullmatch(r"[0-9a-f-]{36}", app_id):
            return None
        with self.sessions() as db:
            row = db.get(ConnectedApp, app_id)
        return row and App.model_validate(row.details)

    async def get_client(self, client_id: str) -> App | None:
        return await asyncio.to_thread(self.find_app, client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        addresses = client_info.redirect_uris or []
        try:
            # Anyone can register, so one app may only take up a few lines of the disk.
            if len(addresses) > 10 or sum(len(str(address)) for address in addresses) > 2000:
                raise ValueError("Too many return addresses")
            for address in addresses:
                returns_to(str(address))
        except ValueError:
            raise RegistrationError("invalid_redirect_uri", "Use https, this computer, or your app's own link.") from None
        # The answer to the app is made from this same object, so it learns what was really registered.
        # Every app is public: a secret would prove nothing, because anyone can register and get one.
        kept = {"client_id": client_info.client_id, "client_id_issued_at": client_info.client_id_issued_at,
                "client_name": _clean_name(client_info.client_name), "redirect_uris": addresses,
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "scope": " ".join(dict.fromkeys([SCOPE, "offline_access", *(
                    word for word in (client_info.scope or "").split()[:10] if re.fullmatch(r"[\w:/.-]{1,40}", word, re.A))]))}
        for name in type(client_info).model_fields:
            setattr(client_info, name, kept.get(name))
        row = ConnectedApp(id=client_info.client_id, created_at=common.now(),
                           details=client_info.model_dump(mode="json", exclude_none=True))

        def save():
            with self.sessions.begin() as db:
                db.add(row)

        await asyncio.to_thread(save)

    # Asking the person

    async def authorize(self, client: App, params: AuthorizationParams) -> str:
        """The request is fine, so show the person the Allow page. Nothing is stored until they answer."""
        if params.resource and urlsplit(params.resource)[:2] != urlsplit(self.origin)[:2]:
            raise AuthorizeError("invalid_target", "Twiggy only gives access to its own /mcp.")
        if not re.fullmatch(CHALLENGE, params.code_challenge):
            raise AuthorizeError("invalid_request", "code_challenge must be a SHA-256 challenge.")
        ask = {"client_id": client.client_id, "redirect_uri": str(params.redirect_uri),
               "state": params.state, "code_challenge": params.code_challenge}
        return f"{self.origin}/connect/?" + urlencode({name: value for name, value in ask.items() if value is not None})

    def allow(self, user_id: int, app: App, address: str, state: str | None, code_challenge: str) -> str:
        now, connection = common.now(), uuid4().hex
        place, kind = returns_to(address)
        place = {"computer": "this computer", "app": f"the {place} app"}.get(kind, place)
        with self.sessions.begin() as db:
            act_for(db, user_id)
            db.add(Connection(id=connection, user_id=user_id, app_id=app.client_id, created_at=now,
                              returns_to=place))
            db.flush()
            code = _add_token(db, connection, "code", now, redirect_uri=address, code_challenge=code_challenge)
        return construct_redirect_uri(address, code=code, state=state, iss=self.origin)

    def refuse(self, address: str, state: str | None) -> str:
        return construct_redirect_uri(address, error="access_denied", state=state, iss=self.origin)

    # Handing out tokens

    def _load(self, app_id: str, raw: str, kind: str) -> ConnectionToken | None:
        with self.sessions() as db:
            found = _behind(db, raw)
            return found[0] if found and found[0].kind == kind and found[1].app_id == app_id else None

    async def load_authorization_code(self, client: App, authorization_code: str) -> AuthorizationCode | None:
        found = await asyncio.to_thread(self._load, client.client_id, authorization_code, "code")
        return found and AuthorizationCode(
            code=authorization_code, client_id=client.client_id, scopes=[SCOPE],
            expires_at=found.expires_at.timestamp(), redirect_uri_provided_explicitly=True, **found.details)

    async def load_refresh_token(self, client: App, refresh_token: str) -> RefreshToken | None:
        found = await asyncio.to_thread(self._load, client.client_id, refresh_token, "refresh")
        return found and RefreshToken(token=refresh_token, client_id=client.client_id, scopes=client.scope.split(),
                                      expires_at=int(found.expires_at.timestamp()))

    async def exchange_authorization_code(self, client: App, authorization_code: AuthorizationCode) -> OAuthToken:
        return await asyncio.to_thread(self._trade, authorization_code.code, "code")

    async def exchange_refresh_token(self, client: App, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        return await asyncio.to_thread(self._trade, refresh_token.token, "refresh")

    def _trade(self, raw: str, kind: str) -> OAuthToken:
        """A code or a refresh token buys fresh tokens once."""
        now, spent = common.now(), token_hash(raw)
        with self.sessions.begin() as db:
            hold(db, spent)
            # Marking it first means that of two requests at the same moment only one is the first.
            first = db.execute(update(ConnectionToken).where(
                ConnectionToken.token_hash == spent, ConnectionToken.used_at.is_(None)).values(used_at=now)).rowcount
            token, connection = _behind(db, raw)
            if token.expires_at > now and not connection.revoked:
                if first or (kind == "refresh" and now - token.used_at <= LOST_ANSWER):
                    db.execute(delete(ConnectionToken).where(
                        ConnectionToken.connection_id == connection.id, ConnectionToken.expires_at <= now))
                    return OAuthToken(
                        access_token=_add_token(db, connection.id, "access", now),
                        refresh_token=_add_token(db, connection.id, "refresh", now),
                        expires_in=int(LIFETIMES["access"].total_seconds()), scope=SCOPE)
                # It was used before, so somebody has a copy. Nobody can tell who, so both lose access.
                connection.revoked = True
        raise TokenError("invalid_grant", "This is no longer valid. Connect again.")

    # The person's own list

    def list_for(self, user_id: int) -> list[dict]:
        alive = exists().where(
            ConnectionToken.connection_id == Connection.id, ConnectionToken.kind == "refresh",
            ConnectionToken.used_at.is_(None), ConnectionToken.expires_at > common.now())
        with self.sessions() as db:
            act_for(db, user_id)
            rows = db.execute(select(Connection, ConnectedApp).join(ConnectedApp).where(
                Connection.user_id == user_id, Connection.revoked.is_(False), alive,
            ).order_by(Connection.created_at.desc())).all()
        return [{"id": mine.id, "app": app.details["client_name"], "returns_to": mine.returns_to,
                 "connected_at": mine.created_at.isoformat()} for mine, app in rows]

    def disconnect(self, user_id: int, connection_id: str) -> bool:
        with self.sessions.begin() as db:
            act_for(db, user_id)
            return db.execute(update(Connection).where(
                Connection.id == connection_id, Connection.user_id == user_id,
            ).values(revoked=True)).rowcount == 1


def token_owner(db: Session, token: str) -> int | None:
    """Whose food this token may order. Only /mcp asks, so an app's token opens nothing else."""
    if not (found := _behind(db, token)):
        return None
    access, connection = found
    alive = access.kind == "access" and access.expires_at > common.now() and not connection.revoked
    return connection.user_id if alive else None
