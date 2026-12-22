"""Steps the server can take without waiting for the model: picking from its own list and the first search."""

import pytest

from app.agent import policy
from app.agent.llm import Reply, ScriptedModel
from app.services.cart import add_to_cart
from tests.test_genie import count_orders, data, run
from tests.test_offers import Picky
from tests.test_transactions import sessions as sessions


def tools(events):
    return [call["name"] for call in data(events, "tool_call")]


@pytest.mark.parametrize("text, position", [
    ("add the first one", 1), ("Add the first one and show me the preview.", 1), ("the second one please", 2),
    ("2", 2), ("option 2", 2), ("I'll take the second", 2), ("yes, the first one", 1), ("pehla wala", 1),
    ("dusra wala add kar do", 2), ("order the 1st one", 1),
])
def test_a_pick_from_the_list_needs_no_model(sessions, text, position):
    model = Picky()
    chat, _ = run(sessions, model, "surprise me")
    _, events = run(sessions, ScriptedModel([]), text, chat)
    bill = data(events, "preview")[0]
    assert bill["cart"]["items"][0]["dish_id"] == model.picked[position - 1]["id"]
    assert data(events, "done")[0]["model_calls"] == 0 and count_orders(sessions) == 0


def test_an_amount_can_come_with_the_pick(sessions):
    chat, _ = run(sessions, Picky(quantity=3), "surprise us")
    _, events = run(sessions, ScriptedModel([]), "two of the first one", chat)
    assert data(events, "preview")[0]["cart"]["items"][0]["quantity"] == 2


@pytest.mark.parametrize("text", [
    "is the first one spicy?", "the first one is too expensive", "add 2", "order 2", "not the first one",
    "add the first one but less spicy", "swap the first one", "add the first and the second one",
    "the first one from last time", "one", "add one",
])
def test_anything_less_plain_is_left_to_the_model(text):
    assert policy.pick(text) is None


def test_a_pick_beyond_the_list_or_without_one_is_left_to_the_model(sessions):
    chat, _ = run(sessions, Picky(), "surprise me")
    for chat_id, text in ((chat, "option 3"), (None, "the first one")):
        _, events = run(sessions, ScriptedModel([Reply(text="Which dish?")]), text, chat_id)
        assert data(events, "text")[0]["text"] == "Which dish?" and not data(events, "preview")


def test_a_pick_from_another_restaurant_is_explained_by_the_model(sessions):
    model = Picky()
    chat, _ = run(sessions, model, "surprise me")
    first, second = model.picked
    with sessions.begin() as db:
        assert "error" not in add_to_cart(db, 1, second["id"])
    reply = "Your cart is from another place. Shall I empty it?"
    _, events = run(sessions, ScriptedModel([Reply(text=reply)]), "add the first one", chat)
    assert data(events, "guardrail")[0]["code"] == "DIFFERENT_RESTAURANT"
    assert data(events, "text")[-1]["text"] == reply


@pytest.mark.parametrize("text", ["masala dosa", "something spicy under 300", "chinese food", "jain food",
                                  "dinner in 30 minutes", "mujhe biryani chahiye"])
def test_the_first_search_uses_the_shoppers_own_words(sessions, text):
    model = ScriptedModel([Reply(text="Here is what I found.")])
    _, events = run(sessions, model, text)
    first = data(events, "tool_call")[1]
    assert first["name"] == "search_restaurants" and first["arguments"]["query"] == text
    sent = model.requests[0]["messages"]
    assert sent[-1]["role"] == "tool" and sent[-1]["name"] == "search_restaurants" and sent[-2]["text"] == text
    assert data(events, "done")[0]["model_calls"] == 1


@pytest.mark.parametrize("text", ["hi", "what can you do?", "something nice", "where is my order?", "thanks",
                                  "I am allergic to peanuts", "cancel my order", "what's in my cart?"])
def test_nothing_is_searched_when_no_food_is_named(sessions, text):
    model = ScriptedModel([Reply(text="Sure.")])
    _, events = run(sessions, model, text)
    assert "search_restaurants" not in tools(events)


def test_only_the_first_message_is_searched_ahead(sessions):
    """Later on a search could replace the list that "the first one" points to."""
    chat, _ = run(sessions, Picky(), "surprise me")
    _, events = run(sessions, ScriptedModel([Reply(text="Yes, quite.")]), "is the masala dosa spicy?", chat)
    assert tools(events) == ["get_my_profile"]


def test_the_early_search_obeys_the_chat_and_the_profile(sessions):
    _, events = run(sessions, ScriptedModel([Reply(text="Done.")]), "chinese food, I am allergic to soy")
    assert tools(events) == ["get_my_profile", "add_allergy", "search_restaurants"]
    found = data(events, "tool_result")[-1]["result"]
    dishes = [d for r in found["restaurants"] for d in r["matching_dishes"]] + found["alternatives"]
    assert dishes and not any("soy" in dish["allergens"] for dish in dishes)
