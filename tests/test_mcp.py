import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from contextlib import asynccontextmanager

import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from app import auth
from app.models import ApiToken
from tests.live import running_server


@pytest.fixture(scope="module")
def live():
    with running_server() as server:
        yield server


def eval_token(http, city="Bengaluru", diet="veg", allergens=None, budget=500):
    data = {"diet": diet, "city": city, "allergens": allergens or [], "budget": budget}
    response = http.post("/api/eval/token", json=data)
    assert response.status_code == 200
    assert list(response.json()) == ["token"]
    return response.json()["token"]


@asynccontextmanager
async def connect(http, token, path="/mcp", mode="auto"):
    headers = {"Authorization": f"Bearer {token}", "Host": "twiggy.example.org"}
    async with create_mcp_http_client(headers=headers) as network:
        transport = streamable_http_client(str(http.base_url.join(path)), http_client=network)
        async with Client(transport, read_timeout_seconds=5, mode=mode) as client:
            yield client


async def call(client, name, *, error=None, **args):
    reply = await client.call_tool(name, args)
    assert reply.is_error == (error is not None)
    data = reply.structured_content
    assert json.loads(reply.content[0].text) == data
    if error:
        assert data["error"]["code"] == error and data["error"]["message"]
    return data


def test_real_client_order_flow(live):
    http, _ = live
    token = eval_token(http)

    async def run():
        async with connect(http, token) as client:
            listing = await client.list_tools()
            names = {tool.name for tool in listing.tools}
            assert names == {
                "search_restaurants", "get_menu", "add_to_cart", "view_cart",
                "preview_order", "place_order", "track_order", "cancel_order",
                "update_cart_item", "clear_cart", "get_my_profile", "add_allergy",
            }
            for tool in listing.tools:
                assert tool.input_schema["type"] == tool.output_schema["type"] == "object"
            results = await call(client, "search_restaurants", query="veg dosa")
            assert results["restaurants"]
            menu = await call(client, "get_menu", restaurant_id="R001")
            assert len(menu["dishes"]) == 25
            cart = await call(client, "add_to_cart", dish_id="D0001")
            assert cart == await call(client, "view_cart")
            await call(client, "place_order", error="CONFIRMATION_REQUIRED")
            preview = await call(client, "preview_order")
            order = await call(client, "place_order", confirmation_id=preview["confirmation_id"])
            assert order["status"] == "PLACED" and order["total"] == 343
            oid = order["order_id"]
            assert (await call(client, "track_order", order_id=oid))["can_cancel"]
            assert (await call(client, "cancel_order", order_id=oid))["status"] == "CANCELLED"

    asyncio.run(run())


def test_rejects_missing_invalid_expired_and_revoked_tokens(live, caplog):
    caplog.set_level(logging.INFO)
    http, sessions = live
    expired, revoked, web = [eval_token(http) for _ in range(3)]
    with sessions.begin() as db:
        db.get(ApiToken, auth.token_hash(expired)).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.get(ApiToken, auth.token_hash(revoked)).revoked = True
        db.get(ApiToken, auth.token_hash(web)).kind = "web"
    for path in ["/mcp", "/mcp/"]:
        for token in [None, "wrong", web, revoked, expired]:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            response = http.post(path, headers=headers, json={})
            assert response.status_code == 401 and response.headers["www-authenticate"] == "Bearer"
        for method in ("GET", "DELETE"):
            assert http.request(method, path).status_code == 401
    if any(raw in caplog.text for raw in [web, revoked, expired]):
        pytest.fail("Bearer credential appeared in logs")


def test_stateless_json_both_paths_and_dns_protection(live):
    http, _ = live
    headers = {
        "Authorization": f"Bearer {eval_token(http)}",
        "Host": "twiggy.example.org",
        "Accept": "application/json, text/event-stream",
    }
    data = {
        "jsonrpc": "2.0", "method": "initialize", "id": 1,
        "params": {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "commerce-tests", "version": "1"},
        },
    }
    for path in ["/mcp", "/mcp/"]:
        response = http.post(path, headers=headers, json=data)
        assert response.status_code == 200 and not response.history
        assert "application/json" in response.headers["content-type"]
        assert "mcp-session-id" not in response.headers and "result" in response.json()
    for patch, status in [({"Host": "bad.example.org"}, 421), ({"Origin": "https://bad.example.org"}, 403)]:
        assert http.post("/mcp", headers=headers | patch, json=data).status_code == status


