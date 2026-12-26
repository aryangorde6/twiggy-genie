import asyncio
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
import pytest
from mcp import Client, types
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
async def connect(http, token, path="/mcp", mode="auto", **options):
    headers = {"Authorization": f"Bearer {token}", "Host": "twiggy.example.org"}
    async with create_mcp_http_client(headers=headers) as network:
        transport = streamable_http_client(str(http.base_url.join(path)), http_client=network)
        async with Client(transport, read_timeout_seconds=5, mode=mode, **options) as client:
            yield client


async def call(client, name, *, error=None, **args):
    reply = await client.call_tool(name, args)
    assert reply.is_error == (error is not None)
    data = json.loads(reply.content[0].text)
    if error:
        # That place is promised to the output schema. Apps that check it would hide our reason.
        assert "structured_content" not in reply.model_fields_set
        assert data["error"]["code"] == error and data["error"]["message"]
    else:
        assert reply.structured_content == data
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


def test_every_refusal_reaches_an_app_that_checks_answers_against_the_schema(live):
    """Found with a real app: it replaced "you are allergic to this" by "Invalid parameters"."""
    http, _ = live
    headers = {"Authorization": f"Bearer {eval_token(http)}", "Accept": "application/json, text/event-stream"}

    def ask(method, **params):
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return http.post("/mcp", headers=headers, json=payload).json()["result"]

    tools = [tool["name"] for tool in ask("tools/list")["tools"]]
    assert len(tools) == 12
    for name in tools:
        refusal = ask("tools/call", name=name, arguments={"not_a_field": 1})
        assert refusal["isError"] and "structuredContent" not in refusal
        assert json.loads(refusal["content"][0]["text"])["error"]["message"]


def test_a_dummy_argument_does_not_keep_an_app_from_the_bill(live):
    """Some apps send a "random_string" to every tool that takes nothing. Emptying a cart stays strict."""
    http, _ = live
    headers = {"Authorization": f"Bearer {eval_token(http)}", "Accept": "application/json, text/event-stream"}

    def call(name, **arguments):
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        return json.loads(http.post("/mcp", headers=headers, json=payload).json()["result"]["content"][0]["text"])

    call("add_to_cart", dish_id="D0001")
    assert call("view_cart", user_id=None)["total"] == 343 and call("get_my_profile", dummy="")["budget"]
    assert call("preview_order", random_string="x")["confirmation_id"]
    for name, argument in (("clear_cart", "dish_id"), ("preview_order", "deliver_to")):
        assert call(name, **{argument: "D0001"})["error"]["code"] == "INVALID_INPUT" and call("view_cart")["items"]


def test_a_question_about_templates_gets_an_empty_list(live):
    """There are none, but apps ask, and some show a missing answer as a fault."""
    http, _ = live

    async def run():
        async with connect(http, eval_token(http)) as client:
            assert (await client.list_resource_templates()).resource_templates == []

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
            assert response.status_code == 401 and response.headers["www-authenticate"].startswith("Bearer ")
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
        return json.loads(http.post("/mcp", headers=headers, json=payload).json()["result"]["content"][0]["text"])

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


def shopper_token(live, **profile):
    """A personal token, the kind a shopper makes on the profile page for the assistant they use."""
    http, sessions = live
    owner = eval_token(http, **profile)
    with sessions.begin() as db:
        return auth.issue_token(db, auth.token_owner(db, owner, ("eval",)), "mcp")


def answers(asked, *replies):
    """The app's own dialog. It records what the person was shown and gives their answers in turn."""
    left = list(replies)

    async def dialog(context, params):
        asked.append(params.message)
        action, content = left.pop(0)
        return types.ElicitResult(action=action, content=content)
    return dialog


YES, NO = ("accept", {"order": True}), ("decline", None)


@pytest.mark.parametrize("reply", [NO, ("cancel", None), ("decline", {"order": True}), ("accept", {"order": False}), ("accept", {})])
def test_the_person_answers_for_a_personal_token_not_the_assistant(live, reply):
    http, _ = live
    token = shopper_token(live)
    asked = []

    async def run():
        async with connect(http, token, elicitation_callback=answers(asked, reply, YES)) as client:
            await call(client, "add_to_cart", dish_id="D0001")
            key = (await call(client, "preview_order"))["confirmation_id"]
            # The assistant sends the id without waiting for anyone. The person has not said yes.
            await call(client, "place_order", confirmation_id=key, error="DECLINED")
            assert (await call(client, "view_cart"))["total"] == 343
            assert not (await call(client, "get_my_profile"))["recent_orders"]
            order = await call(client, "place_order", confirmation_id=key)
            assert order["status"] == "PLACED"

    asyncio.run(run())
    assert len(asked) == 2 and "₹343" in asked[0] and "from" in asked[0]


