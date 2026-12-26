"""What tripped Genie when it was talked to the way people type, not the way tests do."""

import pytest

from app.agent import policy, prompts, store
from app.agent.llm import Reply, ScriptedModel
from app.agent.loop import Genie
from app.config import Settings
from app.models import User
from app.services.cart import add_to_cart, view_cart
from tests.test_genie import count_orders, data, prepare, run
from tests.test_offers import Picky
from tests.test_quick import tools
from tests.test_transactions import sessions as sessions


def cart(sessions):
    with sessions() as db:
        return {item["name"]: item["quantity"] for item in view_cart(db, 1)["items"]}


def put(sessions, *dishes, city="Bengaluru"):
    with sessions.begin() as db:
        db.get(User, 1).city = city
        db.get(User, 1).budget = 5000
        for dish, quantity in dishes:
            assert "error" not in add_to_cart(db, 1, dish, quantity)


def change(*dishes, **extra):
    rows = [{"dish_id": dish, "quantity": quantity} for dish, quantity in dishes]
    return Reply(tool="change_cart", arguments={"dishes": rows, **extra})


# Saying no


@pytest.mark.parametrize("no", ["no", "no wait, don't order", "don't place it", "not now", "cancel it", "nahi",
                                "mat karo", "rehne do", "ruko", "ok wait a sec", "do not confirm", "नहीं"])
def test_a_plain_no_puts_the_bill_away_and_keeps_the_cart(sessions, no):
    chat = prepare(sessions)
    _, events = run(sessions, ScriptedModel([]), no, chat)
    assert "343" not in data(events, "text")[0]["text"] and not data(events, "preview")
    assert "Mysore Masala Dosa" in data(events, "text")[0]["text"] and cart(sessions)
    # That bill is gone. A yes now has to see a new one first.
    _, later = run(sessions, ScriptedModel([]), "yes", chat)
    assert not data(later, "order_status") and count_orders(sessions) == 0


@pytest.mark.parametrize("text", ["no i want chinese", "cancel my order", "no paneer", "no something else",
                                  "not this one but the second", "wait what is in it", "yes no", "haan nahi"])
def test_a_no_that_goes_on_is_a_request(text):
    assert not policy.is_no(text) and not policy.is_yes(text)


@pytest.mark.parametrize("text", [
    "Okay, no order has been placed.", "I won't place the order.", "No problem, nothing was ordered.",
    "Your cart is empty and no new order was placed.", "I can't say the order is confirmed.",
])
def test_saying_that_nothing_was_ordered_is_not_a_claim(text):
    assert not policy.claims_placement(text)


@pytest.mark.parametrize("text", ["Don't worry, your order is placed.", "Don't worry your order is placed",
                                  "No problem, your order has been placed.", "No worries! Ordered it for you. I placed it."])
def test_a_soothing_claim_is_still_a_claim(text):
    assert policy.claims_placement(text)


# How many


@pytest.mark.parametrize("text, number", [
    ("chicken biryani for two", 2), ("order 10 paneer biryanis for the office", 10), ("2 plates idli", 2),
    ("something for 2 under 500", 2), ("do log ke liye thali", 2), ("dinner for four under 900", 4),
    ("dinner for me", 1), ("order 1 biryani", 1),
    ("dosa for 300", None), ("a snack for 20 rupees", None), ("ready in 20 minutes", None), ("add the first one", None),
    ("add 1", None), ("i want two of those", None), ("make it two", None), ("order 50 idlis", None),
    ("order something spicy under 300 that arrives in 30 minutes", None),
])
def test_portions_are_read_from_the_shoppers_own_words(text, number):
    assert policy.portions(text) == number


def test_for_two_is_not_forgotten_when_the_dish_is_not_sold(sessions):
    """The first scored run found this: no chicken biryani in Pune, then one plate of the dish they picked."""
    chat, _ = run(sessions, ScriptedModel([Reply(text="No place sells that. Would you like a dosa instead?")]),
                  "chicken biryani for two")
    run(sessions, ScriptedModel([change(("D0001", 1))]), "yes, the masala one", chat)
    assert cart(sessions) == {"Mysore Masala Dosa": 2}


def test_a_list_for_two_adds_two_even_when_the_model_leaves_it_out(sessions):
    chat, _ = run(sessions, Picky(), "dosa for two")
    _, events = run(sessions, ScriptedModel([]), "add the first one", chat)
    assert data(events, "preview")[0]["cart"]["items"][0]["quantity"] == 2


