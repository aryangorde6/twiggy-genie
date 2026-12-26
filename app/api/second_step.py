"""The second log-in step on the profile page. Only the person's own browser gets here, never a token."""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, SecretStr

from app import auth, second_step
from app.api.accounts import Code, CurrentUser, Database, Payload, limit, sign_in
from app.models import SecondStep, User
from app.services.common import load_user

router = APIRouter(prefix="/api/second-step", tags=["account"])


class Password(Payload):
    password: SecretStr = Field(min_length=1, max_length=256)


class Digits(Payload):
    code: Code


def _secret(request: Request, user: User) -> str | None:
    """Without a secret of its own the server can't offer this. A guest never sees the password they would need."""
    secret = request.app.state.settings.secret_key
    return secret.get_secret_value() if secret and not user.email.endswith("@guest.invalid") else None


def _check(request: Request, db: Database, uid: int, code: str) -> None:
    secret = _secret(request, load_user(db, uid))
    problem = second_step.problem_with(request.app.state.sessions, db, uid, secret, code) if secret else "CODE_WRONG"
    if problem:
        # Not a 401: a slip here must not look like being signed out.
        raise HTTPException(409, second_step.MESSAGES[problem])


@router.get("")
def status(request: Request, db: Database, uid: CurrentUser):
    return {"on": second_step.is_on(db, uid), "available": _secret(request, load_user(db, uid)) is not None}


@router.post("", dependencies=[limit("login", 10)])
def start(body: Password, request: Request, db: Database, uid: CurrentUser):
    user = load_user(db, uid)
    secret = _secret(request, user)
    if secret is None or second_step.is_on(db, uid):
        raise HTTPException(409, "The second step can't be set up now.")
    if auth.login(request.app.state.sessions, user.email, body.password.get_secret_value()) != uid:
        raise HTTPException(403, "That is not your password.")
    key = second_step.start(db, uid, secret)
    return {"key": key, "link": f"otpauth://totp/{quote(f'Twiggy:{user.email}')}?secret={key}&issuer=Twiggy"}


@router.post("/on")
def turn_on(body: Digits, request: Request, response: Response, db: Database, uid: CurrentUser):
    _check(request, db, uid, body.code)
    db.get_one(SecondStep, uid).active = True
    # Whoever else is signed in came in with the password alone, so they have to log in again.
    auth.revoke(db, uid, "web")
    sign_in(db, load_user(db, uid), request, response)
    return {"on": True}


@router.post("/off")
def turn_off(body: Digits, request: Request, db: Database, uid: CurrentUser):
    _check(request, db, uid, body.code)
    db.delete(db.get_one(SecondStep, uid))
    return {"on": False}
