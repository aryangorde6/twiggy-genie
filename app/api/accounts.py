import re
from collections.abc import Iterator
from datetime import timedelta
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from pydantic import (
    AfterValidator, BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import auth, second_step
from app.connect import origin
from app.geo import CITY_CENTRES, canonical_city
from app.guardrails import normalize_allergens
from app.models import User
from app.rows import act_for, new_user_id
from app.services.cart import get_my_profile
from app.services.common import load_user

router = APIRouter(prefix="/api", tags=["account"])
City = Annotated[str, AfterValidator(canonical_city)]
Diet = Literal["veg", "eggetarian", "jain", "nonveg"]
Allergen = Annotated[str, Field(max_length=40)]
Allergens = Annotated[list[Allergen], Field(max_length=20), AfterValidator(normalize_allergens)]
Budget = Annotated[int, Field(strict=True, ge=1, le=100_000)]
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
# An id in an address. Postgres can't even look for one that holds a null character.
Id = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
BUSY = "Too many requests. Try again in a minute."
Code = Annotated[str, Field(pattern=r"^[0-9]{3} ?[0-9]{3}$"), AfterValidator(lambda code: code.replace(" ", ""))]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="after")
    @classmethod
    def storable(cls, value):
        texts = value if isinstance(value, list) else [value]
        if any(isinstance(text, str) and "\x00" in text for text in texts):
            raise ValueError("null characters are not allowed")
        return value


class EvalProfile(Payload):
    city: City
    diet: Diet
    allergens: Allergens = Field(default_factory=list)
    budget: Budget = 500

    @field_validator("diet", mode="before")
    @classmethod
    def spelling(cls, value):
        """The brief itself writes "non-veg" in one place and "nonveg" in another."""
        name = re.sub(r"[\W_]+", "", value.casefold()) if isinstance(value, str) else value
        return {"vegetarian": "veg", "nonvegetarian": "nonveg"}.get(name, name)

    @field_validator("allergens", "budget", mode="before")
    @classmethod
    def left_out(cls, value, info):
        """39 of the 40 sample profiles have no budget, so a script may well send null."""
        if info.field_name == "allergens":
            return [] if value is None else [value] if isinstance(value, str) else value
        if value is None:
            return 500
        whole = isinstance(value, (str, float)) and re.fullmatch(r"(\d{1,6})(?:\.0+)?", str(value))
        return int(whole[1]) if whole else value


class Credentials(Payload):
    email: Annotated[str, StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )]
    password: SecretStr = Field(min_length=1, max_length=256)


class Login(Credentials):
    code: Code | None = None


class Signup(Credentials):
    password: SecretStr = Field(min_length=8, max_length=256)
    name: str | None = Field(default=None, max_length=100)
    address_text: Address | None = None
    city: City
    diet: Diet
    allergens: Allergens = Field(default_factory=list)
    budget: Budget = 500


class ProfileUpdate(Payload):
    city: City | None = None
    address_text: Address | None = None
    diet: Diet | None = None
    allergens: Allergens | None = None
    budget: Budget | None = None


def _session(request: Request) -> Iterator[Session]:
    with request.app.state.sessions.begin() as db:
        yield db


Database = Annotated[Session, Depends(_session, scope="function")]


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    cidrs = request.app.state.settings.trusted_proxy_cidrs
    try:
        if any(ip_address(peer) in ip_network(c.strip()) for c in cidrs.split(",") if c.strip()):
            # Only the last hop appended by our immediate proxy is authoritative.
            forwarded = request.headers.getlist("x-forwarded-for")
            if forwarded:
                return str(ip_address(forwarded[-1].rsplit(",", 1)[-1].strip()))
    except ValueError:
        pass
    return peer


def limit(action: str, per_minute: int):
    def check(request: Request) -> None:
        ip = client_ip(request)
        with request.app.state.sessions.begin() as db:
            allowed = auth.allow_request(db, ip, action, per_minute)
        if not allowed:
            raise HTTPException(429, "Try again in a minute.", headers={"Retry-After": "60"})

    return Depends(check)


def check_origin(request: Request, *, required: bool) -> None:
    origins = request.headers.getlist("origin")
    expected = origin(request)
    if (required or origins) and origins != [expected]:
        raise HTTPException(403, "Invalid request origin.")


def within_pace(request: Request, uid: int | None = None) -> bool:
    """May this shopper, or without one this network address, send one more request this minute?"""
    state = request.app.state
    if uid is None:
        return state.pace.allow(client_ip(request), state.settings.requests_per_minute_per_address)
    return state.pace.allow(uid, state.settings.requests_per_minute)


def may_search(request: Request, uid: int) -> bool:
    """A search is the only request that costs real work, so it is counted on its own too."""
    state = request.app.state
    return (state.pace.allow(("search", uid), state.settings.searches_per_minute)
            and state.pace.allow(("search", client_ip(request)), state.settings.searches_per_minute_per_address))


async def keep_pace(request: Request) -> None:
    """For every address under /api, before anything is looked up."""
    if not within_pace(request):
        raise HTTPException(429, BUSY, headers={"Retry-After": "60"})


def _paced(request: Request, uid: int) -> int:
    if not within_pace(request, uid):
        raise HTTPException(429, BUSY, headers={"Retry-After": "60"})
    return uid


def cookie_user(request: Request, db: Database) -> int:
    uid = auth.token_owner(db, request.cookies.get(auth.COOKIE_NAME), ("web",))
    if uid is None:
        raise HTTPException(401, "Sign in required.")
    act_for(db, uid)
    if request.method != "GET":
        check_origin(request, required=True)
    return _paced(request, uid)