def test_an_answered_request_does_not_set_the_portions_of_the_next_one(sessions):
    chat, _ = run(sessions, Picky(), "dosa for two")
    run(sessions, Picky(), "actually something mild", chat)
    _, events = run(sessions, ScriptedModel([]), "add the first one", chat)
    assert data(events, "preview")[0]["cart"]["items"][0]["quantity"] == 1


def test_one_for_themselves_and_a_second_dish_stay_one(sessions):
    chat, _ = run(sessions, ScriptedModel([Reply(text="Nothing like that. A dosa instead?")]), "biryani for two")
    run(sessions, ScriptedModel([change(("D0001", 1))]), "yes, but only for me", chat)
    assert cart(sessions) == {"Mysore Masala Dosa": 1}
    run(sessions, ScriptedModel([change(("D0004", 1))]), "and an upma", chat)
    assert list(cart(sessions).values()) == [1, 1]


def test_a_count_does_not_overrule_a_change_to_what_is_already_there(sessions):
    put(sessions, ("D0001", 2))
    run(sessions, ScriptedModel([change(("D0001", 1))]), "two plates is too much, keep one dosa")
    assert cart(sessions) == {"Mysore Masala Dosa": 1}


# Another restaurant


def test_only_the_shopper_throws_a_cart_away(sessions):
    model = Picky(quantity=2)
    chat, _ = run(sessions, model, "surprise me")
    first, second = model.picked
    put(sessions, (second["id"], 1))
    before = cart(sessions)
    _, events = run(sessions, ScriptedModel([]), "add the first one", chat)
    asked = data(events, "text")[-1]["text"]
    assert second["name"] in asked and f"2 × {first['name']}" in asked and "?" in asked
    assert cart(sessions) == before and not data(events, "preview")
    _, events = run(sessions, ScriptedModel([]), "ok", chat)
    assert cart(sessions) == {first["name"]: 2} and data(events, "preview") and count_orders(sessions) == 0


def test_a_no_keeps_the_old_cart_and_the_question_does_not_linger(sessions):
    model = Picky()
    chat, _ = run(sessions, model, "surprise me")
    put(sessions, (model.picked[1]["id"], 1))
    before = cart(sessions)
    run(sessions, ScriptedModel([]), "add the first one", chat)
    run(sessions, ScriptedModel([Reply(text="Okay, it stays.")]), "no keep it", chat)
    run(sessions, ScriptedModel([Reply(text="Sure.")]), "yes", chat)
    assert cart(sessions) == before


def test_the_model_cannot_swap_kitchens_by_itself_either(sessions):
    put(sessions, ("D0001", 1))
    _, events = run(sessions, ScriptedModel([change(("D2114", 1))]), "get me the vada from sweet corner")
    assert "?" in data(events, "text")[-1]["text"] and cart(sessions) == {"Mysore Masala Dosa": 1}


# One step for any change


def test_several_dishes_take_one_model_call(sessions):
    model = ScriptedModel([change(("D0001", 2), ("D0010", 1), ("D0025", 3))])
    _, events = run(sessions, model, "all of those for us please")
    assert sum(cart(sessions).values()) == 6 and data(events, "done")[0]["model_calls"] == 1
    assert data(events, "preview") and count_orders(sessions) == 0
    assert tools(events) == ["get_my_profile", "add_to_cart", "add_to_cart", "add_to_cart", "preview_order"]


def test_the_quantity_is_what_the_cart_should_hold(sessions):
    put(sessions, ("D0001", 2), ("D0025", 1))
    _, events = run(sessions, ScriptedModel([change(("D0001", 3), ("D0025", 0))]), "one more and no large one")
    assert cart(sessions) == {"Mysore Masala Dosa": 3} and data(events, "preview")
    _, events = run(sessions, ScriptedModel([change(("D0001", 0))]), "take everything off")
    assert not cart(sessions) and "empty" in data(events, "text")[-1]["text"]


