from datetime import UTC, datetime, timedelta

import pytest

from app import auth
from app.geo import canonical_city
from app.models import ApiToken


def test_scrypt_unique_salts_and_invalid_logins(db, make_user):
    user = make_user()
    user.is_eval = False
    user.email = "one@example.org"
    user.password_hash = auth.hash_password("correct passphrase")
    assert user.password_hash != auth.hash_password("correct passphrase")
    assert "correct passphrase" not in user.password_hash
    assert auth.login(db, user.email, "correct passphrase") == user
    assert auth.login(db, user.email, "wrong passphrase") is None
    assert auth.login(db, "missing@example.org", "wrong passphrase") is None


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
