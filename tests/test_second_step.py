"""The optional second step at log-in: a code from an authenticator app, after the password."""

import base64
import time

import httpx
import pytest
from sqlalchemy import select

from app import second_step
from app.config import Settings
from app.models import ApiToken, RateWindow, SecondStep
from tests.live import running_server

ASHA = {"email": "asha@example.org", "password": "correct passphrase"}
PROFILE = {"city": "Pune", "diet": "veg", "name": "Asha"}
OPTIONS = {"mcp_allowed_hosts": "127.0.0.1:*"}


@pytest.fixture
def live():
    with running_server(settings=Settings(secret_key="s" * 32, **OPTIONS)) as (http, sessions):
        http.headers["Origin"] = str(http.base_url).rstrip("/")
        assert http.post("/api/signup", json=ASHA | PROFILE).status_code == 200
        yield http, sessions


@pytest.fixture
def clock(monkeypatch):
    """A test may not wait half a minute for the next code."""
    now = [time.time()]
    monkeypatch.setattr(second_step.time, "time", lambda: now[0])
    return now


def code(key: str, clock) -> str:
    return second_step.code_at(base64.b32decode(key), int(clock[0] // 30))


def turn_on(http, clock) -> str:
    key = http.post("/api/second-step", json={"password": ASHA["password"]}).json()["key"]
    answer = http.post("/api/second-step/on", json={"code": code(key, clock)})
    assert answer.status_code == 200 and http.get("/api/second-step").json() == {"on": True, "available": True}
    clock[0] += 60
    return key


@pytest.mark.parametrize("at, shown", [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"),
                                       (2000000000, "279037"), (20000000000, "353130")])
def test_codes_are_the_ones_in_the_standard(at, shown):
    """RFC 6238, appendix B. Any authenticator app works because it follows the same table."""
    assert second_step.code_at(b"12345678901234567890", at // 30) == shown


def test_a_password_alone_is_not_enough_any_more(live, clock):
    http, _ = live
    key = turn_on(http, clock)
    with httpx.Client(base_url=http.base_url, trust_env=False) as thief:
        answer = thief.post("/api/login", json=ASHA)
        assert answer.status_code == 401 and answer.json()["error"]["code"] == "CODE_NEEDED"
        assert thief.post("/api/login", json=ASHA | {"password": "a wrong guess"}).json() == {"detail": "Invalid email or password."}
        wrong = "000000" if code(key, clock) != "000000" else "111111"
        assert thief.post("/api/login", json=ASHA | {"code": wrong}).json()["error"]["code"] == "CODE_WRONG"
        for odd in ("12345", "abcdef", "१२३४५६", "1234567"):
            assert thief.post("/api/login", json=ASHA | {"code": odd}).status_code == 422
        assert not thief.cookies and thief.get("/api/profile").status_code == 401
        right = code(key, clock)
        assert thief.post("/api/login", json=ASHA | {"code": f"{right[:3]} {right[3:]}"}).status_code == 200
        assert thief.get("/api/profile").json()["name"] == "Asha"


def test_a_code_works_once_and_only_for_a_minute_or_so(live, clock):
    http, _ = live
    key = turn_on(http, clock)
    used = code(key, clock)
    assert http.post("/api/login", json=ASHA | {"code": used}).status_code == 200
    assert http.post("/api/login", json=ASHA | {"code": used}).status_code == 401
    seen_over_the_shoulder = code(key, [clock[0] + 30])
    clock[0] += 90
    assert http.post("/api/login", json=ASHA | {"code": seen_over_the_shoulder}).status_code == 401
    assert http.post("/api/login", json=ASHA | {"code": code(key, clock)}).status_code == 200


def test_guessing_codes_runs_out(live, clock, monkeypatch):
    http, sessions = live
    monkeypatch.setattr(second_step, "TRIES_AN_HOUR", 4)
    key = turn_on(http, clock)
    for _ in range(3):
        assert http.post("/api/second-step/off", json={"code": "000000"}).status_code == 409
    answer = http.post("/api/login", json=ASHA | {"code": code(key, clock)})
    assert answer.status_code == 401 and answer.json()["error"]["code"] == "TOO_MANY_CODES"
    # Other people's clean-up may not shorten the hour.
    clock[0] += 1800
    http.post("/api/eval/token", json={"city": "Pune", "diet": "veg"})
    assert http.post("/api/login", json=ASHA | {"code": code(key, clock)}).json()["error"]["code"] == "TOO_MANY_CODES"
    with sessions() as db:
        assert [len(row.attempts) for row in db.scalars(select(RateWindow))].count(4) == 1
    clock[0] += 1900
    assert http.post("/api/login", json=ASHA | {"code": code(key, clock)}).status_code == 200


def test_turning_it_on_needs_the_password_and_a_first_code(live, clock):
    http, sessions = live
    assert http.get("/api/second-step").json() == {"on": False, "available": True}
    assert http.post("/api/second-step", json={"password": "a wrong guess"}).status_code == 403
    first = http.post("/api/second-step", json={"password": ASHA["password"]}).json()
    assert first["link"] == f"otpauth://totp/Twiggy%3Aasha%40example.org?secret={first['key']}&issuer=Twiggy"
    # Until a code has come back, nobody is locked out by a key they never saved.
    assert http.post("/api/login", json=ASHA).status_code == 200
    second = http.post("/api/second-step", json={"password": ASHA["password"]}).json()
    assert second["key"] != first["key"]
    assert http.post("/api/second-step/on", json={"code": code(first["key"], clock)}).status_code == 409
    assert http.post("/api/second-step/on", json={"code": code(second["key"], clock)}).status_code == 200
    # The key is shown once, and the database alone can't make codes.
    assert http.post("/api/second-step", json={"password": ASHA["password"]}).status_code == 409
    with sessions() as db:
        row = db.scalar(select(SecondStep))
        assert second["key"] not in repr(vars(row))
        assert second_step.shared_key("another secret", row.salt) != base64.b32decode(second["key"])


def test_turning_it_on_signs_everybody_else_out(live, clock):
    http, sessions = live
    with httpx.Client(base_url=http.base_url, trust_env=False) as other:
        assert other.post("/api/login", json=ASHA).status_code == 200
        turn_on(http, clock)
        assert other.get("/api/profile").status_code == 401 and http.get("/api/profile").status_code == 200
    with sessions() as db:
        assert db.scalars(select(ApiToken.revoked).where(ApiToken.kind == "web")).all().count(False) == 1


def test_turning_it_off_needs_a_code_too(live, clock):
    http, _ = live
    key = turn_on(http, clock)
    assert http.post("/api/second-step/off", json={"code": "000000"}).status_code == 409
    assert http.post("/api/second-step/off", json={"code": code(key, clock)}).json() == {"on": False}
    assert http.post("/api/login", json=ASHA).status_code == 200


def test_only_offered_where_it_can_work(live):
    """A guest never sees their password. A server without a secret of its own has nothing to build a key from."""
    http, _ = live
    guest = {"email": "guest-1@guest.invalid", "password": "nobody knows this"}
    assert http.post("/api/signup", json=guest | PROFILE).status_code == 200
    assert http.get("/api/second-step").json() == {"on": False, "available": False}
    assert http.post("/api/second-step", json={"password": guest["password"]}).status_code == 409
    with running_server(settings=Settings(**OPTIONS)) as (bare, _):
        bare.headers["Origin"] = str(bare.base_url).rstrip("/")
        bare.post("/api/signup", json=ASHA | PROFILE)
        assert bare.get("/api/second-step").json()["available"] is False
        assert bare.post("/api/second-step", json={"password": ASHA["password"]}).status_code == 409
        assert bare.post("/api/second-step/on", json={"code": "123456"}).status_code == 409
    with pytest.raises(ValueError):
        Settings(secret_key="too short")
