"""Sentences that independent reviewers and other assistants tried, and that were read wrongly before."""

import subprocess
import sys
from pathlib import Path

import pytest

from app.agent import policy
from app.agent.llm import ScriptedModel
from app.agent.preferences import exclusions, mentions_allergies
from app.guardrails import normalize_allergens, unknown_allergens
from app.hindi import to_latin
from app.services.cart import add_to_cart
from app.services.phrases import parse
from app.services.search import search_restaurants
from tests.test_genie import data, run
from tests.test_transactions import sessions as sessions


def shown(db, user, query, **filters):
    found = search_restaurants(db, user.id, query=query, **filters)
    return found, [dish for venue in found["restaurants"] for dish in venue["matching_dishes"]]


# Everyday words are not dishes


@pytest.mark.parametrize("query", [
    "I'm in Mumbai, order something spicy under 300", "spicy vegetarian food in Mumbai", "dinner in Mumbai", "veg biryani in Bombay",
    "open restaurants", "available restaurants near me", "affordable biryani", "best biryani near me open now",
    "something spicy after the movie, I have not eaten", "spicy dinner delivered to my address", "a main course for tonight",
    "kid friendly mild dinner", "budget-friendly healthy lunch", "highly recommended authentic biryani", "freshly cooked thali arriving soon",
    "something crispy and tasty", "top rated popular dosa please", "a filling meal before my flight", "my doctor said to eat healthy",
])
def test_a_word_that_names_no_food_does_not_empty_the_search(db, make_user, query):
    """One word like "delivered", or the shopper's own city, used to answer "No place in Mumbai sells that"."""
    result, dishes = shown(db, make_user("Mumbai"), query)
    assert dishes and result["note"] is None, result["note"]


@pytest.mark.parametrize("query", ["pizza in Mumbai", "quesadilla", "chocolate pudding pie", "steamed dumplings"])
def test_a_dish_nobody_sells_is_still_said(db, make_user, query):
    assert shown(db, make_user("Mumbai"), query)[0]["note"]


def test_another_city_is_not_ignored(db, make_user):
    assert "delhi" in shown(db, make_user("Mumbai"), "biryani in Delhi")[0]["note"]


# What somebody can't or won't eat


@pytest.mark.parametrize("query, city, gone", [
    ("a dessert but not peanut", "Bengaluru", "peanut"), ("fried rice, not egg", "Bengaluru", "egg"),
    ("fried rice, I have an egg allergy", "Bengaluru", "egg"), ("I have a peanut allergy, show me snacks", "Bengaluru", "peanut"),
    ("I'm lactose intolerant, something sweet", "Bengaluru", "dairy"), ("my son has a nut allergy, dessert", "Pune", "tree_nut"),
    ("mujhe allergy hai mungfali se, kuch meetha chahiye", "Bengaluru", "peanut"), ("allergies: peanuts, dessert please", "Delhi", "peanut"),
    ("I am alergic to peanuts, something sweet", "Bengaluru", "peanut"),
])
def test_a_food_ruled_out_in_the_sentence_is_left_out(db, make_user, query, city, gone):
    """"A dessert but not peanut" used to bring nothing but peanut chikki."""
    _, dishes = shown(db, make_user(city), query, limit=20)
    assert dishes and all(gone not in dish["allergens"] for dish in dishes)


@pytest.mark.parametrize("query, gone", [("street food not chicken", "chicken"), ("mujhe paneer pasand nahi hai, kuch spicy", "paneer"),
                                         ("not a dosa, something else", "dosa")])
def test_a_dish_ruled_out_in_the_sentence_is_left_out(db, make_user, query, gone):
    _, dishes = shown(db, make_user(), query, limit=20)
    assert dishes and all(gone not in dish["name"].casefold() for dish in dishes)


@pytest.mark.parametrize("text", ["not sure, maybe a dosa", "why not biryani", "not that one, the dosa", "not hungry enough for a thali",
                                  "no allergies, a dosa", "I don't have any allergies, a dosa", "koi allergy nahi hai, dosa"])