def test_the_person_is_asked_twice_above_2000(live):
    http, _ = live
    token = shopper_token(live, budget=5000)
    asked = []

    async def run():
        async with connect(http, token, elicitation_callback=answers(asked, YES, NO, YES)) as client:
            await call(client, "add_to_cart", dish_id="D0001", quantity=6)
            key = (await call(client, "preview_order"))["confirmation_id"]
            step = await call(client, "place_order", confirmation_id=key)
            assert step["status"] == "needs_second_confirmation"
            second = step["second_confirmation_id"]
            await call(client, "place_order", confirmation_id=second, error="DECLINED")
            assert (await call(client, "place_order", confirmation_id=second))["status"] == "PLACED"

    asyncio.run(run())
    assert len(asked) == 3
    assert all("₹2058" in question for question in asked)
    assert "above ₹2,000" in asked[1] and "still" in asked[1]


def test_a_dead_confirmation_is_refused_without_bothering_the_person(live):
    http, _ = live
    token = shopper_token(live)
    asked = []

    async def run():
        async with connect(http, token, elicitation_callback=answers(asked, YES)) as client:
            await call(client, "place_order", confirmation_id="invented", error="CONFIRMATION_INVALID")
            await call(client, "place_order", error="CONFIRMATION_REQUIRED")
            await call(client, "add_to_cart", dish_id="D0001")
            key = (await call(client, "preview_order"))["confirmation_id"]
            await call(client, "update_cart_item", dish_id="D0001", quantity=2)
            await call(client, "place_order", confirmation_id=key, error="CART_CHANGED")
            assert not asked

    asyncio.run(run())


def test_a_script_with_a_test_token_orders_with_the_id_alone(live):
    """Nobody is there to answer. The organisers' own tests work like this."""
    http, _ = live
    asked = []

    async def run():
        async with connect(http, eval_token(http), elicitation_callback=answers(asked, NO)) as client:
            await call(client, "add_to_cart", dish_id="D0001")
            key = (await call(client, "preview_order"))["confirmation_id"]
            assert (await call(client, "place_order", confirmation_id=key))["status"] == "PLACED"

    asyncio.run(run())
    assert not asked


