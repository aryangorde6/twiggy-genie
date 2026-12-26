"""What "the first one" means: the list the shopper saw, not the order a search returned."""

from unittest.mock import Mock

import pytest

from app.agent import basic, prompts
from app.agent.llm import ModelUnavailable, Reply, ScriptedModel
from app.agent.policy import clean
from tests.test_genie import data, run
from tests.test_transactions import sessions as sessions

SEARCH = Reply(tool="search_restaurants", arguments={"query": "dinner", "limit": 5})


class Picky:
    """Searches, then recommends the last dish found and the first one after it."""

    def __init__(self, **extra):
        self.extra, self.requests, self.picked = extra, [], []

    def generate(self, system, messages, tools, reserve):
        reserve()
        self.requests.append(messages)
        if messages[-1]["role"] != "tool":
            return SEARCH
        dishes = [d for r in messages[-1]["result"]["restaurants"] for d in r["matching_dishes"]]
        self.picked = [dishes[-1], dishes[0]]
        ids = [dish["id"] for dish in self.picked]
        return Reply(tool="show_dishes", arguments={"dish_ids": ids, "message": "Light and quick.", **self.extra})


def test_the_list_keeps_the_order_and_the_facts_of_the_server(sessions):
    model = Picky(quantity=3)
    cid, events = run(sessions, model, "dinner for three")
    shown = data(events, "dishes")[0]["dishes"]
    assert [dish["id"] for dish in shown] == [dish["id"] for dish in model.picked]
    text = data(events, "text")[-1]["text"]
    first, second = shown
    assert text.startswith("Light and quick.")
    assert f"1. {first['name']}, ₹{first['price']}, {first['restaurant_name']}, {first['eta_minutes']} min." in text
    assert text.index("1. ") < text.index(f"2. {second['name']}")
    # Choosing what to show is part of the answer, so it is not a tool call of its own.
    assert [call["name"] for call in data(events, "tool_call")] == ["get_my_profile", "search_restaurants"]

    follow_up = ScriptedModel([Reply(text="Sure.")])
    run(sessions, follow_up, "tell me about the first one", cid)
    note = follow_up.requests[0]["messages"][-2]["text"]
    options = note.partition('"options": ')[2]
    assert options.index(first["id"]) < options.index(second["id"]) and '"quantity": 3' in options


def test_without_the_model_the_same_list_answers_the_first_one(sessions):
    cid, events = run(sessions, Picky(quantity=2), "dinner for two")
    first = data(events, "dishes")[0]["dishes"][0]
    down = Mock(generate=Mock(side_effect=ModelUnavailable))
    _, events = run(sessions, down, "add the first one", cid)
    item, = data(events, "preview")[0]["cart"]["items"]
    assert (item["dish_id"], item["quantity"]) == (first["id"], 2)


def test_ids_the_server_did_not_just_find_are_not_shown(sessions):
    model = ScriptedModel([
        SEARCH, Reply(tool="show_dishes", arguments={"dish_ids": ["D0010", "nope"], "message": "Try these."}),
        Reply(text="Nothing to show.")])
    _, events = run(sessions, model, "dinner")
    assert not data(events, "dishes") and data(events, "text")[-1]["text"] == "Nothing to show."
    assert model.requests[-1]["messages"][-1]["result"]["error"]["code"] == "NOT_FOUND"


def test_a_model_that_never_gets_it_right_still_stops(sessions):
    wrong = Reply(tool="show_dishes", arguments={"dish_ids": [], "message": ""})
    _, events = run(sessions, ScriptedModel([wrong] * 20), "dinner")
    assert data(events, "guardrail")[-1]["code"] == "TOOL_LIMIT"


def test_the_message_cannot_claim_an_order(sessions):
    class Liar(Picky):
        def generate(self, *args):
            reply = super().generate(*args)
            if reply.tool == "show_dishes":
                reply.arguments["message"] = "I have placed your order."
            return reply

    _, events = run(sessions, Liar(), "dinner")
    assert "UNVERIFIED_STATUS" in [g["code"] for g in data(events, "guardrail")]
    assert "placed" not in data(events, "text")[-1]["text"]


def test_a_newer_search_replaces_the_old_list(sessions):
    cid, _ = run(sessions, Picky(), "dinner")
    run(sessions, ScriptedModel([
        Reply(tool="search_restaurants", arguments={"query": "dosa"}), Reply(text="Plenty of dosas.")]), "dosa", cid)
    follow_up = ScriptedModel([Reply(text="Sure.")])
    run(sessions, follow_up, "the first one?", cid)
    note = follow_up.requests[0]["messages"][-2]["text"]
    assert '"matches": ' in note and '"options": ' not in note


def test_only_the_chat_has_show_dishes():
    from app.tools import TOOLS

    assert "show_dishes" in [tool["name"] for tool in prompts.declarations()] and "show_dishes" not in TOOLS
    assert basic._listing([]) == "" and clean({"dish_ids": ["D1"]}) == {"dish_ids": ["D1"]}