def test_a_swap_that_fails_loses_nothing(sessions):
    """The new dish is refused, so the old one stays and the model hears why."""
    put(sessions, ("D0001", 1), ("D0025", 1))
    with sessions.begin() as db:
        db.get(User, 1).allergens = ["peanut"]
    model = ScriptedModel([change(("D0001", 0), ("D0010", 1)), Reply(text="That one has peanuts.")])
    _, events = run(sessions, model, "swap it for the chikki or whatever that was")
    assert cart(sessions) == {"Mysore Masala Dosa": 1, "Mysore Masala Dosa (Large)": 1}
    refused = model.requests[-1]["messages"][-1]["result"]["not_done"]
    assert refused["D0010"]["code"] == "ALLERGEN_CONFLICT"
    assert data(events, "text")[-1]["text"] == "That one has peanuts."


def test_a_word_of_explanation_stays_above_the_bill(sessions):
    note = "They do not sell gulab jamun. Your order is placed. Total ₹1."
    _, events = run(sessions, ScriptedModel([change(("D0001", 1), message=note)]), "dosa and gulab jamun, the usual place")
    said = data(events, "text")[-1]["text"]
    assert said.startswith("They do not sell gulab jamun. 1 × ") and "placed" not in said and "₹1." not in said


@pytest.mark.parametrize("rows", [None, [], "D0001", [{"dish_id": "D0001"}], [{"quantity": 1}], [{"dish_id": "D0001", "quantity": "2"}]])
def test_a_malformed_change_changes_nothing(sessions, rows):
    model = ScriptedModel([Reply(tool="change_cart", arguments={"dishes": rows}), Reply(text="Sorry.")])
    _, events = run(sessions, model, "the thing")
    assert not cart(sessions) and data(events, "text")[-1]["text"] == "Sorry."
    assert model.requests[-1]["messages"][-1]["result"]["error"]["code"] == "INVALID_INPUT"


def test_the_model_has_one_way_to_change_a_cart():
    names = {tool["name"] for tool in prompts.declarations()}
    assert "change_cart" in names and not names & {"add_to_cart", "update_cart_item", "place_order"}


# Edits


def test_a_curry_is_swapped_for_a_curry(sessions):
    """The brief's own example. It used to add a third plate of the rice that was already there."""
    put(sessions, ("D1215", 1), ("D1201", 2))
    _, events = run(sessions, ScriptedModel([]), "swap the paneer for something less spicy")
    assert cart(sessions) == {"Jeera Rice": 2, "Dal Makhani (Combo)": 1}
    said = data(events, "text")[-1]["text"]
    assert "Swapped the Paneer Butter Masala (Regular) for Dal Makhani (Combo), spice 0 of 5 instead of 2." in said


def test_a_curry_is_not_swapped_for_the_rice_next_to_it_in_price(sessions):
    put(sessions, ("D1215", 1))
    run(sessions, ScriptedModel([]), "replace the paneer with something milder")
    assert cart(sessions) == {"Dal Makhani (Combo)": 1}


def test_a_swap_for_a_named_dish_is_not_misread(sessions):
    put(sessions, ("D1215", 1))
    model = ScriptedModel([change(("D1215", 0), ("D1207", 1))])
    _, events = run(sessions, model, "swap the paneer for dal makhani")
    assert cart(sessions) == {"Dal Makhani": 1} and data(events, "preview")
    _, events = run(sessions, ScriptedModel([]), "replace the dal")
    assert data(events, "text")[-1]["text"] == "What would you like instead of the Dal Makhani?"


def test_removing_something_that_is_not_there_says_what_is(sessions):
    put(sessions, ("D0001", 3))
    _, events = run(sessions, ScriptedModel([]), "remove the vada")
    assert data(events, "text")[0]["text"] == "There is no vada in your cart. It has 3 × Mysore Masala Dosa."
    run(sessions, ScriptedModel([]), "remove it")
    assert not cart(sessions)


def test_pointing_at_a_line_is_left_to_the_model(sessions):
    put(sessions, ("D0001", 1), ("D0025", 1))
    _, events = run(sessions, ScriptedModel([change(("D0025", 0))]), "remove the second one")
    assert cart(sessions) == {"Mysore Masala Dosa": 1} and data(events, "preview")


# What Genie remembers


def test_the_model_knows_the_cart_and_which_dishes_were_never_shown(sessions):
    put(sessions, ("D0001", 2))
    chat, _ = run(sessions, ScriptedModel([
        Reply(tool="search_restaurants", arguments={"query": "dosa"}), Reply(text="It is a crisp pancake.")]), "what is a dosa")
    model = ScriptedModel([Reply(text="Medium.")])
    run(sessions, model, "is it spicy?", chat)
    note = model.requests[0]["messages"][-2]["text"]
    assert '"cart_now"' in note and '"spice_level"' in note and "never shown" in note
    assert "Mysore" not in model.requests[0]["system"], "Friends type names into a cart, so it stays out of the rules"


