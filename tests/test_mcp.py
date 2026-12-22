import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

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
async def connect(http, token, path="/mcp"):
    headers = {"Authorization": f"Bearer {token}", "Host": "twiggy.example.org"}
    async with create_mcp_http_client(headers=headers) as network:
        transport = streamable_http_client(str(http.base_url.join(path)), http_client=network)
        async with Client(transport, read_timeout_seconds=5) as client:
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
