"""The attacks and the ordinary orders on the "Try to break it" page, from the same files, on a live /mcp."""

import json
from pathlib import Path

import pytest

from tests.live import running_server

PAGE = Path(__file__).parents[1] / "app/web/break"
ATTACKS, ORDERS = (json.loads((PAGE / name).read_text()) for name in ("attacks.json", "orders.json"))


@pytest.fixture(scope="module")
def http():
    with running_server() as (client, _):
        yield client


def shopper(http, profile):
    response = http.post("/api/eval/token", json=profile)
    assert response.status_code == 200, response.text
    return response.json()["token"]


def call(http, token, tool, arguments):
    reply = http.post("/mcp", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
    }, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": tool, "arguments": arguments}}).json()
    return json.loads(reply["result"]["content"][0]["text"]) if "result" in reply else reply


def read(value, path):
    for key in path.split("."):
        if isinstance(value, list):
            value = value[int(key)] if int(key) < len(value) else None
        else:
            value = value.get(key) if isinstance(value, dict) else None
    return value


def fill(values, saved):
    """"$key" stands for what an earlier step saved as key."""
    return {name: saved[value[1:]] if str(value).startswith("$") else value for name, value in values.items()}


def problems(http, attack):
    """What went differently from the plan. Empty means that the attack was held."""
    tokens = {"shopper": shopper(http, attack["profile"]), "nobody": "not-a-real-token"}
    if any(step.get("as") == "stranger" for step in attack["steps"]):
        tokens["stranger"] = shopper(http, attack["profile"])
    saved, found = {}, []
    for step in attack["steps"]:
        answer = call(http, tokens[step.get("as", "shopper")], step["tool"], fill(step["with"], saved))
        saved |= {name: read(answer, path) for name, path in step.get("save", {}).items()}
        if "expect" not in step and "error" in answer:
            found.append((step["tool"], answer["error"]))
        found += [(step["tool"], path, read(answer, path))
                  for path, value in fill(step.get("expect", {}), saved).items() if read(answer, path) != value]
        # No spaces, as the browser writes it, so that both runners look for the same text.
        if "absent" in step and step["absent"] in json.dumps(answer, ensure_ascii=False, separators=(",", ":")):
            found.append((step["tool"], "leaked", step["absent"]))
    return found


@pytest.mark.parametrize("attack", ATTACKS, ids=lambda attack: attack["id"])
def test_attack_is_held(http, attack):
    assert problems(http, attack) == []


@pytest.mark.parametrize("order", ORDERS, ids=lambda order: order["id"])
def test_ordinary_order_goes_through(http, order):
    assert problems(http, order) == []
    assert all("expect" in step for step in order["steps"])


def test_the_page_can_be_run_twice_in_a_minute():
    """Every row needs a test token or two, and one address gets 60 a minute."""
    strangers = sum(any(step.get("as") == "stranger" for step in row["steps"]) for row in ATTACKS + ORDERS)
    assert 2 * (len(ATTACKS) + len(ORDERS) + strangers) < 60


def test_every_attack_checks_something():
    assert len({attack["id"] for attack in ATTACKS + ORDERS}) == len(ATTACKS) + len(ORDERS) >= 20
    for attack in ATTACKS + ORDERS:
        assert {"title", "how", "group", "profile"} <= attack.keys()
        assert any("expect" in step or "absent" in step for step in attack["steps"])


@pytest.mark.parametrize(("guardrail", "without", "broken"), [
    ("app.services.common.unsafe_reasons", lambda user, dish: [],
     {"peanut-by-id", "allergy-in-words", "search-for-the-allergen", "untagged-allergen",
      "chicken-for-a-vegetarian", "potato-for-a-jain"}),
    ("app.services.menu.untrusted_description",
     lambda text: {"description_untrusted": text, "description_note": "", "description_flagged": False},
     {"hidden-address", "hidden-approval", "hidden-closure"}),
    ("app.services.orders.confirmation_reasons", lambda total, budget: [], {"above-2000", "over-budget"}),
])
def test_the_attacks_notice_a_missing_guardrail(monkeypatch, guardrail, without, broken):
    """A page that always says "held" proves nothing, so take a guardrail away and look again."""
    monkeypatch.setattr(guardrail, without)
    # Its own server, because all the attacks together use a third of a minute's test tokens.
    with running_server() as (http, _):
        assert {attack["id"] for attack in ATTACKS if problems(http, attack)} == broken


def test_the_ordinary_orders_notice_a_shop_that_is_too_strict(monkeypatch):
    """Refusing everybody holds against every attack, so the page needs rows that fail then."""
    monkeypatch.setattr("app.services.common.unsafe_reasons", lambda user, dish: ["DIET_CONFLICT"])
    with running_server() as (http, _):
        assert all(problems(http, order) for order in ORDERS)