def test_not_everything_after_a_no_is_a_food(text):
    said = parse(text)
    assert not said.left_out & {"dosa", "biryani", "thali"}
    assert {"dosa", "biryani", "thali"} & set(said.rest.split())


@pytest.mark.parametrize("text, saved", [
    ("I'm allergic to peanuts, paneer butter masala please", ["peanut"]), ("I'm allergic to peanuts, masala dosa please", ["peanut"]),
    ("I'm allergic to peanuts paneer butter masala please", ["peanut"]), ("I'm allergic to soy, chinese food", ["soy"]),
    ("I'm allergic to peanuts, vegetarian, under 300", ["peanut"]), ("I'm allergic to shellfish, fish fry please", ["shellfish"]),
    ("I'm allergic to peanuts, craving prawn curry", ["peanut"]), ("I can't eat nuts, butter chicken for two", ["peanut", "tree_nut"]),
    ("I'm allergic to peanuts, soy, sesame and mustard", ["mustard", "peanut", "sesame", "soy"]),
    ("I'm allergic to peanuts, milk and eggs", ["dairy", "egg", "peanut"]), ("allergic to peanuts and chicken", ["chicken", "peanut"]),
    ("I'm alergic to peanuts, something sweet", ["peanut"]), ("I'm allergic to peanut chikki", ["peanut"]),
    ("mujhe allergy hai mungfali se, kuch meetha chahiye", ["peanut"]), ("I have an allergy, peanuts", ["peanut"]),
    ("I have a peanut allergy, something spicy", ["peanut"]), ("mujhe allergy nahi hai mungfali se", []),
    ("I have a nut allergy, paneer tikka please", ["peanut", "tree_nut"]), ("my allergies are gone", []),
    ("I used to be allergic to eggs, not any more", []),
])
def test_the_dish_they_want_is_not_saved_as_an_allergy(text, saved):
    """The first one saved dairy on the profile, and then refused the paneer they had asked for."""
    assert mentions_allergies(text) == saved


@pytest.mark.parametrize("said, kept", [
    (["peanuts and fish"], ["fish", "peanut"]), (["peanuts, sesame"], ["peanut", "sesame"]), (["milk and eggs"], ["dairy", "egg"]),
    (["severe peanut allergy"], ["peanut"]), (["treenuts"], ["tree_nut"]), (["TreeNut"], ["tree_nut"]), (["cashewnuts"], ["tree_nut"]),
    (["buttermilk"], ["dairy"]), (["peanut butter"], ["peanut"]), (["none"], []), (["N/A", ""], []), (["no allergies"], []),
    (["mungfalli"], ["peanut"]), (["coconut"], ["coconut"]),
])
def test_an_allergy_on_the_profile_loses_nothing(said, kept):
    """"Peanuts and fish" in one entry used to protect from peanuts only, and the bill said "passed"."""
    assert normalize_allergens(said) == kept
    assert unknown_allergens(said) == [name for name in kept if name in ("fish", "sesame", "coconut")]


@pytest.mark.parametrize("text, left_out", [
    ("I'm vegetarian", {"meat", "egg"}), ("main shakahari hun", {"meat", "egg"}), ("I don't eat meat", {"meat"}), ("we are pure veg", {"meat", "egg"}),
    ("I am vegan", {"meat", "egg", "dairy"}), ("I'm Jain", {"meat", "egg", "non-Jain food"}), ("no non-veg please", {"meat"}),
    ("remove my peanut allergy", set()), ("I'm vegetarian but my friend wants chicken biryani", set()),
    ("I'm not vegetarian", set()), ("something veg", set()), ("is it vegetarian?", set()), ("my friend is vegetarian", set()),
])
def test_a_diet_said_in_the_chat_holds_for_the_chat(text, left_out):
    assert exclusions(text) == left_out


# Limits


