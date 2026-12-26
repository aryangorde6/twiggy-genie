"""An optional second step at log-in: the six digits an authenticator app shows (TOTP, RFC 6238)."""

import hmac
import secrets
import time
from base64 import b32encode

from sqlalchemy.orm import Session, sessionmaker

from app import auth
from app.models import SecondStep
from app.services import common

HALF_MINUTE = 30
TRIES_AN_HOUR = 10
MESSAGES = {
    "CODE_NEEDED": "Enter the 6 digits that your authenticator app shows.",
    "CODE_WRONG": "That code is wrong, too old or already used. Try the next one.",
    "TOO_MANY_CODES": "Too many codes were tried. Wait an hour.",
}


def shared_key(secret: str, salt: str) -> bytes:
    """What the person's app and Twiggy both know. The database holds only the salt, so a copy of it makes no codes."""
    return hmac.digest(secret.encode(), salt.encode(), "sha256")[:20]


def code_at(key: bytes, turn: int) -> str:
    """The code for one half minute, counted from 1970."""
    digest = hmac.digest(key, turn.to_bytes(8, "big"), "sha1")
    start = digest[-1] & 15
    return f"{(int.from_bytes(digest[start:start + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06}"


def is_on(db: Session, uid: int) -> bool:
    step = db.get(SecondStep, uid)
    return step is not None and step.active


def start(db: Session, uid: int, secret: str) -> str | None:
    """A new key to type into the app. Nothing changes at log-in until its first code has come back.

    None when the step is on already, perhaps since a moment ago from another browser. That key must stay.
    """
    common.load_user(db, uid, lock=True)
    step = db.get(SecondStep, uid, populate_existing=True) or SecondStep(user_id=uid, last_turn=0, active=False)
    if step.active:
        return None
    step.salt = secrets.token_urlsafe(16)
    db.add(step)
    return b32encode(shared_key(secret, step.salt)).decode()


def may_try(sessions: sessionmaker, uid: int) -> bool:
    """Counted in a transaction of its own, so that a refused try still counts.

    Call it before the request's own session has a connection. Requests that hold one and wait for a second
    can use up all there are, and then nobody gets on.
    """
    with sessions.begin() as db:
        return auth.allow_request(db, str(uid), "code", TRIES_AN_HOUR, seconds=3600)


def accepts(db: Session, uid: int, secret: str, code: str) -> bool:
    """A code works once, and half a minute early or late, because clocks differ."""
    common.load_user(db, uid, lock=True)
    if step := db.get(SecondStep, uid, populate_existing=True):
        key, now = shared_key(secret, step.salt), int(time.time() // HALF_MINUTE)
        for turn in (now - 1, now, now + 1):
            if turn > step.last_turn and secrets.compare_digest(code_at(key, turn), code):
                step.last_turn = turn
                return True
    return False
