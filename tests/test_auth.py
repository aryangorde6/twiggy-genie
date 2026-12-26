import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest

from app import auth
from app.config import Settings
from app.geo import canonical_city
from app.models import ApiToken
from tests.live import running_server


def test_scrypt_unique_salts_and_invalid_logins(db, make_user):
    user = make_user()
    user.is_eval = False
    user.email = "one@example.org"
    user.password_hash = auth.hash_password("correct passphrase")
    assert user.password_hash != auth.hash_password("correct passphrase")
    assert "correct passphrase" not in user.password_hash
    def login(email, password):
        return auth.login(lambda: nullcontext(db), email, password)

    assert login(user.email, "correct passphrase") == user.id
    assert login(user.email, "wrong passphrase") is None
    assert login("missing@example.org", "wrong passphrase") is None


def test_a_crowd_of_passwords_waits_its_turn(monkeypatch):
    now, most = [], []

    def scrypt(*_, **__):
        now.append(1)
        most.append(len(now))
        time.sleep(0.02)
        now.pop()
        return bytes(32)

    monkeypatch.setattr(auth.hashlib, "scrypt", scrypt)
    with ThreadPoolExecutor(12) as people:
        list(people.map(auth.hash_password, ["correct passphrase"] * 12))
    assert len(most) == 12 and max(most) == 2


def test_no_database_connection_is_held_while_a_password_is_checked(monkeypatch):
    real, held = auth.hashlib.scrypt, []
    account = {"email": "slow@example.org", "password": "correct passphrase"}
    with running_server(settings=Settings(mcp_allowed_hosts="127.0.0.1:*", secret_key="s" * 32)) as (client, _):
        def scrypt(*args, **kwargs):
            held.append(client.app.state.sessions.kw["bind"].pool.checkedout())
            return real(*args, **kwargs)

        monkeypatch.setattr(auth.hashlib, "scrypt", scrypt)
        assert client.post("/api/signup", json=account | {"city": "Pune", "diet": "veg"}).status_code == 200
        assert client.post("/api/login", json=account).status_code == 200
        assert client.post("/api/login", json=account | {"password": "wrong passphrase"}).status_code == 401
        origin = {"Origin": str(client.base_url).rstrip("/")}
        assert client.post("/api/second-step", json={"password": account["password"]}, headers=origin).status_code == 200
    assert held == [0, 0, 0, 0]


def test_scoped_tokens_expiry_and_revocation(db, make_user):
    a, b = make_user().id, make_user().id
    for kind in ["web", "mcp", "eval"]:
        raw = auth.issue_token(db, a, kind)
        row = db.get(ApiToken, auth.token_hash(raw))
        assert row.token_hash != raw and len(row.token_hash) == 64
        assert len(raw) >= 43
        assert auth.token_owner(db, raw, ("mcp", "eval")) == (None if kind == "web" else a)
        assert auth.token_owner(db, raw, ("web",)) == (a if kind == "web" else None)
        auth.revoke(db, b, kind, raw)
        assert auth.token_owner(db, raw, (kind,)) == a
        if kind == "eval":
            assert timedelta(hours=23, minutes=59) < row.expires_at - datetime.now(UTC) <= timedelta(days=1)
            row.expires_at = datetime.now(UTC)
        else:
            auth.revoke(db, a, kind, raw)
        assert auth.token_owner(db, raw, (kind,)) is None


def test_sliding_window_is_per_ip_and_action(db, monkeypatch):
    monkeypatch.setattr(auth.time, "time", lambda: 100.0)
    for _ in range(60):
        assert auth.allow_request(db, "a", "eval", 60)
    assert not auth.allow_request(db, "a", "eval", 60)
    assert auth.allow_request(db, "b", "eval", 60)
    assert auth.allow_request(db, "a", "login", 10)
    monkeypatch.setattr(auth.time, "time", lambda: 160.0)
    assert auth.allow_request(db, "a", "eval", 60)


@pytest.mark.parametrize("name, city", [
    ("Bangalore", "Bengaluru"), ("Bombay", "Mumbai"), ("new DELHI", "Delhi"),
    ("Madras", "Chennai"), ("poona", "Pune"), (" HYDERABAD ", "Hyderabad"),
])
def test_city_aliases(name, city):
    assert canonical_city(name) == city


def test_personal_token_lasts_sixty_days(db, make_user):
    raw = auth.issue_token(db, make_user().id, "mcp")
    expires = db.get(ApiToken, auth.token_hash(raw)).expires_at
    assert timedelta(days=59, hours=23, minutes=59) < expires - datetime.now(UTC) <= timedelta(days=60)