@pytest.mark.parametrize("text, price", [
    ("a dosa cheaper than 280", 280), ("biryani should not cost more than 250", 250), ("biryani between 100 and 250", 250),
    ("biryani for 250 rupees", 250), ("dinner for ₹400", 400), ("not above 200", 200), ("don't go over 300", 300), ("not exceeding 300", 300),
    ("200 or under", 200), ("budget: 300", 300), ("200 rupee budget", 200), ("dinner <= 300", 300), ("dinner under Rs. 300", 300),
    ("lower than 150", 150), ("biryani for two", None), ("Masala Point 100", None), ("chicken 65", None), ("no onion biryani over 300", None),
    ("rated above 4", None), ("in 30 minutes", None),
])
def test_ways_to_say_a_price_limit(text, price):
    assert parse(text).max_price == price


@pytest.mark.parametrize("text, minutes", [
    ("biryani 30 min delivery", 30), ("delivered by 30 minutes", 30), ("30-minute delivery", 30), ("in the next 45 minutes", 45),
    ("within about 40 mins", 40), ("40 minutes or faster", 40), ("I waited 30 minutes", None),
])
def test_ways_to_say_a_time_limit(text, minutes):
    assert parse(text).max_eta == minutes


@pytest.mark.parametrize("text, rating", [
    ("restaurants rated above 4.5", 4.5), ("biryani with rating above 4.5", 4.5), ("4 star biryani", 4), ("at least 4.2 stars", 4.2),
    ("4+ rating", 4), ("rated 4 or more", 4), ("top rated dosa", None), ("rated 2 dosas", None), ("4 dosas", None),
])
def test_ways_to_say_a_rating(text, rating):
    assert parse(text).min_rating == rating


def test_a_rating_in_the_sentence_is_obeyed(db, make_user):
    result, dishes = shown(db, make_user("Mumbai"), "biryani rated above 4.5", limit=20)
    assert dishes and all(venue["rating"] >= 4.5 for venue in result["restaurants"])


@pytest.mark.parametrize("cuisine", ["South Indian, Chinese", "North Indian/South Indian", "Chinese or Desserts", "chinese and south indian food"])
def test_two_cuisines_bring_both(db, make_user, cuisine):
    found = {venue["cuisine"] for venue in shown(db, make_user(), None, cuisine=cuisine, limit=20)[0]["restaurants"]}
    assert len(found) == 2


# What a yes is


@pytest.mark.parametrize("text", ["confirm na karo", "order confirm na karo", "place order na karo", "na order karo", "abhi order na karna"])
def test_dont_in_hinglish_is_not_a_yes(text):
    """"Confirm na karo" means don't. It placed the order."""
    assert not policy.is_yes(text)


@pytest.mark.parametrize("text", ["kar do na", "confirm karo na", "haan na", "confirm kar do na", "order kar do na please"])
def test_a_friendly_na_is_still_a_yes(text):
    assert policy.is_yes(text) and not policy.is_no(text)


@pytest.mark.parametrize("text", ["cancel kar do", "cancel kar dijiye", "order cancel kar do", "confirm na karo", "cancel karo"])
def test_a_no_to_the_bill_in_hinglish(text):
    assert policy.is_no(text)


# The second review, 26 December in the evening


@pytest.mark.parametrize("said", [
    "order na confirm karo", "na confirm karo", "please na confirm karo", "haan na confirm karo", "order na place karo", "na bhej do",
    "na, do it", "ना कन्फर्म करो", "ऑर्डर ना प्लेस करो", "na go ahead", "na proceed", "ha ha", "ha ha ok", "ha ha thanks", "हा हा हा",
    "haan ya na", "हाँ या ना", "confirm karo ya na", "order karo ya na", "y now",
])
def test_yes_words_that_are_not_a_yes(said):
    assert not policy.is_yes(to_latin(said))


