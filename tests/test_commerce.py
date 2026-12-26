"""The REST commerce API: the same rules as /mcp, by cookie or bearer token."""

import json
import re
import secrets

import httpx
import pytest

from app import config
from tests.live import running_server


@pytest.fixture(scope="module")
def live():
    with running_server() as (client, sessions):
        yield client, sessions


def shopper(client, **profile):
    body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000} | profile
    token = client.post("/api/eval/token", json=body).json()["token"]
    return httpx.Client(base_url=client.base_url, trust_env=False, timeout=10,
                        headers={"Authorization": f"Bearer {token}"})


def code(response):
    return response.status_code, response.json()["error"]["code"]


def test_order_from_search_to_cancel_with_a_bearer_token(live):
    client, _ = live
    with shopper(client, allergens=["peanut"]) as api, shopper(client) as other:
        found = api.get("/api/restaurants", params={
            "query": "dosa", "max_dish_price": 343, "veg_only": "true", "min_rating": "4", "limit": 5})
        assert found.status_code == 200 and found.json()["restaurants"]
        assert all(d["price"] <= 343 for r in found.json()["restaurants"] for d in r["matching_dishes"])
        assert len(api.get("/api/restaurants/R001/menu").json()["dishes"]) == 25
        cart = api.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 2})
        assert cart.json()["total"] == 686
        assert api.patch("/api/cart/items/D0001", json={"quantity": 1}).json()["total"] == 343
        preview = api.post("/api/orders/preview").json()
        key = {"confirmation_id": preview["confirmation_id"]}
        assert code(other.post("/api/orders", json=key)) == (409, "CONFIRMATION_INVALID")
        placed = api.post("/api/orders", json=key)
        assert placed.status_code == 200 and placed.json()["status"] == "PLACED"
        assert code(api.post("/api/orders", json=key)) == (409, "CONFIRMATION_USED")
        path = "/api/orders/" + placed.json()["order_id"]
        assert api.get(path).json()["total"] == 343 and len(api.get("/api/orders").json()["orders"]) == 1
        assert code(other.get(path)) == (404, "NOT_FOUND")
        assert code(other.post(path + "/cancel")) == (404, "NOT_FOUND")
        assert other.get(path + "/events").status_code == 404
        assert api.post(path + "/cancel").json()["status"] == "CANCELLED"
        assert code(api.post(path + "/cancel")) == (409, "CANNOT_CANCEL")


def test_refusals_match_the_tools(live):
    client, _ = live
    with shopper(client, diet="veg", allergens=["peanut"], budget=500) as api:
        add = lambda dish, amount=1: api.post("/api/cart/items", json={"dish_id": dish, "quantity": amount})
        assert code(add("D0754")) == (409, "ALLERGEN_CONFLICT")
        assert code(add("D0002")) == (409, "DIET_CONFLICT")
        assert code(add("D9999")) == (404, "NOT_FOUND")
        assert add("D0001", 21).status_code == 422
        assert api.get("/api/restaurants", params={"bogus": 1}).status_code == 422
        assert code(api.post("/api/orders/preview")) == (409, "CART_EMPTY")
        assert code(api.post("/api/orders", json={"confirmation_id": "invented"})) == (409, "CONFIRMATION_INVALID")
        assert add("D0001", 2).status_code == 200
        first = api.post("/api/orders", json={
            "confirmation_id": api.post("/api/orders/preview").json()["confirmation_id"]}).json()
        assert first["status"] == "needs_second_confirmation" and first["reason"] == "over budget"
        assert api.delete("/api/cart/items/D0001").json()["items"] == []
        assert code(api.delete("/api/cart/items/D0001")) == (404, "NOT_FOUND")
        assert add("D0001").status_code == 200 and api.delete("/api/cart").json()["total"] == 0