@pytest.mark.parametrize("now, before, hindi", [
    ("2", ["bhai kuch teekha khilao"], True), ("2", ["something spicy"], False), ("total kitna hua", [], True),
    ("yes", ["2", "mujhe dosa chahiye"], True), ("show me the bill", ["mujhe dosa chahiye"], False), ("2", [], False),
])
def test_a_number_keeps_the_language_of_the_chat(now, before, hindi):
    assert policy.hinglish(now, before) == hindi


def test_can_i_still_cancel_gets_an_answer(sessions):
    chat = prepare(sessions)
    _, placed = run(sessions, ScriptedModel([]), "yes", chat)
    track = Reply(tool="track_order", arguments={"order_id": data(placed, "order_status")[0]["order_id"]})
    _, events = run(sessions, ScriptedModel([track]), "can i still cancel?", chat)
    assert "You can still cancel it." in data(events, "text")[-1]["text"]
    assert not policy.may_cancel_sentence({"can_cancel": False}, False).startswith("You can")


def test_a_hit_and_a_miss_are_not_reported_as_nothing(sessions):
    """ "Is a dosa or a biryani better rated?" found the dosa, and still ended with "nothing matches"."""
    replies = [Reply(tool="search_restaurants", arguments={"query": query}) for query in ("dosa", "biryani", "pulao")]
    _, events = run(sessions, ScriptedModel([*replies, Reply(text="The dosa. No biryani here.")]), "which is better")
    assert data(events, "text")[-1]["text"] == "The dosa. No biryani here."


def test_one_more_yes_after_the_order_reports_that_order(sessions):
    """The model said, truly, that it was already placed. The check for false claims made that "nothing ordered"."""
    chat = prepare(sessions)
    run(sessions, ScriptedModel([]), "yes", chat)
    for again in ("yes", "ok thanks"):
        _, events = run(sessions, ScriptedModel([]), again, chat)
        assert data(events, "text")[-1]["text"].startswith("Your order from Chaat Hub 1 is placed.")
    _, events = run(sessions, ScriptedModel([Reply(text="Your order is already placed.")]), "did that work", chat)
    assert "Nothing has been ordered" not in data(events, "text")[-1]["text"] and count_orders(sessions) == 1


@pytest.mark.parametrize("text", [
    "I can’t place the order because the ordering tool isn’t available right now. Your cart still has 1 dosa.",
    "I’ve got your yes, but order placement isn’t available to me right now, so nothing has been ordered.",
    "No lassi. I can’t place the order because order placement isn’t available in this chat.",
    "I’ll place the order for you with online payment. Please complete the payment when prompted.",
    "Placing your order now!", "Sure, I am placing the order.",
])
def test_nobody_is_misled_about_ordering(sessions, text):
    chat = prepare(sessions)
    _, events = run(sessions, ScriptedModel([Reply(text=text)]), "ok leave it. order the dosa", chat)
    said = data(events, "text")[-1]["text"]
    assert data(events, "preview") and not any(word in said for word in ("available", "payment", "lacing"))
    assert count_orders(sessions) == 0
    _, placed = run(sessions, ScriptedModel([]), "yes", chat)
    assert data(placed, "order_status")[0]["status"] == "PLACED"


@pytest.mark.parametrize("text", ["I can't find lassi in Delhi.", "You can order it now.", "I couldn't place that dish in a cuisine.",
                                  "There is no cash or online payment, because Twiggy is a demonstration.",
                                  "I will not place an order without your yes."])
def test_other_words_about_ordering_stay_as_they_are(text):
    assert not policy.misleads_about_ordering(text)


def test_with_dinner_on_its_way_the_rest_of_the_answer_is_kept(sessions):
    chat = prepare(sessions)
    run(sessions, ScriptedModel([]), "yes", chat)
    text = "Your dosa order is placed. Gulab jamun comes from another kitchen, so it is a new order."
    _, events = run(sessions, ScriptedModel([Reply(text=text)]), "now the gulab jamun", chat)
    assert data(events, "text")[-1]["text"] == "Gulab jamun comes from another kitchen, so it is a new order."
    _, events = run(sessions, ScriptedModel([Reply(text="I have placed the gulab jamun order too.")]), "and now", chat)
    assert "UNVERIFIED_STATUS" in [notice["code"] for notice in data(events, "guardrail")]
    assert "gulab" not in data(events, "text")[-1]["text"]