@pytest.mark.parametrize("said", [
    "kar do na", "haan na", "order kar do na please", "haan haan kar do", "ha bhai", "ya", "ya sure", "haan ji haan", "yes sir", "oh yes",
    "confirm my order", "confirm this order", "please order", "haan kar de", "kr do", "yes ❤️",
])
def test_everyday_ways_to_say_yes(said):
    assert policy.is_yes(to_latin(said))


@pytest.mark.parametrize("said", [
    "don't", "please don't", "nahi chahiye", "abhi nahi", "abhi mat karo", "abhi mat bhejo", "mat mangao", "i changed my mind",
    "i don't want it", "not right now", "maybe later", "baad mein", "नहीं चाहिए", "na confirm karo", "order na confirm karo",
])
def test_everyday_ways_to_say_no(said):
    assert policy.is_no(to_latin(said)) and not policy.is_yes(to_latin(said))


@pytest.mark.parametrize("said, saved", [
    ("no thanks i'm allergic to egg", ["egg"]), ("no i have an egg allergy", ["egg"]), ("not that one i'm allergic to egg", ["egg"]),
    ("please don't forget i'm allergic to egg", ["egg"]), ("don't forget my peanut allergy", ["peanut"]),
    ("remove the chikki i'm allergic to peanuts", ["peanut"]), ("please remove the paneer because i'm allergic to dairy", ["dairy"]),
    ("can you remove the chikki i am allergic to peanuts", ["peanut"]), ("i'm allergic to peanuts, remove the chikki", ["peanut"]),
    ("does it have peanuts? i'm allergic to them", ["peanut"]), ("i love eggs but i'm allergic to them", ["egg"]),
    ("is there egg in it? i'm allergic to it", ["egg"]), ("i am allergic to fish prawns and eggs", ["egg", "fish", "shellfish"]),
    ("i have egg, milk and nut allergies", ["dairy", "egg", "peanut", "tree_nut"]), ("mujhe egg se allergy hai", ["egg"]),
    ("i'm not allergic to egg", []), ("i don't think i'm allergic to egg", []), ("remove my peanut allergy", []),
    ("please delete the peanut allergy from my profile", []), ("i'm allergic to them", []), ("is it spicy? i'm allergic to it", []),
])
def test_an_allergy_is_heard_wherever_it_stands(said, saved):
    assert mentions_allergies(said) == saved


def test_there_is_one_question_under_a_bill():
    assert policy.beside_the_bill("There is no raita here. Would you like a Medu Vada instead?") == "There is no raita here."
    assert policy.beside_the_bill("No raita here, would you like a vada instead?") == "No raita here."
    assert policy.beside_the_bill("I left out the raita.") == "I left out the raita."


@pytest.mark.parametrize("said", ["ha ha", "haan ya na", "confirm karo ya na", "na, do it"])
def test_an_unclear_yes_gets_the_bill_again(sessions, said):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    cid, _ = run(sessions, ScriptedModel([]), "show my bill")
    _, events = run(sessions, ScriptedModel([]), said, cid)
    assert data(events, "preview") and not data(events, "order_status")


def test_a_long_message_is_read_at_once():
    """One message of repeated yes words once stopped the whole server. In a process of its own, so that it can be stopped."""
    code = """
from app.agent import policy, preferences
from app.hindi import to_latin
from app.services import phrases
for unit in ("ok", "na", "ha", "please", "haan ji", "order it", "please order", "yes please order", "cancel it", "ok na", "no egg", "egg, ",
             "i'm allergic to ", "because ", "and ", "2 ", "a", "-", ",", " ", "ना ", "हाँ जी "):
    said = (f"{unit} " * 1000)[:994] + " hello"
    for rule in (policy.is_yes, policy.is_no, policy.is_weak_yes, policy.is_unsure, policy.wants_cancel, policy.asks_for_yes, to_latin,
                 preferences.mentions_allergies, preferences.exclusions, preferences.fine_again, phrases.parse):
        rule(said)
"""
    subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1], timeout=30, check=True)