@pytest.fixture
def shopper(live):
    """One person with a browser, and a token in an assistant that can't show Twiggy's question."""
    http, _ = live
    with httpx.Client(base_url=http.base_url, trust_env=False, timeout=10) as browser:
        assert browser.post("/api/signup", json={
            "email": f"{secrets.token_hex(6)}@example.org", "password": "correct passphrase",
            "city": "Bengaluru", "diet": "veg", "budget": 5000}).status_code == 200
        browser.headers["Origin"] = str(http.base_url).rstrip("/")
        yield browser, browser.post("/api/mcp/token").json()["token"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_an_app_without_the_dialog_sends_the_person_to_twiggys_own_page(live, shopper, mode):
    http, _ = live
    browser, token = shopper

    async def run():
        async with connect(http, token, mode=mode) as client:
            await call(client, "add_to_cart", dish_id="D0001")
            bill = await call(client, "preview_order")
            key = bill["confirmation_id"]
            # The link comes with the bill, so the person says yes once and not twice.
            assert f"/yes/#{key} and press yes" in bill["message_for_user"]
            assert bill["next_step"].startswith("Nothing is ordered yet.") and "own page" in bill["next_step"]
            # However often the assistant tries, nothing is ordered.
            for _ in range(3):
                step = await call(client, "place_order", confirmation_id=key)
                assert step["status"] == "waiting_for_yes" and "order_id" not in step
                assert step["next_step"].startswith("Nothing is ordered yet.") and "wait" in step["next_step"]
            page, _, wanted = step["approve_at"].partition("#")
            assert urlsplit(page).path == "/yes/" and wanted == key
            assert step["approve_at"] in step["message_for_user"] and "₹343" in step["message_for_user"]
            assert browser.get("/yes/").status_code == 200
            assert browser.get("/api/orders").json()["orders"] == []

            shown = browser.get(f"/api/orders/preview/{key}").json()
            assert shown["total"] == 343 and shown["cart"]["restaurant_name"] and shown["deliver_to"]
            bought = browser.post("/api/orders", json={"confirmation_id": key}).json()
            assert bought["status"] == "PLACED"
            # The person comes back and says so. The assistant learns what the yes bought, and buys nothing new.
            for _ in range(2):
                assert (await call(client, "place_order", confirmation_id=key))["order_id"] == bought["order_id"]
            assert len(browser.get("/api/orders").json()["orders"]) == 1

    asyncio.run(run())


def test_the_page_asks_twice_above_2000_and_the_first_id_still_finds_the_order(live, shopper):
    http, _ = live
    browser, token = shopper

    async def run():
        async with connect(http, token) as client:
            await call(client, "add_to_cart", dish_id="D0001", quantity=6)
            key = (await call(client, "preview_order"))["confirmation_id"]
            await call(client, "place_order", confirmation_id=key)
            second = browser.post("/api/orders", json={"confirmation_id": key}).json()
            assert second["status"] == "needs_second_confirmation"
            # The assistant could guess that this is a good moment. It is still not its yes to give.
            await call(client, "place_order", confirmation_id=key, error="CONFIRMATION_USED")
            waiting = await call(client, "place_order", confirmation_id=second["second_confirmation_id"])
            assert waiting["status"] == "waiting_for_yes"
            bought = browser.post("/api/orders", json={"confirmation_id": second["second_confirmation_id"]}).json()
            assert (await call(client, "place_order", confirmation_id=key))["order_id"] == bought["order_id"]

    asyncio.run(run())


def test_the_yes_belongs_to_the_shoppers_browser_not_to_a_token(live, shopper):
    http, _ = live
    browser, token = shopper
    mine = {"Authorization": f"Bearer {token}"}
    assert http.post("/api/cart/items", headers=mine, json={"dish_id": "D0001"}).status_code == 200
    key = http.post("/api/orders/preview", headers=mine).json()["confirmation_id"]
    # The plain web API is no way around it.
    assert http.post("/api/orders", headers=mine, json={"confirmation_id": key}).json()["status"] == "waiting_for_yes"
    assert http.post("/api/chat", headers=mine, json={"message": "yes"}).status_code == 403
    # Someone else's bill can't be seen or approved.
    other = {"Authorization": f"Bearer {eval_token(http)}"}
    assert http.get(f"/api/orders/preview/{key}", headers=other).status_code == 409
    assert http.post("/api/orders", headers=other, json={"confirmation_id": key}).json()["error"]["code"] == "CONFIRMATION_INVALID"
    assert browser.post("/api/orders", json={"confirmation_id": key}).json()["status"] == "PLACED"


def test_a_dead_bill_is_refused_before_anyone_is_sent_to_the_page(live, shopper):
    http, _ = live
    browser, token = shopper

    async def run():
        async with connect(http, token) as client:
            await call(client, "place_order", error="CONFIRMATION_REQUIRED")
            await call(client, "place_order", confirmation_id="invented", error="CONFIRMATION_INVALID")
            await call(client, "add_to_cart", dish_id="D0001")
            key = (await call(client, "preview_order"))["confirmation_id"]
            await call(client, "place_order", confirmation_id=key)
            await call(client, "update_cart_item", dish_id="D0001", quantity=2)
            # The link the person holds is for the old cart. It must not order the new one.
            assert browser.get(f"/api/orders/preview/{key}").json()["error"]["code"] == "CART_CHANGED"
            assert browser.post("/api/orders", json={"confirmation_id": key}).json()["error"]["code"] == "CART_CHANGED"
            await call(client, "place_order", confirmation_id=key, error="CART_CHANGED")

    asyncio.run(run())


def test_every_unfinished_order_tells_the_assistant_to_stop_and_wait(live):
    http, _ = live

    async def run():
        async with connect(http, eval_token(http, budget=5000)) as client:
            await call(client, "add_to_cart", dish_id="D0001", quantity=6)
            bill = await call(client, "preview_order")
            second = await call(client, "place_order", confirmation_id=bill["confirmation_id"])
            for step in (bill, second):
                assert "/yes/" not in step["message_for_user"]
                assert "ordered" in step["next_step"][:24] and "end your turn and wait" in step["next_step"]
                assert "₹2058" in step["message_for_user"] and bill["cart"]["restaurant_name"] in step["message_for_user"]
            # A run that was told to finish by itself may take the first yes as given, never the second.
            assert "unattended run" in bill["next_step"]
            assert "Do not call place_order again now" in second["next_step"] and "task ends here" in second["next_step"]

    asyncio.run(run())