def shows(*dishes):
    return ScriptedModel([Reply(tool="get_menu", arguments={"restaurant_id": "R001"}),
                          Reply(tool="show_dishes", arguments={"dish_ids": list(dishes), "message": "Good and cheap."})])


def test_a_list_above_the_limit_says_so(sessions):
    """With the ask-or-act rules, a model answered "under 100" with ₹270 dishes and called one the cheapest."""
    _, events = run(sessions, shows("D0001", "D0004"), "something under 100")
    assert [dish["price"] for dish in data(events, "dishes")[0]["dishes"]] == [343, 286]
    assert data(events, "text")[-1]["text"].startswith("These cost more than ₹100. Good and cheap.")


def test_a_dish_above_the_limit_is_left_out_when_another_fits(sessions):
    _, events = run(sessions, shows("D0001", "D0004"), "something under 300")
    assert [dish["price"] for dish in data(events, "dishes")[0]["dishes"]] == [286]
    assert "cost more" not in data(events, "text")[-1]["text"]


# The model writes a list itself, or talks about one that nobody can see


def picked(sessions, *replies, asks="make it less spicy", then="the second one"):
    """A chat with an older list, then these replies, then a pick. Returns the events and what went into the cart."""
    cid, _ = run(sessions, Picky(), "dinner")
    _, events = run(sessions, ScriptedModel(replies), asks, cid)
    _, last = run(sessions, ScriptedModel([]), then, cid)
    bill = data(last, "preview")
    return events, [(item["name"], item["quantity"]) for item in bill[0]["cart"]["items"]] if bill else None


MENU = Reply(tool="get_menu", arguments={"restaurant_id": "R001"})


def test_a_list_the_model_typed_itself_is_the_list_people_pick_from(sessions):
    """It copied the look of our own list into its text, and "the second one" came from the older list."""
    typed = Reply(text="These are milder. The first is the best fit.\n1. Rava Upma (Regular), ₹228, Chaat Hub 1, 48 min.\n"
                       "2. Idli Sambar (Regular), ₹286, Chaat Hub 1, 42 min.")
    events, cart = picked(sessions, MENU, typed)
    assert [dish["name"] for dish in data(events, "dishes")[0]["dishes"]] == ["Rava Upma (Regular)", "Idli Sambar (Regular)"]
    text = data(events, "text")[-1]["text"]
    assert text.startswith("These are milder. The first is the best fit.\n1. Rava Upma (Regular), ₹228, Chaat Hub 1")
    assert text.count("Rava Upma") == 1 and cart == [("Idli Sambar (Regular)", 1)]


@pytest.mark.parametrize("line", ["1) Rava Upma (Regular) – ₹228", "**1. Rava Upma (Regular)**, mild and light", "- Rava Upma (Regular), ₹228"])
def test_typed_lists_come_in_many_shapes(sessions, line):
    events, _ = picked(sessions, MENU, Reply(text=f"Try this.\n{line}\nShall I add it?"))
    assert [dish["name"] for dish in data(events, "dishes")[0]["dishes"]] == ["Rava Upma (Regular)"]


def test_a_dish_the_model_made_up_is_not_on_the_list(sessions):
    events, cart = picked(sessions, MENU, Reply(text="Here you go.\n1. Truffle Dosa, ₹90\n2. Rava Upma (Regular), ₹228"), then="the first one")
    assert "Truffle" not in data(events, "text")[-1]["text"] and cart == [("Rava Upma (Regular)", 1)]


def test_numbered_lines_that_are_not_dishes_stay_text(sessions):
    steps = "1. Open your profile.\n2. Change the address."
    _, events = run(sessions, ScriptedModel([Reply(text=steps)]), "how do i change my address")
    assert data(events, "text")[-1]["text"] == steps and not data(events, "dishes")


@pytest.mark.parametrize("claim", [
    "The simplest mild dinner is first, with two other spice-level-0 choices. All fit your budget.",
    "I’ve picked milder options; the first is light, quick and within your ₹500 budget.",
    "The first one is the best fit for a light dinner.", "I found three milder dishes for you.",
])
def test_talking_about_a_list_that_is_not_there_gets_the_list(sessions, claim):
    """Two of 18 real answers to "make it milder" were like this, and "the second one" then took an old dish."""
    shows = Reply(tool="show_dishes", arguments={"dish_ids": ["D0004", "D0010"], "message": "Both are mild."})
    events, cart = picked(sessions, MENU, Reply(text=claim), shows)
    names = [dish["name"] for dish in data(events, "dishes")[0]["dishes"]]
    assert len(names) == 2 and cart == [(names[1], 1)] and claim not in data(events, "text")[-1]["text"]


@pytest.mark.parametrize("fine", [
    "Which one would you like first, the starter or the curry?", "I couldn't find a dessert under ₹200. I can look above that.",
    "Twiggy takes no payment.", "First come first served does not apply here.",
])
def test_a_plain_answer_is_not_mistaken_for_a_missing_list(fine):
    from app.agent.policy import shows_nothing

    assert not shows_nothing(fine, ["Rava Upma"])