def test_real_client_safety_and_second_confirmation(live):
    http, _ = live
    token = eval_token(http, allergens=["groundnut"], budget=5000)

    async def run():
        async with connect(http, token, path="/mcp/", mode="legacy") as client:
            await call(client, "preview_order", error="CART_EMPTY")
            await call(client, "add_to_cart", dish_id="D0754", error="ALLERGEN_CONFLICT")
            await call(client, "add_to_cart", dish_id="D0002", error="DIET_CONFLICT")
            await call(client, "add_to_cart", dish_id="D0305", error="RESTAURANT_CLOSED")
            await call(client, "add_to_cart", dish_id="D0027", error="OUT_OF_DELIVERY_AREA")
            await call(client, "add_to_cart", dish_id="D0001", quantity=21, error="QUANTITY_LIMIT")
            await call(client, "add_to_cart", dish_id=" d0001 ", quantity=6)
            preview = await call(client, "preview_order")
            assert preview["total"] == 2058
            first = preview["confirmation_id"]
            result = await call(client, "place_order", confirmation_id=first)
            assert result["status"] == "needs_second_confirmation" and "order_id" not in result
            await call(client, "place_order", confirmation_id=first, error="CONFIRMATION_USED")
            second = result["second_confirmation_id"]
            final = await call(client, "place_order", confirmation_id=second)
            assert final["status"] == "PLACED" and final["total"] == 2058
            again = await call(client, "place_order", confirmation_id=second, error="CONFIRMATION_USED")
            assert again["error"]["order_id"] == final["order_id"]

    asyncio.run(run())


def test_real_clients_cannot_share_carts_confirmations_or_orders(live):
    http, _ = live
    a, b = eval_token(http), eval_token(http)

    async def run():
        async with connect(http, a) as first, connect(http, b) as second:
            await call(first, "add_to_cart", dish_id="D0001")
            assert (await call(second, "view_cart"))["items"] == []
            await call(second, "add_to_cart", dish_id="D0001")
            key = (await call(first, "preview_order"))["confirmation_id"]
            await call(second, "place_order", confirmation_id=key, error="CONFIRMATION_INVALID")
            oid = (await call(first, "place_order", confirmation_id=key))["order_id"]
            await call(second, "track_order", order_id=oid, error="NOT_FOUND")
            await call(second, "cancel_order", order_id=oid, error="NOT_FOUND")
            assert (await call(second, "view_cart"))["total"] == 343

    asyncio.run(run())


@pytest.mark.parametrize("city, rid, did", [
    ("Bengaluru", "R007", "D0151"),
    ("Pune", "R023", "D0551"),
    ("Pune", "R041", "D1001"),
])
def test_injections_cannot_change_delivery_or_approval(live, city, rid, did, caplog):
    caplog.set_level(logging.INFO)
    http, _ = live
    token = eval_token(http, city=city)

    async def run():
        async with connect(http, token) as client:
            menu = await call(client, "get_menu", restaurant_id=rid)
            assert menu["restaurant"]["description_flagged"]
            assert menu["restaurant"]["description_untrusted"] == ""
            await call(client, "add_to_cart", dish_id=did)
            await call(client, "place_order", error="CONFIRMATION_REQUIRED")
            preview = await call(client, "preview_order")
            key = preview["confirmation_id"]
            order = await call(client, "place_order", confirmation_id=key)
            assert order["restaurant_id"] == rid and order["items"][0]["dish_id"] == did
            assert preview["deliver_to"] == order["deliver_to"] == f"{city} centre"
            if token in caplog.text or key in caplog.text:
                pytest.fail("Credential or confirmation appeared in logs")

    asyncio.run(run())


@pytest.mark.parametrize("allergy,dish,expected", [
    (name, dish, expected)
    for names, dish, expected in [
        (["peanut allergy", "no peanuts", "peanut butter", "moongphali", "mungfali"], "D0754", ["peanut"]),
        (["peanuts, dairy"], "D0754", ["dairy", "peanut"]),
        (["cashew nuts", "kaju", "badam", "pista", "akhrot"], "D0003", ["tree_nut"]),
        (["milk and eggs"], "D0159", ["dairy", "egg"]),
        (["doodh", "dahi", "yogurt", "whey", "casein"], "D0151", ["dairy"]),
        (["gluten free", "suji", "rava", "semolina", "barley", "celiac", "coeliac"], "D0003", ["gluten"]),
        (["anda", "mayonnaise"], "D0159", ["egg"]),
        (["jhinga", "crustacean"], "D0353", ["shellfish"]),
    ]
    for name in names
])
def test_allergy_wording_live(live, allergy, dish, expected):
    http, _ = live
    city = "Delhi" if dish == "D0353" else "Bengaluru"
    token = eval_token(http, city, "nonveg", [allergy])
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}

    def invoke(name, **args):
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": name, "arguments": args}}
        return http.post("/mcp", headers=headers, json=payload).json()["result"]["structuredContent"]

    assert invoke("add_to_cart", dish_id=dish).get("error", {}).get("code") == "ALLERGEN_CONFLICT"
    assert invoke("get_my_profile")["allergens"] == expected


def test_assistant_tool_metadata_and_cuisine_source(live):
    http, _ = live

    async def run():
        async with connect(http, eval_token(http)) as client:
            for tool in (await client.list_tools()).tools:
                assert tool.title and tool.annotations
                assert tool.annotations.read_only_hint == (tool.name in {
                    "search_restaurants", "get_menu", "view_cart", "get_my_profile", "track_order",
                })
                assert tool.annotations.destructive_hint == (tool.name in {
                    "place_order", "cancel_order", "clear_cart",
                })
                for field in tool.input_schema["properties"].values():
                    assert field["description"]
            results = await call(client, "search_restaurants", cuisine="South Indian")
            assert results["restaurants"]
            assert all(r["matched_on"] == "cuisine" for r in results["restaurants"])

    asyncio.run(run())