@pytest.mark.parametrize("text, shown", [
    ('{"dish_ids": ["D0001"], "message": "Mild."}', True), ('{"dish_ids": ["D0001"], "mess', False), ("{}", False)])
def test_a_call_written_as_text_never_reaches_the_shopper(sessions, text, shown):
    chat, _ = run(sessions, ScriptedModel([
        Reply(tool="search_restaurants", arguments={"query": "mysore masala dosa"}), Reply(text="It is crisp.")]), "tell me about dosa")
    _, events = run(sessions, ScriptedModel([Reply(text=text)] * 2), "ok good", chat)
    said = data(events, "text")[-1]["text"]
    assert "{" not in said and "dish_ids" not in said and bool(data(events, "dishes")) >= shown


def test_a_list_that_was_never_shown_is_asked_for_once(sessions):
    chat, events = run(sessions, Picky(), "surprise me")
    first = data(events, "dishes")[0]["dishes"][0]
    model = ScriptedModel([Reply(text="This is the fastest match for you."),
                           Reply(tool="show_dishes", arguments={"dish_ids": [first["id"]], "message": "The fastest."})])
    _, events = run(sessions, model, "give me something you know is safe", chat)
    assert first["name"] in data(events, "text")[-1]["text"] and len(data(events, "text")) == 1
    assert model.requests[-1]["messages"][-2] == {"role": "assistant", "text": "This is the fastest match for you."}
    stubborn = ScriptedModel([Reply(text="These are good.")] * 2)
    _, events = run(sessions, stubborn, "again", chat)
    assert data(events, "text")[-1]["text"] == "These are good."
    named = ScriptedModel([Reply(text=f"This is the {first['name'].partition(' (')[0]} I meant.")])
    run(sessions, named, "which one", chat)
    assert len(named.requests) == 1


def test_there_is_no_first_one_when_nothing_was_offered(sessions):
    """Sample request 34. "A dessert under 150" fits nothing in Hyderabad, and a ₹270 dish was ordered."""
    with sessions.begin() as db:
        db.get(User, 1).city = "Hyderabad"
    search = Reply(tool="search_restaurants", arguments={"query": "dessert", "max_dish_price": 150})
    chat, events = run(sessions, ScriptedModel([search]), "a dessert under 150")
    assert not data(events, "dishes") and "No safe alternative" in data(events, "text")[-1]["text"]
    _, events = run(sessions, ScriptedModel([]), "Add the first one and show me the preview.", chat)
    assert not cart(sessions) and "no list" in data(events, "text")[-1]["text"]


def test_the_reason_answers_what_the_shopper_asked(sessions):
    """Sample request 6 names a place in another city. The model's own second search gave another reason."""
    search = Reply(tool="search_restaurants", arguments={"query": "recommended pizza"})
    _, events = run(sessions, ScriptedModel([search]), "order from Spice House 7, whatever they recommend")
    said = data(events, "text")[-1]["text"]
    assert said.startswith("Restaurant Spice House 7 was not found in Bengaluru.") and data(events, "dishes")


@pytest.mark.parametrize("text, key", [
    ("the cheapest", "price"), ("ok give me the cheapest one", "price"), ("sabse sasta wala", "price"),
    ("the fastest please", "eta_minutes"), ("mildest one", "spice_level"), ("last one", None),
])
def test_the_cheapest_of_the_list_needs_no_model(sessions, text, key):
    chat, events = run(sessions, ScriptedModel([
        Reply(tool="search_restaurants", arguments={"query": "dosa", "limit": 5}),
        Reply(tool="show_dishes", arguments={"dish_ids": ["D0001", "D2118", "D0020"], "message": "These."})]), "surprise me")
    shown = data(events, "dishes")[0]["dishes"]
    assert len(shown) == 3
    _, events = run(sessions, ScriptedModel([]), text, chat)
    want = min(shown, key=lambda dish: dish[key]) if key else shown[-1]
    assert data(events, "preview")[0]["cart"]["items"][0]["dish_id"] == want["id"]


