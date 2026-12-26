import hashlib
import secrets
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from threading import BoundedSemaphore, Lock
from typing import Literal

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from app.models import ApiToken, RateWindow, User
from app.rows import hold

Kind = Literal["web", "mcp", "eval"]
LIFETIMES = {"web": timedelta(days=7), "mcp": timedelta(days=60), "eval": timedelta(hours=24)}
COOKIE_NAME = "twiggy_session"
LONGEST_LIMIT = 3600
# Hashing takes 32 MB and a whole core, on purpose. A crowd waits its turn instead of using up the server.
_hashing = BoundedSemaphore(2)


def _derive(password: str, salt: bytes) -> bytes:
    with _hashing:
        return hashlib.scrypt(
            password.encode("utf-8", "surrogatepass"), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024 * 1024, dklen=32,
        )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt-v1${salt.hex()}${_derive(password, salt).hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    # Do the same expensive work for an unknown account as for a wrong password.
    if stored is None:
        salt, expected = bytes(16), bytes(32)
    else:
        version, salt_hex, digest = stored.split("$")
        if version != "scrypt-v1":
            return False
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest)
    matches = secrets.compare_digest(_derive(password, salt), expected)
    return stored is not None and matches


def login(sessions: sessionmaker, email: str, password: str) -> int | None:
    """The user's id. The slow check comes after the lookup, when no database connection is held."""
    with sessions() as db:
        hold(db, email)
        user = db.scalar(select(User).where(User.email == email, User.is_eval.is_(False)))
    if not verify_password(password, user.password_hash if user else None):
        return None
    return user.id


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: Session, user_id: int, kind: Kind) -> str:
    raw = secrets.token_urlsafe(32)
    db.add(ApiToken(
        user_id=user_id, token_hash=token_hash(raw), kind=kind,
        expires_at=datetime.now(UTC) + LIFETIMES[kind],
    ))
    db.flush()
    return raw


def valid_token(db: Session, token: str | None, kinds: tuple[Kind, ...]) -> ApiToken | None:
    if not token:
        return None
    hold(db, token_hash(token))
    return db.scalar(select(ApiToken).where(
        ApiToken.token_hash == token_hash(token),
        ApiToken.kind.in_(kinds),
        ApiToken.revoked.is_(False),
        ApiToken.expires_at > datetime.now(UTC),
    ))


def token_owner(db: Session, token: str | None, kinds: tuple[Kind, ...]) -> int | None:
    found = valid_token(db, token, kinds)
    return found.user_id if found else None


def revoke(db: Session, user_id: int, kind: Kind, token: str | None = None) -> None:
    statement = update(ApiToken).where(ApiToken.user_id == user_id, ApiToken.kind == kind)
    if token is not None:
        statement = statement.where(ApiToken.token_hash == token_hash(token))
    db.execute(statement.values(revoked=True))


def allow_request(db: Session, ip: str, action: str, limit: int, seconds: int = 60) -> bool:
    """A rolling minute, or longer, shared across workers. Commit attempts even on failed logins."""
    bucket = token_hash(f"{action}:{ip}")
    now = time.time()
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    db.execute(
        # Touching the row locks it until the commit. Without that, somebody else's clean-up can take it away.
        insert(RateWindow).values(bucket=bucket, attempts=[], last_seen=now)
        .on_conflict_do_update(index_elements=["bucket"], set_={"last_seen": now})
    )
    window = db.scalars(
        select(RateWindow).where(RateWindow.bucket == bucket).execution_options(populate_existing=True)
    ).one()
    attempts = [at for at in window.attempts if at > now - seconds]
    if len(attempts) >= limit:
        return False
    window.attempts = [*attempts, now]
    # A row that somebody holds is not old, and two callers who wait for each other's would both be stuck.
    old = select(RateWindow.bucket).where(RateWindow.last_seen <= now - LONGEST_LIMIT).with_for_update(skip_locked=True)
    db.execute(delete(RateWindow).where(RateWindow.bucket.in_(old)))
    return True


class Pace:
    """Requests in this minute for each caller, in memory: a database row for every tool call would cost more
    than the call. A second server would count for itself."""

    def __init__(self):
        self.minute, self.counts, self.lock = 0, Counter(), Lock()

    def allow(self, caller: object, most: int) -> bool:
        minute = int(time.time() // 60)
        with self.lock:
            if minute != self.minute:
                self.minute, self.counts = minute, Counter()
            self.counts[caller] += 1
            return self.counts[caller] <= most