CurrentUser = Annotated[int, Depends(cookie_user)]


def _person(request: Request) -> int:
    with request.app.state.sessions() as db:
        return cookie_user(request, db)


# For a route that opens sessions of its own. This one is closed before the route starts: requests that hold
# one connection and wait for a second can use up all there are, and then nobody gets on.
Person = Annotated[int, Depends(_person)]
_bearer = HTTPBearer(auto_error=False, description="A token from POST /api/eval/token or your profile page.")


def _shopper(request: Request, _: Annotated[object, Depends(_bearer)]) -> int:
    """The web cookie, or the bearer token used for /mcp."""
    header = request.headers.get("authorization")
    with request.app.state.sessions.begin() as db:
        if header is None:
            request.state.token_kind = "web"
            return cookie_user(request, db)
        # A browser never sends a bearer token on its own, so no Origin check is needed.
        scheme, _, token = header.partition(" ")
        found = (auth.valid_token(db, token.strip(), ("mcp", "eval"))
                 if scheme.casefold() == "bearer" else None)
        if found is None:
            raise HTTPException(401, "Invalid token.", headers={"WWW-Authenticate": "Bearer"})
        request.state.token_kind = found.kind
        return _paced(request, found.user_id)


Shopper = Annotated[int, Depends(_shopper)]


def set_secret(request: Request, response: Response, name: str, value: str, lives: timedelta, path: str = "/") -> None:
    """A cookie that scripts can't read, other sites can't send along, and only HTTPS carries."""
    external = urlsplit(request.app.state.settings.public_url or str(request.url))
    local_http = external.scheme == "http" and external.hostname in (
        "localhost", "127.0.0.1", "::1",
    )
    response.set_cookie(name, value, max_age=int(lives.total_seconds()), path=path,
                        httponly=True, secure=not local_http, samesite="lax")


def sign_in(db: Session, user: User, request: Request, response: Response) -> dict:
    set_secret(request, response, auth.COOKIE_NAME, auth.issue_token(db, user.id, "web"), auth.LIFETIMES["web"])
    response.headers["Cache-Control"] = "no-store"
    return get_my_profile(db, user.id)


def _address(user: User, city: str, address: str | None) -> None:
    user.city = city
    user.lat, user.lng = CITY_CENTRES[city]
    user.address_text = address or f"{city} centre"


@router.post("/eval/token", dependencies=[limit("eval", 300)])
def eval_token(body: EvalProfile, db: Database, response: Response):
    user = User(id=new_user_id(db), is_eval=True, diet=body.diet, allergens=body.allergens, budget=body.budget)
    _address(user, body.city, None)
    db.add(user)
    db.flush()
    response.headers["Cache-Control"] = "no-store"
    return {"token": auth.issue_token(db, user.id, "eval")}


@router.post("/signup", dependencies=[limit("signup", 40)])
def signup(body: Signup, request: Request, response: Response, db: Database):
    check_origin(request, required=False)
    password_hash = auth.hash_password(body.password.get_secret_value())
    user = User(
        id=new_user_id(db), email=body.email, password_hash=password_hash,
        name=body.name, diet=body.diet, allergens=body.allergens, budget=body.budget,
    )
    _address(user, body.city, body.address_text)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "Unable to create this account.") from None
    return sign_in(db, user, request, response)


@router.post("/login", dependencies=[limit("login", 10)])
def login(body: Login, request: Request, response: Response, db: Database):
    check_origin(request, required=False)
    uid = auth.login(request.app.state.sessions, body.email, body.password.get_secret_value())
    if uid is None:
        raise HTTPException(401, "Invalid email or password.")
    if body.code and not second_step.may_try(request.app.state.sessions, uid):
        return _code_refused("TOO_MANY_CODES")
    act_for(db, uid)
    # Turning the step on takes the same lock. So this log-in either sees it, or is signed out by it.
    user = load_user(db, uid, lock=True)
    if second_step.is_on(db, uid):
        if not body.code:
            return _code_refused("CODE_NEEDED")
        if not second_step.accepts(db, uid, request.app.state.settings.secret_key.get_secret_value(), body.code):
            return _code_refused("CODE_WRONG")
    return sign_in(db, user, request, response)


def _code_refused(problem: str) -> JSONResponse:
    return JSONResponse({"error": {"code": problem, "message": second_step.MESSAGES[problem]}}, 401)


@router.post("/logout")
def logout(request: Request, response: Response, db: Database, uid: CurrentUser):
    auth.revoke(db, uid, "web", request.cookies[auth.COOKIE_NAME])
    response.delete_cookie(auth.COOKIE_NAME)
    return {"ok": True}


@router.get("/profile")
def profile(db: Database, uid: CurrentUser, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return get_my_profile(db, uid)


@router.patch("/profile")
@router.post("/profile")
def update_profile(body: ProfileUpdate, db: Database, uid: CurrentUser):
    user = load_user(db, uid, lock=True)
    if body.city or body.address_text:
        city = body.city or user.city
        previous = user.address_text if user.city == city else None
        _address(user, city, body.address_text or previous)
    for field in ("diet", "allergens", "budget"):
        value = getattr(body, field)
        if value is not None:
            setattr(user, field, value)
    db.flush()
    return get_my_profile(db, uid)


@router.post("/mcp/token")
def create_token(db: Database, uid: CurrentUser, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"token": auth.issue_token(db, uid, "mcp")}


@router.post("/mcp/token/revoke")
def revoke_tokens(db: Database, uid: CurrentUser):
    auth.revoke(db, uid, "mcp")
    return {"ok": True}