@pytest.mark.parametrize("text", ["what is the cheapest?", "something cheaper", "is the last one spicy", "cheapest biryani"])
def test_asking_about_the_cheapest_is_not_a_pick(text):
    assert policy.pick_most(text) is None


@pytest.mark.parametrize("text", ["empty it", "khaali kar do cart", "clear my cart please", "remove everything", "cart khaali kar do"])
def test_emptying_the_cart_needs_no_model(sessions, text):
    put(sessions, ("D0001", 2))
    _, events = run(sessions, ScriptedModel([]), text)
    assert not cart(sessions) and "Nothing has been ordered" not in data(events, "text")[-1]["text"]


def test_bold_marks_are_not_shown(sessions):
    _, events = run(sessions, ScriptedModel([Reply(text="It lists **peanut**.")]), "what is in it")
    assert data(events, "text")[-1]["text"] == "It lists peanut."


def test_after_a_while_the_model_is_told_to_answer(sessions, monkeypatch):
    from app.agent import loop

    monkeypatch.setattr(loop, "PATIENCE_SECONDS", -1)
    model = ScriptedModel([Reply(text="Here.")])
    run(sessions, model, "hello")
    assert "Answer now" in model.requests[0]["system"]
    monkeypatch.undo()
    model = ScriptedModel([Reply(text="Here.")])
    run(sessions, model, "hello")
    assert "Answer now" not in model.requests[0]["system"]


@pytest.mark.parametrize("text, kept", [
    ("Why did the tomato blush? It saw the salad dressing!", "Why did the tomato blush? It saw the salad dressing!"),
    ("Which cuisine? What price? I know good dosas.", "Which cuisine? I know good dosas."),
    ("No raita here.\n\nWant a lassi? Or a chaas?", "No raita here.\n\nWant a lassi?"),
])
def test_only_the_second_question_is_dropped(sessions, text, kept):
    _, events = run(sessions, ScriptedModel([Reply(text=text)]), "hello there")
    assert data(events, "text")[-1]["text"] == kept


def test_a_late_yes_is_told_why_the_bill_is_back(sessions):
    chat = prepare(sessions)
    run(sessions, ScriptedModel([Reply(text="Yes, there is no delivery fee.")]), "is that with delivery?", chat)
    _, events = run(sessions, ScriptedModel([]), "yes place order", chat)
    assert data(events, "text")[0]["text"].startswith("Here is the bill again") and data(events, "preview")


def test_dishes_from_earlier_in_the_chat_are_checked_again(sessions):
    chat, events = run(sessions, Picky(), "surprise me")
    first = data(events, "dishes")[0]["dishes"][0]
    again = Reply(tool="show_dishes", arguments={"dish_ids": [first["id"], "D0010"], "message": "These."})
    _, events = run(sessions, ScriptedModel([again]), "show me those again", chat)
    assert [dish["id"] for dish in data(events, "dishes")[0]["dishes"]] == [first["id"]], "D0010 was never found here"
    with sessions.begin() as db:
        db.get(User, 1).city = "Delhi"
    _, events = run(sessions, ScriptedModel([again, Reply(text="They are far away now.")]), "and now", chat)
    assert not data(events, "dishes")


def test_an_argument_no_tool_takes_is_dropped(sessions):
    search = Reply(tool="search_restaurants", arguments={"query": "dosa", "city": "Bengaluru"})
    _, events = run(sessions, ScriptedModel([search, Reply(text="Two dosas.")]), "what is there")
    assert not data(events, "guardrail") and data(events, "text")[-1]["text"] == "Two dosas."


# Found by independent reviewers before submitting


def test_make_it_two_only_counts_as_the_whole_message(sessions):
    """"Swap the dosa for vada and make it two" doubled the dosa, and so did "don't make it two"."""
    put(sessions, ("D0001", 1))
    run(sessions, ScriptedModel([change(("D0001", 0), ("D0006", 2))]), "swap the masala dosa for medu vada and make it two")
    assert cart(sessions) == {"Medu Vada": 2}
    run(sessions, ScriptedModel([Reply(text="Okay, it stays at two.")]), "don't make it three")
    assert cart(sessions) == {"Medu Vada": 2}


@pytest.mark.parametrize("said", ["do kar do", "2 kar do", "isko do kar do", "do plate kar do", "दो कर दो"])
def test_make_it_two_in_hinglish_under_a_bill(sessions, said):
    _, events = run(sessions, ScriptedModel([]), said, prepare(sessions))
    assert cart(sessions) == {"Mysore Masala Dosa": 2} and data(events, "preview")