def test_sign_in_and_origin_are_required(live):
    client, _ = live
    with httpx.Client(base_url=client.base_url, trust_env=False) as web:
        assert web.get("/api/cart").status_code == 401
        assert web.get("/api/cart", headers={"Authorization": "Bearer wrong"}).status_code == 401
        origin = str(client.base_url).rstrip("/")
        web.post("/api/signup", json={"email": "rest@example.org", "password": secrets.token_urlsafe(),
                                      "diet": "veg", "city": "Bengaluru"})
        item = {"dish_id": "D0001", "quantity": 1}
        assert web.post("/api/cart/items", json=item).status_code == 403
        assert web.post("/api/cart/items", json=item,
                        headers={"Origin": "https://other.example.org"}).status_code == 403
        assert web.post("/api/cart/items", json=item, headers={"Origin": origin}).status_code == 200
        assert web.get("/api/cart").json()["total"] == 343
        web_token = web.cookies["twiggy_session"]
        stolen = httpx.get(origin + "/api/cart", headers={"Authorization": f"Bearer {web_token}"})
        assert stolen.status_code == 401


def _events(response):
    kind = None
    for line in response.iter_lines():
        if line.startswith("event: "):
            kind = line[7:]
        elif line.startswith("data: "):
            assert kind == "order_status"
            yield json.loads(line[6:])


def _order(api):
    api.post("/api/cart/items", json={"dish_id": "D0001"})
    key = api.post("/api/orders/preview").json()["confirmation_id"]
    return "/api/orders/" + api.post("/api/orders", json={"confirmation_id": key}).json()["order_id"]


def test_tracking_pushes_every_stage_and_survives_a_reconnect(live, monkeypatch):
    client, _ = live
    # A 40-minute delivery in about two seconds.
    monkeypatch.setattr(config, "settings", config.Settings(sim_speed=1200))
    with shopper(client) as api:
        path = _order(api)
        with api.stream("GET", path + "/events") as first:
            assert first.headers["content-type"].startswith("text/event-stream")
            before = next(_events(first))["status"]
        with api.stream("GET", path + "/events") as again:
            seen = list(_events(again))
        assert seen[-1]["status"] == "DELIVERED" and seen[-1]["minutes_left"] == 0
        assert len({e["status"] for e in seen}) == len(seen)
        stages = [step["status"] for step in seen[-1]["history"]]
        assert stages == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        assert before in stages


def test_tracking_reports_a_cancellation_and_ends(live, monkeypatch):
    client, _ = live
    monkeypatch.setattr("app.api.commerce.CHECK_SECONDS", 0.1)
    with shopper(client) as api:
        path = _order(api)
        with api.stream("GET", path + "/events") as stream:
            events = _events(stream)
            assert next(events)["status"] == "PLACED"
            assert api.post(path + "/cancel").status_code == 200
            assert [e["status"] for e in events] == ["CANCELLED"]


def test_docs_page_loads_two_files_that_can_never_change(live):
    """They come from a public address, so the page names an exact version and the browser checks each fingerprint."""
    client, _ = live
    page = client.get("/docs")
    policy = page.headers["content-security-policy"]
    assert page.status_code == 200 and "unsafe-inline" not in policy
    outside = re.findall(r"<(?:script|link)[^>]*https://[^>]*>", page.text)
    assert len(outside) == 2
    for tag in outside:
        address = re.search(r'"(https://[^"]+@\d+\.\d+\.\d+/[\w.-]+)" integrity="sha384-[\w+/=]{64}" crossorigin="anonymous"', tag)[1]
        assert f"-src {address}" in policy
    assert re.search(r"script-src \S+/swagger-ui-bundle\.js 'sha256-[\w+/=]{44}';", policy)
    assert "cdn.jsdelivr" not in client.get("/healthz").headers["content-security-policy"]
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/api/restaurants", "/api/cart/items", "/api/orders/preview"} <= paths.keys()


def test_null_characters_never_reach_the_database(live):
    client, _ = live
    with shopper(client) as api:
        assert api.get("/api/restaurants", params={"query": "do\x00sa"}).json()["restaurants"]
        assert api.post("/api/cart/items", json={"dish_id": "D0001\x00"}).json()["total"] == 343
        assert api.get("/api/orders/a%00b").status_code == 404
        assert api.get("/api/orders/a%00b/events").status_code == 404
    account = {"email": "null@example.org", "password": secrets.token_urlsafe(), "diet": "veg", "city": "Pune"}
    for patch in ({"name": "A\x00"}, {"address_text": "1\x00"}, {"allergens": ["sesame\x00"]},
                  {"email": "a\x00@example.org"}):
        assert client.post("/api/signup", json=account | patch).status_code == 422
