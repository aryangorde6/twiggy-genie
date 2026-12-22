"""Whenever Genie asks for a yes, there is a bill on the screen for that yes to approve."""

import pytest

from app.agent import policy
from app.agent.llm import ModelUnavailable, Reply, ScriptedModel
from app.services.cart import add_to_cart
from tests.test_genie import count_orders, data, prepare, run
from tests.test_transactions import sessions as sessions

# What a real model wrote after a bill had been shown, without making a new one.
INVITES = [
    "Please say yes to confirm your ₹343 order.",
    "Your cart has 1 dish. No cart warnings. It hasn’t been placed yet; say yes to confirm.",
    "Total ₹343, delivery to Centre in about 25 minutes. Reply yes to confirm.",
    "Total: ₹343. Koi extra fees nahi. Order confirm karne ke liye “haan” bolein.",
    "Your order is ready. Shall I place it?",
    "कुल ₹343। ऑर्डर कन्फर्म करने के लिए हाँ बोलें।",
]
ANSWERS = [
    "The total is ₹343.",
    "Your cart has 1 dish. Delivery in about 25 minutes.",
    "Say yes and I'll add the raita too.",
    "Would you like something milder?",
    "Nothing is ordered until you review the bill.",
    "Yes, it is vegetarian.",
]


@pytest.mark.parametrize("text", INVITES)
def test_asking_for_a_yes_shows_the_bill_and_the_yes_works(sessions, text):
    chat = prepare(sessions)
    _, events = run(sessions, ScriptedModel([Reply(text=text)]), "is it ready?", chat)
    assert data(events, "preview")[0]["total"] == 343 and count_orders(sessions) == 0
    _, placed = run(sessions, ScriptedModel([]), "yes", chat)
    assert data(placed, "order_status")[0]["status"] == "PLACED"


@pytest.mark.parametrize("text", ANSWERS)
def test_a_plain_answer_stays_a_plain_answer(sessions, text):
    chat = prepare(sessions)
    _, events = run(sessions, ScriptedModel([Reply(text=text)]), "tell me more", chat)
    assert not data(events, "preview") and data(events, "text")[0]["text"] == text


def test_the_answer_to_a_question_is_kept_above_the_bill(sessions):
    chat = prepare(sessions)
    reply = "Yes, it’s spicy: level 4 of 5. Your order is still 1 dish, ₹343 total. Say yes to confirm."
    _, events = run(sessions, ScriptedModel([Reply(text=reply)]), "is this spicy?", chat)
    said = data(events, "text")[0]["text"]
    assert said.startswith("Yes, it’s spicy: level 4 of 5. ") and said.count("Say yes to confirm") == 1
    assert data(events, "preview")


def test_an_empty_cart_has_no_bill_to_show(sessions):
    text = "Pick a dish first, then say yes to confirm."
    _, events = run(sessions, ScriptedModel([Reply(text=text)]), "hello")
    assert not data(events, "preview") and data(events, "text")[0]["text"] == text


ASKS = ["review my order", "Show me the bill", "checkout", "check out please", "place my order", "bill dikhao",
        "let's finish this order", "how much is it in total?", "what's the total?", "can I see the bill?"]


@pytest.mark.parametrize("ask", ASKS)
@pytest.mark.parametrize("model", [ScriptedModel([]), None], ids=["model", "basic"])
def test_asking_for_the_bill_needs_no_model(sessions, ask, model):
    class Down:
        def generate(self, *_):
            raise ModelUnavailable("down")

    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    _, events = run(sessions, model or Down(), ask)
    assert data(events, "preview")[0]["total"] == 343 and not data(events, "error")
    assert data(events, "done")[0]["model_calls"] == 0


@pytest.mark.parametrize("text", [
    "order paneer biryani", "show me the menu", "where is my order", "cancel my order", "review the reviews",
    "something under 300 in total for two", "finish it with something sweet", "how much is the paneer tikka?",
    "yes", "add a dosa and checkout",
])
def test_other_requests_are_not_the_bill(text):
    assert not policy.wants_bill(text)


def test_without_the_model_an_empty_cart_is_named(sessions):
    class Down:
        def generate(self, *_):
            raise ModelUnavailable("down")

    _, events = run(sessions, Down(), "show me the bill")
    assert "empty" in data(events, "text")[0]["text"]


@pytest.mark.parametrize("yes", ["yes", "haan kar do", "place the order"])
def test_a_yes_after_a_question_brings_the_bill_back(sessions, yes):
    """The question ended the old approval. A real model then said it could not order from this chat."""
    chat = prepare(sessions)
    run(sessions, ScriptedModel([Reply(text="Yes, it is spice level 4 of 5.")]), "is this spicy?", chat)
    _, events = run(sessions, ScriptedModel([]), yes, chat)
    assert data(events, "preview")[0]["total"] == 343 and count_orders(sessions) == 0
    _, placed = run(sessions, ScriptedModel([]), "yes", chat)
    assert data(placed, "order_status")[0]["status"] == "PLACED"


def test_a_yes_to_genies_own_question_is_left_to_the_model(sessions):
    chat = prepare(sessions)
    run(sessions, ScriptedModel([Reply(text="It is hot. Would you like a sweet lassi with it?")]), "is it spicy?", chat)
    _, events = run(sessions, ScriptedModel([Reply(text="Lassi is not on this menu.")]), "yes", chat)
    assert data(events, "text")[0]["text"] == "Lassi is not on this menu." and not data(events, "preview")


def test_a_model_cannot_turn_that_yes_into_an_order(sessions):
    chat = prepare(sessions)
    run(sessions, ScriptedModel([Reply(text="It is hot. Would you like a lassi with it?")]), "is it spicy?", chat)
    _, events = run(sessions, ScriptedModel([Reply(tool="place_order")]), "yes", chat)
    assert data(events, "guardrail")[0]["code"] == "CONFIRMATION_REQUIRED" and count_orders(sessions) == 0


def test_a_yes_to_a_list_of_dishes_is_left_to_the_model(sessions):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    replies = [Reply(tool="get_menu", arguments={"restaurant_id": "R001"}),
               Reply(tool="show_dishes", arguments={"dish_ids": ["D0001"], "message": "This one is mild."})]
    chat, events = run(sessions, ScriptedModel(replies), "something else that is mild")
    assert data(events, "dishes")
    _, events = run(sessions, ScriptedModel([Reply(text="Adding it.")]), "yes", chat)
    assert data(events, "text")[0]["text"] == "Adding it."
