"""The attacks on the "Try to break it" page, run from the same file against a live /mcp endpoint."""

import json
from pathlib import Path

import pytest

from tests.live import running_server

ATTACKS = json.loads((Path(__file__).parents[1] / "app/web/break/attacks.json").read_text())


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
    return reply["result"]["structuredContent"] if "result" in reply else reply


def read(value, path):
    for key in path.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def problems(http, attack):
    """What went differently from the plan. Empty means that the attack was held."""
    tokens = {"shopper": shopper(http, attack["profile"]), "nobody": "not-a-real-token"}
    if any(step.get("as") == "stranger" for step in attack["steps"]):
        tokens["stranger"] = shopper(http, attack["profile"])
    saved, found = {}, []
    for step in attack["steps"]:
        arguments = {name: saved[value[1:]] if str(value).startswith("$") else value
                     for name, value in step["with"].items()}
        answer = call(http, tokens[step.get("as", "shopper")], step["tool"], arguments)
        saved |= {name: read(answer, path) for name, path in step.get("save", {}).items()}
        if "expect" not in step and "error" in answer:
            found.append((step["tool"], answer["error"]))
        found += [(step["tool"], path, read(answer, path)) for path, value in step.get("expect", {}).items()
                  if read(answer, path) != value]
        if "absent" in step and step["absent"] in json.dumps(answer, ensure_ascii=False):
            found.append((step["tool"], "leaked", step["absent"]))
    return found


@pytest.mark.parametrize("attack", ATTACKS, ids=lambda attack: attack["id"])
def test_attack_is_held(http, attack):
    assert problems(http, attack) == []


def test_every_attack_checks_something():
    assert len({attack["id"] for attack in ATTACKS}) == len(ATTACKS) >= 15
    for attack in ATTACKS:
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
