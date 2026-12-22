"""Greetings and small talk around a request must not change what is found."""

import json
from pathlib import Path

import pytest

from app.guardrails import words
from app.services.phrases import parse
from app.services.search import FILLERS, search_restaurants, undecided

DATA = Path(__file__).parents[1] / "data"
TALK = [
    "hi, {}", "Oh, right. {} then", "ok so basically i want {}", "hey genie, {}", "no wait, {}", "no thanks, {}",
    "actually, {} instead", "how about {}", "what about {}", "i'm craving {}", "i am in the mood for {}",
    "sorry, i meant {}", "let's go with {}", "never mind, {}", "yes, {}", "{} for my kids", "{} this evening",
    "{} please, i'm starving", "do you have {}?", "give me {}", "{} asap", "mom wants {}", "bhai {}", "{} yaar",
    "chalo {}", "acha {} phir", "{} chalega", "i would really love {}", "we need {} right now",
]


@pytest.mark.parametrize("request_", ["something spicy under 300", "paneer under 300", "kuch meetha"])
def test_small_talk_changes_nothing(db, make_user, request_):
    uid = make_user(diet="veg", allergens=["peanut"]).id

    def found(query):
        results = search_restaurants(db, uid, query=query)["restaurants"]
        return [dish["id"] for place in results for dish in place["matching_dishes"]]

    plain = found(request_)
    assert plain
    assert not [talk for talk in TALK if found(talk.format(request_)) != plain]


def test_no_small_talk_is_on_the_menu():
    dishes, places = (json.loads((DATA / name).read_text()) for name in ("dishes.json", "restaurants.json"))
    menu = {word for dish in dishes for word in words(dish["name"])}
    menu |= {word for place in places for word in words(place["cuisine"])}
    assert FILLERS & menu == {"food"}  # As in "Street Food". "Food" alone names no dish.


@pytest.mark.parametrize("food", ["sushi", "pizza", "momos"])
def test_a_food_nobody_sells_is_still_missed(db, make_user, food):
    """The words that are left must keep meaning something, or every request would match everything."""
    result = search_restaurants(db, make_user().id, query=f"hi, i would love some {food} under 300 please")
    assert result["restaurants"] == [] and result["note"]


@pytest.mark.parametrize(("text", "left_out"), [
    ("no wait, paneer under 300", set()), ("no no, dosa", set()), ("no thanks, a dosa", set()),
    ("no, actually paneer", set()), ("no paneer", {"paneer"}), ("no peanuts, wait", {"peanut"}),
    ("no wait, no paneer", {"paneer"}),
])
def test_no_to_the_conversation_is_not_no_to_a_food(text, left_out):
    assert parse(text).left_out == left_out


@pytest.mark.parametrize("text", ["hi", "hello genie", "what can you do?", "i don't know what to eat", "no idea what to eat"])
def test_talk_without_a_wish_is_undecided(text):
    assert undecided(text)
