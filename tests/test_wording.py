"""How people really write: allergies, dislikes, limits, yes, cancel and order claims."""

import pytest

from app.agent import policy
from app.agent.preferences import exclusions, fine_again, mentions_allergies
from app.services.phrases import parse


@pytest.mark.parametrize("text,saved", [
    ("I'm allergic to peanuts, what can I eat?", ["peanut"]),
    ("Can you order a biryani? I am allergic to dairy.", ["dairy"]),
    ("can I eat a dosa if I'm allergic to gluten?", ["gluten"]),
    ("I'm not allergic to dairy but I am allergic to peanuts", ["peanut"]),
    ("I have no allergies except peanuts", ["peanut"]),
    ("I'm not allergic to anything but peanuts", ["peanut"]),
    ("peanut allergy, no other allergies", ["peanut"]),
    ("I don't eat meat and have a peanut allergy", ["peanut"]),
    ("allergies: peanuts, soy", ["peanut", "soy"]),
    ("I have celiac disease", ["gluten"]),
    ("paneer se allergy hai", ["dairy"]),
    ("meri beti ko moongphali se allergy hai", ["peanut"]),
    ("wheat gives me hives", ["gluten"]),
    ("allergic to sesame", ["sesame"]),
])
def test_stated_allergies_are_saved(text, saved):
    assert mentions_allergies(text) == saved


@pytest.mark.parametrize("text", [
    "is the dosa gluten free?", "no allergies", "allergies: none", "koi allergy nahi hai",
    "peanut se allergy nahi hai", "I don't have a peanut allergy", "I'm no longer allergic to peanuts",
    "am I allergic to anything?", "are peanuts in this?", "I can't eat spicy food",
    "I can't have more than 300 rupees", "I can't eat eggs today", "remove my peanut allergy",
    "no egg for this one", "nut free please", "there is no paneer in my cart",
])
def test_everything_else_saves_nothing(text):
    assert mentions_allergies(text) == []


@pytest.mark.parametrize("text,left_out", [
    ("can you find me a dosa without nuts?", {"peanut", "tree_nut"}), ("no cheese today", {"dairy"}),
    ("mujhe paneer nahi chahiye", {"paneer"}), ("is it ok for a peanut allergy?", {"peanut"}),
    ("yes but no onions", {"onion"}), ("is the dosa gluten free?", set()),
    ("why is there no egg curry?", set()), ("there is no paneer in my cart", set()),
])
def test_dislikes_stay_in_the_chat(text, left_out):
    assert exclusions(text) == left_out


def test_only_a_plain_statement_lifts_a_dislike():
    assert fine_again("actually peanuts are ok") == {"peanut"}
    assert fine_again("paneer chalega") == {"paneer"}
    for text in ("is paneer fine?", "paneer nahi chalega", "dairy is not fine"):
        assert not fine_again(text)


@pytest.mark.parametrize("text,left_out,price,minutes", [
    ("something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
     {"peanut"}, 300, 30),
    ("no peanuts, soy or milk", {"peanut", "soy", "dairy"}, None, None),
    ("no peanuts, masala dosa", {"peanut"}, None, None),
    ("nut and gluten free dessert", {"peanut", "tree_nut", "gluten"}, None, None),
    ("dosa for two under ₹1,500", set(), 1500, None),
    ("300 se kam mein biryani", set(), 300, None),
    ("something under 30 minutes", set(), None, 30),
    ("no more than 300 rupees", set(), 300, None),
    ("no, show me dosas", set(), None, None),
])
def test_limits_and_unwanted_foods(text, left_out, price, minutes):
    read = parse(text)
    assert (read.left_out, read.max_price, read.max_eta) == (left_out, price, minutes)


def test_vegetarian_after_no_peanuts_is_still_a_wish():
    assert "vegetarian" in parse("no peanuts, I am vegetarian").rest


@pytest.mark.parametrize("text", [
    "yes, please", "Yes, place the order", "yes confirm", "yes, go ahead", "haan, kar do", "ji haan",
    "order kar do", "yes 👍", "haan bhai kar do",
])
def test_natural_yes(text):
    assert policy.is_yes(text)


@pytest.mark.parametrize("text", [
    "ok", "sure", "👍", "yes 👎", "yes if it is spicy", "haan nahi", "the order", "yes, 2",
    "order biryani", "confirm the address first",
])
def test_not_a_yes(text):
    assert not policy.is_yes(text)


@pytest.mark.parametrize("text", [
    "I've ordered it, if you need anything tell me", "All done, your food is coming!",
    "Done! It will reach you in 30 minutes.", "I have placed your order, enjoy", "Order confirmed!",
])
def test_claims_without_an_order(text):
    assert policy.claims_placement(text)


@pytest.mark.parametrize("text", [
    "Nothing is ordered until your order is confirmed by you.", "Nothing has been ordered yet.",
    "I can place the order once you say yes.", "You ordered Masala Dosa last time. Want it again?",
    "Would you like it ordered now?", "Masala Dosa arrives in 35 minutes.",
])
def test_honest_sentences_pass(text):
    assert not policy.claims_placement(text)


@pytest.mark.parametrize("text,cancels", [
    ("cancel my biryani order", True), ("mera order cancel kar do", True),
    ("can you cancel my order?", True), ("what happens if I cancel?", False),
    ("cancel mat karo", False), ("how do I cancel", False),
])
def test_cancel_needs_an_instruction(text, cancels):
    assert policy.wants_cancel(text) == cancels