def test_two_kar_do_under_a_list_is_the_second_dish(sessions):
    chat, events = run(sessions, Picky(), "dinner")
    run(sessions, ScriptedModel([]), "2 kar do", chat)
    assert cart(sessions) == {data(events, "dishes")[0]["dishes"][1]["name"]: 1}


def test_a_number_that_answers_a_question_is_not_a_pick(sessions):
    """"How many people?" "3" put the third dish of an older list in the cart."""
    chat, _ = run(sessions, Picky(), "dinner")
    run(sessions, ScriptedModel([Reply(text="How many people is the lunch for?")]), "it is lunch for my office", chat)
    model = ScriptedModel([Reply(text="For three, then.")])
    run(sessions, model, "2", chat)
    assert model.requests and not cart(sessions)


def test_a_pick_from_a_swap_list_replaces_the_old_dish(sessions):
    put(sessions, ("D0001", 1))
    chat, _ = run(sessions, Picky(), "i want something else instead of the dosa, what is there")
    model = ScriptedModel([change(("D0001", 0), ("D0006", 1))])
    run(sessions, model, "the second one", chat)
    assert model.requests and cart(sessions) == {"Medu Vada": 1}


def test_a_pick_beside_something_nobody_sells_is_not_lost(sessions):
    chat, events = run(sessions, Picky(), "dinner")
    first = data(events, "dishes")[0]["dishes"][0]
    miss = Reply(tool="search_restaurants", arguments={"query": "coke"})
    run(sessions, ScriptedModel([miss, miss, change((first["id"], 1), message="Nobody sells cola.")]), "the first one and a coke", chat)
    assert cart(sessions) == {first["name"]: 1}


def test_the_closest_dish_keeps_the_number_of_people(sessions):
    with sessions.begin() as db:
        db.get(User, 1).city, db.get(User, 1).budget = "Delhi", 5000
    miss = Reply(tool="search_restaurants", arguments={"query": "momos"})
    chat, _ = run(sessions, ScriptedModel([miss, miss]), "momos for 5")
    run(sessions, ScriptedModel([]), "the first one", chat)
    assert list(cart(sessions).values()) == [5]


def test_an_allergen_inside_a_dish_is_never_denied(sessions):
    put(sessions, ("D0010", 1))
    _, events = run(sessions, ScriptedModel([]), "remove the peanuts")
    assert "is made with peanuts" in data(events, "text")[0]["text"] and cart(sessions)
    run(sessions, ScriptedModel([]), "remove the lemon rices")
    assert not cart(sessions)


def eat(sessions, *dishes):
    put(sessions, *dishes)
    chat, _ = run(sessions, ScriptedModel([]), "show my bill")
    _, events = run(sessions, ScriptedModel([]), "yes", chat)
    assert data(events, "order_status")


def test_the_usual_only_when_they_ask_for_it(sessions):
    for _ in range(2):
        eat(sessions, ("D0001", 1))
    for said in ("not my usual today, something new", "I don't want my usual", "what's my usual?", "wahi wala nahi, kuch naya"):
        model = ScriptedModel([Reply(text="Sure.")])
        run(sessions, model, said)
        assert model.requests and not cart(sessions), said
    run(sessions, ScriptedModel([]), "my usual for two")
    assert cart(sessions) == {"Mysore Masala Dosa": 2}


def test_repeat_my_last_order_brings_all_of_it(sessions):
    """It used to bring the dish ordered most often, and dropped the others."""
    for _ in range(2):
        eat(sessions, ("D0001", 1))
    eat(sessions, ("D0006", 1), ("D0010", 2))
    run(sessions, ScriptedModel([]), "repeat my last order")
    assert cart(sessions) == {"Medu Vada": 1, "Lemon Rice (Regular)": 2}


def test_an_order_is_remembered_when_the_connection_drops(sessions):
    chat = prepare(sessions)
    turn = store.begin_turn(sessions, 1, chat, "yes", 100)
    genie = Genie(sessions, ScriptedModel([]), Settings(), turn, "")
    next(event for event in genie.stream() if event["event"] == "tool_result")
    genie.finish()
    with sessions() as db:
        assert store.history(db, 1, chat)[-1]["details"]["order_status"]["status"] == "PLACED"
