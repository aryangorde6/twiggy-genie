import logging
import secrets
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app import auth
from app.models import ApiToken, User
from tests.live import running_server


@pytest.fixture(scope="module")
def live():
    with running_server() as server:
        yield server


PROFILE = {"diet": "eggetarian", "city": "bAngalore", "allergens": [" Groundnut ", "sesame"]}


def test_eval_contract_fresh_profile_and_bounds(live):
    http, sessions = live
    owners = set()
    for _ in range(2):
        response = http.post("/api/eval/token", json=PROFILE)
        assert response.status_code == 200 and list(response.json()) == ["token"]
        token = response.json()["token"]
        with sessions() as db:
            saved = db.get(ApiToken, auth.token_hash(token))
            assert saved.kind == "eval"
            assert timedelta(hours=23, minutes=59) < saved.expires_at - datetime.now(UTC) <= timedelta(days=1)
            user = db.get(User, saved.user_id)
            assert user.is_eval and user.budget == 500 and user.city == "Bengaluru"
            assert user.diet == "eggetarian" and user.allergens == ["peanut", "sesame"]
            assert user.address_text == "Bengaluru centre" and user.lat == 12.9716
            owners.add(user.id)
    assert len(owners) == 2
    for patch in [
        {"diet": "vegan"}, {"city": "Paris"}, {"allergens": ["x"] * 21},
        {"allergens": ["x" * 41]}, {"allergens": [1]}, {"budget": 0}, {"budget": True},
        {"budget": 100001}, {"user_id": 123}, {"address_text": "Another address"},
    ]:
        assert http.post("/api/eval/token", json=PROFILE | patch).status_code == 422
    # What a test script may well send. Without a token it could not run a single task.
    for patch, diet in [({"budget": None}, "eggetarian"), ({"budget": "500"}, "eggetarian"), ({"budget": 500.0}, "eggetarian"),
                        ({"allergens": None}, "eggetarian"), ({"allergens": "peanut"}, "eggetarian"), ({"diet": "Jain"}, "jain"),
                        ({"diet": "non-veg"}, "nonveg"), ({"diet": "Vegetarian"}, "veg"), ({"diet": "Non-Vegetarian"}, "nonveg")]:
        response = http.post("/api/eval/token", json=PROFILE | patch)
        assert response.status_code == 200, patch
        with sessions() as db:
            user = db.get(User, db.get(ApiToken, auth.token_hash(response.json()["token"])).user_id)
            assert user.diet == diet and user.budget == 500
    for budget in [1, 100000]:
        data = PROFILE | {"budget": budget, "allergens": ["x" * 40] * 20}
        assert http.post("/api/eval/token", json=data).status_code == 200


def test_session_profile_and_token_separation(live, caplog):
    caplog.set_level(logging.INFO)
    http, sessions = live
    origin = {"Origin": str(http.base_url).rstrip("/")}
    password = secrets.token_urlsafe(24)
    login = {"email": "Web@example.org", "password": password}
    assert http.get("/api/profile").status_code == 401
    result = http.post("/api/signup", json=PROFILE | login | {"name": "Ada"})
    assert result.status_code == 200
    cookie = result.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert "password" not in result.text
    web = http.cookies[auth.COOKIE_NAME]
    assert http.post("/mcp", headers={"Authorization": f"Bearer {web}"}).status_code == 401
    assert http.post("/api/mcp/token").status_code == 403
    assert http.post("/api/profile", headers={"Origin": "https://wrong.example.org"}, json={}).status_code == 403
    assert http.patch("/api/profile", json={}).status_code == 403
    patch = {"budget": 720, "diet": "jain", "allergens": ["curd"], "city": "Bombay", "address_text": "Home"}
    profile = http.patch("/api/profile", headers=origin, json=patch).json()
    assert profile["city"] == "Mumbai" and profile["allergens"] == ["dairy"]
    assert http.get("/api/profile").json() == profile
    assert http.post("/api/profile", headers=origin, json={"user_id": 2}).status_code == 422
    with sessions() as db:
        row = db.scalar(select(User).where(User.email == "web@example.org"))
        assert row.lat == 19.076 and row.lng == 72.8777
        assert row.password_hash.startswith("scrypt-v1$")
    with httpx.Client(base_url=http.base_url, trust_env=False) as other:
        second = login | {"email": "other@example.org"}
        assert other.post("/api/signup", json=PROFILE | second).status_code == 200
        assert other.get("/api/profile").json()["city"] == "Bengaluru"
        assert other.post("/api/profile", json={"budget": 50}, headers=origin).status_code == 200
        assert http.get("/api/profile").json()["budget"] == 720
    token = http.post("/api/mcp/token", headers=origin).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert http.get("/mcp", headers=headers).status_code == 405
    assert http.post("/api/mcp/token/revoke", headers=origin).status_code == 200
    assert http.get("/mcp", headers=headers).status_code == 401
    assert http.post("/api/logout", headers=origin).status_code == 200
    assert http.get("/api/profile").status_code == 401
    with sessions() as db:
        assert auth.token_owner(db, web, ("web",)) is None
    wrong = http.post("/api/login", json=login | {"password": "incorrect"})
    missing = http.post("/api/login", json=login | {"email": "nobody@example.org"})
    assert wrong.status_code == missing.status_code == 401 and wrong.json() == missing.json()
    assert http.post("/api/login", json=login).json() == profile
    invalid = http.post("/api/login", json=login | {"email": "invalid"})
    assert invalid.status_code == 422 and password not in invalid.text
    if any(value in caplog.text for value in [password, token, web, http.cookies[auth.COOKIE_NAME]]):
        pytest.fail("A credential appeared in the logs")


def test_remote_cookie_is_secure(live):
    http, _ = live
    data = PROFILE | {"email": "secure@example.org", "password": secrets.token_urlsafe()}
    response = http.post("/api/signup", headers={"Host": "twiggy.example.org"}, json=data)
    assert "secure" in response.headers["set-cookie"].lower()


def test_ip_limits_even_on_invalid_credentials():
    with running_server() as (http, _):
        for _ in range(300):
            assert http.post("/api/eval/token", json=PROFILE).status_code == 200
        assert http.post("/api/eval/token", json=PROFILE).status_code == 429
        for path, most in [("/api/signup", 40), ("/api/login", 10)]:
            for _ in range(most):
                assert http.post(path, json={}).status_code == 422
            assert http.post(path, json={}).status_code == 429
