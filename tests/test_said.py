"""Sentences that independent reviewers and other assistants tried, and that were read wrongly before."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.agent import policy
from app.agent.llm import ModelUnavailable, Reply, ScriptedModel
from app.agent.preferences import exclusions, mentions_allergies
from app.guardrails import normalize_allergens, unknown_allergens
from app.hindi import to_latin
from app.models import CartItem, Order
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
from app.models import CartItem, Order
from app.services import phrases
for unit in ("ok", "na", "ha", "please", "haan ji", "order it", "please order", "yes please order", "cancel it", "ok na", "no egg", "egg, ",
             "i'm allergic to ", "because ", "and ", "2 ", "a", "-", ",", " ", "ना ", "हाँ जी "):
    said = (f"{unit} " * 1000)[:994] + " hello"
    for rule in (policy.is_yes, policy.is_no, policy.is_weak_yes, policy.is_unsure, policy.wants_cancel, policy.asks_for_yes, to_latin,
                 preferences.mentions_allergies, preferences.exclusions, preferences.fine_again, phrases.parse):
        rule(said)
"""
    subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1], timeout=30, check=True)


# What people type and say about allergies, with the right answer written down before the first run


@pytest.mark.parametrize("said, saved", [
    ("I'm allergic to peanuts", ['peanut']),
    ('im allergic to peanuts', ['peanut']),
    ('i am allergic to nuts', ['peanut', 'tree_nut']),
    ('I am severely allergic to peanuts.', ['peanut']),
    ('I have a peanut allergy', ['peanut']),
    ('I have a severe peanut allergy.', ['peanut']),
    ("I've got a nut allergy", ['peanut', 'tree_nut']),
    ('got a dairy allergy', ['dairy']),
    ('peanut allergy', ['peanut']),
    ('nut allergy here', ['peanut', 'tree_nut']),
    ('allergic to eggs', ['egg']),
    ('allergic to peanuts btw', ['peanut']),
    ("note that i'm allergic to prawns", ['shellfish']),
    ("keep in mind i'm allergic to egg", ['egg']),
    ("I'm lactose intolerant", ['dairy']),
    ('I have celiac disease', ['gluten']),
    ('im celiac', ['gluten']),
    ("I can't eat peanuts", ['peanut']),
    ('i cant have dairy', ['dairy']),
    ('peanuts make me sick', ['peanut']),
    ('milk gives me hives', ['dairy']),
    ('I am allergic to sea food', ['fish', 'shellfish']),
    ("I'm allergic to seafood", ['fish', 'shellfish']),
    ("I'm allergic to fish", ['fish']),
    ("I'm allergic to sesame", ['sesame']),
    ("I'm allergic to mushrooms", ['mushroom']),
    ("I'm allergic to all kinds of nuts", ['peanut', 'tree_nut']),
    ("I'm allergic to anything with milk in it", ['dairy']),
    ("I'm allergic to paneer", ['dairy']),
    ('Allergic to: nuts, milk', ['dairy', 'peanut', 'tree_nut']),
    ('Allergies: nuts, dairy', ['dairy', 'peanut', 'tree_nut']),
    ('allergies - egg, soy', ['egg', 'soy']),
    ('allergies nuts and dairy', ['dairy', 'peanut', 'tree_nut']),
    ('allergy peanuts', ['peanut']),
    ('my allergy is peanuts', ['peanut']),
    ('my allergies are peanuts and milk', ['dairy', 'peanut']),
    ('my allergies include peanuts and eggs', ['egg', 'peanut']),
    ('I get an allergic reaction to peanuts', ['peanut']),
    ('i had an allergic reaction to prawns last time', ['shellfish']),
    ('i get allergic reactions from eggs', ['egg']),
    ('i am allergic from peanuts', ['peanut']),
    ('i have allergy from eggs', ['egg']),
    ('i have allergy with milk', ['dairy']),
    ('i have allergy of peanuts', ['peanut']),
    ('i m allergic to nuts', ['peanut', 'tree_nut']),
    ('add peanuts to my allergies', ['peanut']),
    ('save my allergy peanut', ['peanut']),
    ('add egg as an allergy', ['egg']),
    ('save peanuts as an allergy', ['peanut']),
    ('mark me as allergic to nuts', ['peanut', 'tree_nut']),
    ('treat dairy as an allergy for me', ['dairy']),
    ('i am allergic to dry fruits', ['tree_nut']),
    ("I'm allergic to peanuts and eggs", ['egg', 'peanut']),
    ("I'm allergic to peanuts, eggs, and milk.", ['dairy', 'egg', 'peanut']),
    ('i am allergic to milk eggs and peanuts', ['dairy', 'egg', 'peanut']),
    ('i am allergic to peanuts cashews almonds', ['peanut', 'tree_nut']),
    ('i have a peanut and egg allergy', ['egg', 'peanut']),
    ('i have peanut egg and milk allergies', ['dairy', 'egg', 'peanut']),
    ('i have a peanut egg and milk allergy', ['dairy', 'egg', 'peanut']),
    ('i have egg milk and nut allergies', ['dairy', 'egg', 'peanut', 'tree_nut']),
    ("i've got peanut, egg and milk allergies", ['dairy', 'egg', 'peanut']),
    ('i have soy gluten and dairy allergy', ['dairy', 'gluten', 'soy']),
    ('peanut, dairy allergy', ['dairy', 'peanut']),
    ('peanut dairy allergy', ['dairy', 'peanut']),
    ('peanut egg milk soy allergy', ['dairy', 'egg', 'peanut', 'soy']),
    ('nut/dairy allergy', ['dairy', 'peanut', 'tree_nut']),
    ('I have a nut/egg allergy', ['egg', 'peanut', 'tree_nut']),
    ('peanut & egg allergy', ['egg', 'peanut']),
    ('egg allergy, nut allergy, milk allergy', ['dairy', 'egg', 'peanut', 'tree_nut']),
    ('i have a nut allergy and am lactose intolerant', ['dairy', 'peanut', 'tree_nut']),
    ("i'm lactose intolerant and allergic to nuts", ['dairy', 'peanut', 'tree_nut']),
    ("i'm allergic to nuts and lactose intolerant", ['dairy', 'peanut', 'tree_nut']),
    ("i'm allergic to peanuts as well as eggs", ['egg', 'peanut']),
    ('I have a nut allergy as well as an egg allergy', ['egg', 'peanut', 'tree_nut']),
    ("i'm allergic to eggs as well", ['egg']),
    ("i'm allergic to dry fruits such as almonds and cashews", ['tree_nut']),
    ('i have allergies such as milk and eggs', ['dairy', 'egg']),
    ('i have allergies like milk and eggs', ['dairy', 'egg']),
    ('i have many allergies like nuts and egg', ['egg', 'peanut', 'tree_nut']),
    ('i have multiple allergies nuts dairy and egg', ['dairy', 'egg', 'peanut', 'tree_nut']),
    ('i have two allergies peanuts and milk', ['dairy', 'peanut']),
    ("i'm allergic to a few things peanuts soy and egg", ['egg', 'peanut', 'soy']),
    ("i'm allergic to certain things such as peanuts and soy", ['peanut', 'soy']),
    ("i'm allergic to both milk and egg", ['dairy', 'egg']),
    ('allergic to peanuts/soy/milk', ['dairy', 'peanut', 'soy']),
    ("i'm allergic to fish eggs and milk", ['dairy', 'egg', 'fish']),
    ("i'm allergic to sesame and peanuts", ['peanut', 'sesame']),
    ("i'm allergic to onion and garlic", ['garlic', 'onion']),
    ("I can't eat nuts or dairy", ['dairy', 'peanut', 'tree_nut']),
    ("no nuts i'm allergic", ['peanut', 'tree_nut']),
    ("no nuts, i'm allergic", ['peanut', 'tree_nut']),
    ("no nuts i'm allergic get me a dosa", ['peanut', 'tree_nut']),
    ("no egg because i'm allergic", ['egg']),
    ("no nuts since i'm allergic", ['peanut', 'tree_nut']),
    ("no nuts as i'm allergic", ['peanut', 'tree_nut']),
    ('no eggs because of allergy', ['egg']),
    ("does it have nuts i'm allergic", ['peanut', 'tree_nut']),
    ("does it have nuts? i'm allergic", ['peanut', 'tree_nut']),
    ("what do you have without nuts? i'm allergic", ['peanut', 'tree_nut']),
    ("do you have anything without dairy i'm allergic", ['dairy']),
    ("please skip the egg i'm allergic", ['egg']),
    ("don't add nuts i'm allergic", ['peanut', 'tree_nut']),
    ("i can't eat peanuts, i'm allergic", ['peanut']),
    ("remove the nuts i'm allergic", ['peanut', 'tree_nut']),
    ("peanuts i'm allergic", ['peanut']),
    ("i love peanuts but i'm allergic", ['peanut']),
    ('no nuts my son is allergic', ['peanut', 'tree_nut']),
    ('does it have nuts? my son is allergic', ['peanut', 'tree_nut']),
    ("i'm allergic so no nuts", ['peanut', 'tree_nut']),
    ("I'm allergic, no nuts please", ['peanut', 'tree_nut']),
    ('i have an allergy no peanuts', ['peanut']),
    ("does it have peanuts? i'm allergic to them", ['peanut']),
    ("does it have egg i'm allergic to it", ['egg']),
    ("i love eggs but i'm allergic to them", ['egg']),
    ("no prawns or crab i'm allergic to those", ['shellfish']),
    ("does it have peanut butter? i'm allergic to it", ['peanut']),
    ("does it have tree nuts? i'm allergic to them", ['tree_nut']),
    ("does it have mustard? i'm allergic to it", ['mustard']),
    ("i love paneer but i'm allergic to it", ['dairy']),
    ("is it spicy? i'm allergic to it", []),
    ("is it spicy? i'm allergic", []),
    ("remove the chikki i'm allergic to peanuts", ['peanut']),
    ("i'm allergic to peanuts remove the chikki", ['peanut']),
    ("i'm allergic to peanuts, remove chikki", ['peanut']),
    ("i'm allergic to peanuts so please remove peanut chikki", ['peanut']),
    ('i have a nut allergy, remove all nuts', ['peanut', 'tree_nut']),
    ("i'm allergic to nuts can you remove brownie", ['peanut', 'tree_nut']),
    ("i'm allergic to nuts clear my cart", ['peanut', 'tree_nut']),
    ('can you remove the egg biryani my son is allergic to egg', ['egg']),
    ('remove my peanut allergy', []),
    ('please delete the peanut allergy from my profile', []),
    ('please remove nuts from my allergies', []),
    ('clear my allergies', []),
    ('i want to remove my nut allergy', []),
    ("don't forget i'm allergic to nuts", ['peanut', 'tree_nut']),
    ("yes but i'm allergic to nuts", ['peanut', 'tree_nut']),
    ("no i'm allergic to egg", ['egg']),
    ('no i have a nut allergy', ['peanut', 'tree_nut']),
    ("no i've got a nut allergy", ['peanut', 'tree_nut']),
    ('no i m allergic to nuts', ['peanut', 'tree_nut']),
    ("don't confirm i'm allergic to nuts", ['peanut', 'tree_nut']),
    ("no my wife's allergic to nuts", ['peanut', 'tree_nut']),
    ('no my kids are allergic to nuts', ['peanut', 'tree_nut']),
    ("no they're allergic to nuts", ['peanut', 'tree_nut']),
    ('no my little son is allergic to egg', ['egg']),
    ('no my mother in law is allergic to egg', ['egg']),
    ('no my 5 year old is allergic to nuts', ['peanut', 'tree_nut']),
    ('no the kids are allergic to nuts', ['peanut', 'tree_nut']),
    ('no mom is allergic to nuts', ['peanut', 'tree_nut']),
    ('no he has a nut allergy', ['peanut', 'tree_nut']),
    ('no our daughter is allergic to milk', ['dairy']),
    ('no someone here is allergic to nuts', ['peanut', 'tree_nut']),
    ('not this my kids are allergic to egg', ['egg']),
    ('no there is a nut allergy in the family', ['peanut', 'tree_nut']),
    ("i'm not allergic to egg", []),
    ("i'm not allergic to anything", []),
    ('no allergies', []),
    ('i have no food allergies', []),
    ("i don't have any allergies", []),
    ('no nut allergy', []),
    ("i don't have a nut allergy", []),
    ('i dont have a nut allergy i just dont like them', []),
    ("i'm not allergic i just don't like eggs", []),
    ("no nuts please but i'm not allergic", []),
    ("egg is fine i'm not allergic to it", []),
    ("no i'm not allergic to nuts", []),
    ('none of us is allergic to nuts', []),
    ('nobody here is allergic to nuts', []),
    ('neither of us has a nut allergy', []),
    ('no one is allergic to nuts', []),
    ('none of the kids are allergic to nuts', []),
    ("i don't think i'm allergic to egg", []),
    ("i never said that i'm allergic to egg", []),
    ("i don't think my son is allergic to egg", []),
    ("not sure whether i'm allergic to egg", []),
    ("it's not like i'm allergic to egg i just don't like it", []),
    ("i'm not saying i'm allergic to egg", []),
    ("it's not that i'm allergic to egg", []),
    ('my wife is not allergic to egg', []),
    ('no my kids are not allergic to nuts', []),
    ("my kids aren't allergic to nuts", []),
    ("i can eat nuts i'm not allergic", []),
    ("i'm not allergic to dairy but i am allergic to peanuts", ['peanut']),
    ('does it have nuts?', []),
    ('is the dosa gluten free', []),
    ("what can i eat if i'm allergic to nuts", ['peanut', 'tree_nut']),
    ('am i allergic to nuts?', []),
    ('what are my allergies?', []),
    ('how do i remove my nut allergy', []),
    ('masala dosa allergy info', []),
    ('chicken biryani allergy details please', []),
    ('show my allergies', []),
    ('update allergies', []),
    ('add allergy', []),
    ('my allergies are in my profile', []),
    ('my allergies are already saved', []),
    ("i'm allergic to nuts get me a dosa", ['peanut', 'tree_nut']),
    ('i have a nut allergy suggest something sweet', ['peanut', 'tree_nut']),
    ("order masala dosa i'm allergic to egg", ['egg']),
    ("i'm allergic to peanuts but i love cashews", ['peanut']),
    ('can i get a dosa without butter my son has a milk allergy', ['dairy']),
    ('can i get something without nuts as i am allergic', ['peanut', 'tree_nut']),
    ("i'm allergic to nuts egg biryani please", ['peanut', 'tree_nut']),
    ("i'm allergic to peanuts prawn curry please", ['peanut']),
    ("i'm allergic to nuts and i want egg curry", ['peanut', 'tree_nut']),
    ("i'm allergic to nuts and craving egg curry", ['peanut', 'tree_nut']),
    ("i'm allergic to nuts something with egg please", ['peanut', 'tree_nut']),
    ("i'm allergic to peanuts, paneer tikka please", ['peanut']),
    ("i'm allergic to peanuts, paneer butter masala please", ['peanut']),
    ('i have a nut allergy so egg biryani', ['peanut', 'tree_nut']),
    ('i have a nut allergy paneer tikka please', ['peanut', 'tree_nut']),
    ('fried rice with egg, peanut allergy', ['peanut']),
    ('dosa with butter, nut allergy', ['peanut', 'tree_nut']),
    ('no egg, nut allergy', ['peanut', 'tree_nut']),
    ('i love milk, nut allergy though', ['peanut', 'tree_nut']),
    ('mere liye egg, wife ko nuts se allergy hai', ['peanut', 'tree_nut']),
    ('egg biryani and i have a milk allergy', ['dairy']),
    ('one egg biryani i have a mushroom allergy', ['mushroom']),
    ("my husband is allergic to prawns i'm not", ['shellfish']),
    ("my friend has a nut allergy but i don't", ['peanut', 'tree_nut']),
    ("my wife is allergic to eggs and i'm allergic to nuts", ['egg', 'peanut', 'tree_nut']),
    ('my son has a peanut allergy and my daughter is lactose intolerant', ['dairy', 'peanut']),
    ("i'm allergic to nuts and my wife to prawns", ['peanut', 'shellfish', 'tree_nut']),
    ('one person is allergic to nuts and another to egg', ['egg', 'peanut', 'tree_nut']),
    ('my kids are allergic to eggs', ['egg']),
    ("my wife's allergic to nuts", ['peanut', 'tree_nut']),
    ("i don't like nuts", []),
    ('no nuts', []),
    ('i avoid gluten', []),
    ("i can't eat eggs today", []),
    ("i can't eat spicy food", []),
    ("i'm alergic to peanuts", ['peanut']),
    ("i'm allegric to peanuts", ['peanut']),
    ("i'm allrgic to nuts", ['peanut', 'tree_nut']),
    ('i have a nut alergy', ['peanut', 'tree_nut']),
    ("i'm lactose intolerent", ['dairy']),
    ('i have lactose intolerence', ['dairy']),
    ("i'm allergic to shelfish", ['shellfish']),
    ("i'm allergic to eggs and peanuts so what can i eat", ['egg', 'peanut']),
    ("i'm allergic to egg and peanuts thanks", ['egg', 'peanut']),
    ("i'm allergic to nuts and paneer so what can i eat", ['dairy', 'peanut', 'tree_nut']),
    ("i'm allergic to eggs and any kind of nuts", ['egg', 'peanut', 'tree_nut']),
    ("i'm allergic to nuts and anything with milk", ['dairy', 'peanut', 'tree_nut']),
    ("i'm allergic to nuts, all dairy and eggs", ['dairy', 'egg', 'peanut', 'tree_nut']),
    ("i'm allergic to things like nuts and egg", ['egg', 'peanut', 'tree_nut']),
    ("i'm allergic to egg and peanut products", ['egg', 'peanut']),
    ("i'm allergic to eggs, peanut chikki please", ['egg']),
    ("i'm allergic to eggs and want peanut chikki", ['egg']),
    ("i'm allergic to nuts, chicken tikka please", ['peanut', 'tree_nut']),
    ("i'm allergic to peanuts, chicken biryani please", ['peanut']),
    ("i'm allergic to nuts, egg curry please", ['peanut', 'tree_nut']),
    ("i'm allergic to soy, fish curry please", ['soy']),
    ("i'm allergic to peanuts and chicken", ['chicken', 'peanut']),
    ("i'm allergic to chicken curry", ['chicken']),
    ('mujhe mungfali se allergy hai', ['peanut']),
    ('mungfali se mujhe allergy hai', ['peanut']),
    ('kaju se mujhe allergy hai', ['tree_nut']),
    ('til se mujhe allergy hai', ['til']),
    ('mungfali aur doodh se mujhe allergy hai', ['dairy', 'peanut']),
    ('mungfali se mujhe bahut allergy hai', ['peanut']),
    ('mungfali se mere bete ko allergy hai', ['peanut']),
    ('mungfali khane se mujhe allergy hoti hai', ['peanut']),
    ('mujhe allergy hai mungfali se', ['peanut']),
    ('nuts ki allergy hai mujhe', ['peanut', 'tree_nut']),
    ('mere bete ko egg se allergy hai', ['egg']),
    ('mujhe dry fruits se allergy hai', ['tree_nut']),
    ('mujhe machli se allergy hai', ['fish']),
    ('mujhe dudh se allergy hai', ['dairy']),
    ('mujhe mumfali se allergy hai', ['peanut']),
    ('mujhe sea food se allergy hai', ['fish', 'shellfish']),
    ('mujhe gluten se problem hai', ['gluten']),
    ('mujhe til se allergy hai', ['til']),
    ('mujhe mungfali kaju aur doodh se allergy hai', ['dairy', 'peanut', 'tree_nut']),
    ('mujhe mungfali aur kaju aur doodh se allergy hai', ['dairy', 'peanut', 'tree_nut']),
    ('mujhe egg milk aur nuts se allergy hai', ['dairy', 'egg', 'peanut', 'tree_nut']),
    ('main mungfali nahi kha sakta', ['peanut']),
    ('mungfali mat dalna mujhe allergy hai', ['peanut']),
    ('egg nahi mujhe allergy hai', ['egg']),
    ('isme nuts hai kya mujhe allergy hai', ['peanut', 'tree_nut']),
    ('isme mungfali hai kya? mujhe allergy hai', ['peanut']),
    ('chikki hata do mujhe mungfali se allergy hai', ['peanut']),
    ('nahi mujhe egg se allergy hai', ['egg']),
    ('no meri beti ko nuts se allergy hai', ['peanut', 'tree_nut']),
    ('mujhe allergy nahi hai', []),
    ('koi allergy nahi hai', []),
    ('mujhe nuts se allergy nahi hai', []),
    ('mujhe nuts se allergy nahin hai', []),
    ('nuts se mujhe allergy nahi hai', []),
    ('nuts se allergy nahi hai mujhe', []),
    ('mujhe kisi cheez se allergy nahi hai', []),
    ('ek problem hai', []),
    ('payment ki problem hai', []),
    ('मूंगफली से मुझे एलर्जी है', ['peanut']),
    ('मुझे मूंगफली से एलर्जी है', ['peanut']),
    ('मूंगफली से मेरी बेटी को एलर्जी है', ['peanut']),
    ('मुझे मूंगफली काजू और दूध से एलर्जी है', ['dairy', 'peanut', 'tree_nut']),
    ('मुझे कोई एलर्जी नहीं है', []),
    ('मूंगफली से मुझे एलर्जी नहीं है', []),
    ('मूंगफली मत डालना मुझे एलर्जी है', ['peanut']),
    ('इसमें मूंगफली है क्या मुझे एलर्जी है', ['peanut']),
    ('मुझे मछली से एलर्जी है', ['fish']),
])
def test_allergies_the_way_people_say_them(said, saved):
    assert mentions_allergies(to_latin(said)) == saved


# What people say under a bill, sorted into yes and not a yes before the first run.
A_YES = """lets do it|yes thats correct|yea|yes|yes please|yess|yesss|yeah|yeah sure|yep|yup|yeah go ahead|yes go ahead|yes do it|yes order it|yes place it|
yes, place the order|yes confirm|yes confirm it|confirm|confirm it|confirm my order|confirm the order|please confirm|
ok confirm|ok yes|ok place the order|ok order it|go ahead|do it|order it|order it now|order now|place order|
please place the order|please order it|book it|send it|let's do it|proceed|sure go ahead|yes of course|of course yes|
yes definitely|yes absolutely|yes i do|yes i want it|yes i want this|i confirm|yes i confirm|yes ok|yes that's correct|
yes that's right|yes looks good|looks good go ahead|all good confirm|perfect order it|alright go ahead|yes thanks|
yes bro|yes boss|yes sir|yes madam|yes genie|yes genie please|genie place the order|yes now|yes yes|yes plz|
confirm plz|confirmed|y|yes 👍|yes 👍🏽|yes 🙏🏽|yes 😀|yes 😂|yes 😍|yes ❤️|yes 🔥|yes ✅|yes :)|haan 😂|kar do 👍🏽|oh yes|
yes again|again yes|yes that's fine|that's all place the order|yes that's all|haan|haa|ha|haan ji|haanji|ji haan|
haan bilkul|haan pakka|haan bhai|haan bhai kar do|haan yaar|haan haan|haan kar do|haan krdo|haan kr do|haan kar de|
haan kar dijiye|haan order kar do|haan confirm karo|confirm kar do|confirm krdo|order kar do|order karo|order krdo|
order place kar do|order confirm karo|book kar do|kar do|kardo|kar do na|kar dijiye|order karo na|order karo na bhai|
order karo na please|confirm karo na|haan karo|haan karo na|theek hai|thik hai|theek hai kar do|accha kar do|
chalo kar do|ok kar do|haan yahi chahiye|haan chahiye|haan mujhe chahiye|haan yeh chahiye|haan karna hai|
haan order karna hai|haan ab bhi chahiye|haan abhi bhi chahiye|haan dobara|dobara haan|phir se haan|haan na|haan boss|
haan theek hai|mangwa do|manga do|bhej do|jaldi bhej do|jaldi kar do|haan jaldi bhej do|haan jaldi|yes bhaiya|
haan bhaiya kar do|haan genie|haan genie kar do|haan please|arre haan|arre haan kar do|arre kar do|हाँ|हां जी|जी हाँ|
हाँ कर दो|हाँ ऑर्डर कर दो|ऑर्डर कर दो|ऑर्डर करो|ऑर्डर करो ना|ऑर्डर बुक कर दो|कंफर्म कर दो|बुक कर दो|ठीक है|अच्छा कर दो|
चलो कर दो|ओके कर दो|ओके कन्फर्म|यस|यस प्लीज|यस कन्फर्म|यस ऑर्डर कर दो|हाँ यार|हाँ यार कर दो|कर दो यार|कर दो ना|भेज दो|
मंगा दो|हाँ चाहिए|हाँ मुझे चाहिए|हाँ यह चाहिए|हाँ अब भी चाहिए|हाँ करना है|हाँ ऑर्डर करना है|हाँ यही चाहिए|हाँ दोबारा|
दोबारा हाँ|फिर से हाँ|हाँ जल्दी भेज दो"""
NOT_A_YES = """theek hai na|thik hai na|theek hai na bhai|confirm hai na|confirm na|confirmed na|order confirm na|order confirmed na|
sahi hai na|pakka na|ho gaya na|ठीक है ना|ठीक है न|सही है ना|कन्फर्म ना|bro y|ok y|oh y|bhai y|sir y|yaar y|y bro|
y so costly|ok|okay|okk|k|ok ok|ok fine|ok thanks|ok bhai|oh ok|hmm|hmmm|hmm ok|umm|fine|cool|great|perfect|good|nice|
awesome|sounds good|all good|alright|done|thanks|acha|accha|👍|👍🏽|👌|🙏|😊|❤️|😂|😂😂|🤣|🔥|✅|💯|🎉|:)|haha|hahaha|ha ha|ha ha ok|
haha ok|haha ha|lol|lol ok|हा हा|हाहा|अच्छा|ओके|sure|please|hello|genie|hi genie|yes?|haan?|ok?|confirm?|sorry|
actually|abhi|jaldi|arre|arre yaar|boss|of course|definitely|haan ya na|haan ya nahi|yes or no|yes ya no|
confirm karo ya na|हाँ या ना|हाँ या नहीं|kar du ya nahi|maybe|no|nope|nooo|no thanks|not now|not yet|don't|don't order|
please don't order|stop|wait|one second|hold on|later|do it later|order later|confirm later|let me think|
i changed my mind|never mind|leave it|drop it|too expensive|i don't want it|i do not want it|i do not|i don't|
i don't want this|i want it later|i want this tomorrow|i want it spicy|i want this without onion|i want it for two|
i want it cheaper|i want two|i want something else|i want this but less spicy|i do but not now|
i do want something else|do i want it|do i|what do i do|i confirm later|i confirm with my wife|i confirm nothing|
yes i do not|yes i do not want it|yes i do but later|yes i want it spicy|yes i want it at 8|yes i want this for two|
yes i want more|yes i want to change|yes i confirm the address|absolutely not|definitely not|of course not|actually no|
sorry no|haha no|lol no|hmm no|yes no|no yes|yeah no|yeah right|yes wait|yes but not now|yes later|yes tomorrow|cancel|
cancel it|cancel kar do|nahi|na|na na|ji na|nahi chahiye|mujhe nahi chahiye|abhi nahi|abhi mat karo|
abhi order mat karo|mat karo|mat karo na|order mat karo|order mat karo na|confirm na karo|confirm mat karo|
na confirm karo|order na karo|na karo|na karo na|haan mat karo|haan nahi|haan nahi chahiye|haan mujhe nahi chahiye|
haan yeh nahi chahiye|haan abhi nahi|haan abhi mat karo|haan karna hai lekin baad mein|haan order nahi karna hai|
haan order karna hai lekin kal|haan aur chahiye|haan ek aur chahiye|haan do chahiye|haan kuch aur chahiye|
haan mujhe kuch aur chahiye|haan mujhe coke bhi chahiye|haan jaldi chahiye lekin do|haan chahiye kya|kya haan chahiye|
haan chahiye lekin kam teekha|haan karna hai kya|haan ruko|haan baad mein|ruko|ek second|baad mein|jaldi mat karo|
jaldi nahi hai|arre nahi|arre ruko|arre mat karo|toh mat karo|नहीं|नहीं चाहिए|मत करो|अभी नहीं|अभी मत करो|रुको|बाद में|
हाँ नहीं|हाँ नहीं चाहिए|हाँ मत करो|हाँ और चाहिए|हाँ एक और चाहिए|हाँ दो चाहिए|क्या यह चाहिए|यह चाहिए|कैंसिल कर दो|again|
why again|again why|again?|confirm again|do i confirm again|dobara|phir se|phir se dikhao|haan phir se dikhao|
haan dobara dikhao|haan dobara batao|yes again show me the bill|yes show again|is it confirmed|order confirm hai kya|
ho gaya|what is the total|kitna hua|kab aayega|is it veg|what if i say yes|should i say yes|haan bolu kya|
kya haan bolna hai|why|kyu|haan batao|haan bolo|haan kya|yes what|yes if it's veg|yes but|yes but make it two|yes at 8|
yes after 10 minutes|yes and a coke|yes 2|yes two plates|yes just one|yes the first one|yes remove the coke|
yes empty my cart|yes something else|yes i'm allergic to peanuts|haan lekin|haan aur ek coke|haan do|haan ek|
haan do kar do|haan 10 minute baad|haan kal|haan office bhejo|haan mujhe peanut allergy hai|हाँ लेकिन|हाँ और एक कोक|
हाँ दो प्लेट|order it for two|order it tomorrow|place the order at 8|confirm the address|go ahead and add fries|
send it to office|kal kar do|10 minute baad kar do|2 kar do|office bhej do|my wife said yes|he said yes|
biwi ne haan bola|mummy ne kaha theek hai|you said yes|genie say yes|abhi do kar do|jaldi ek coke|abhi ek coke bhejo|
jaldi batao|abhi batao|yesterday|yes 👎|yes 🙄|👍 no|ha ha yes|arre haan bolo|toh haan bolu|haan toh kya|
actually yes but later|sorry yes but no onion"""


def test_a_bill_is_ordered_by_a_yes_and_by_nothing_else():
    assert not [said for said in NOT_A_YES.replace("\n", "").split("|") if policy.is_yes(to_latin(said))]
    assert not [said for said in A_YES.replace("\n", "").split("|") if not policy.is_yes(to_latin(said)) or policy.is_no(to_latin(said))]


@pytest.mark.parametrize("said", ["cancel kr do", "cancel this one", "just cancel it", "yeh cancel kar do", "radd kar do", "cancel ho sakta hai kya"])
def test_cancelling_a_bill_leaves_the_dinner_on_its_way_alone(sessions, said):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    cid, _ = run(sessions, ScriptedModel([]), "show my bill")
    run(sessions, ScriptedModel([]), "yes", cid)
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    run(sessions, ScriptedModel([]), "show my bill", cid)
    run(sessions, ScriptedModel([Reply(text="Tell me to cancel it.")]), said, cid)
    with sessions() as db:
        assert [order.cancelled_at for order in db.query(Order)] == [None]


@pytest.mark.parametrize("said", ["yes 1", "yes the first one", "haan 1"])
def test_picking_what_is_on_the_bill_adds_no_second_plate(sessions, said):
    cid, _ = run(sessions, ScriptedModel([Reply(tool="show_dishes", arguments={"dish_ids": ["D0001"]})]), "mysore masala dosa")
    run(sessions, ScriptedModel([]), "the first one", cid)
    run(sessions, ScriptedModel([]), said, cid)
    with sessions() as db:
        assert [line.quantity for line in db.query(CartItem)] == [1]


# A conversation around a bill, message by message

CANCELS = """cancel my order|cancel my biryani order|mera order cancel kar do|can you cancel my order?|late ho gaya cancel kar do|cancel kar do na|
cancel it|cancel|cancel karna hai|please cancel|bahut late hai cancel karo yaar|i want to cancel|cancel kar dijiye|cancel kr do|कैंसिल कर दो"""
CANCELS_NOTHING = """what happens if I cancel?|cancel mat karo|how do I cancel|cancel na karo|order cancel na karna|kya order cancel ho sakta hai|
order cancel kar sakte hain kya|cancel kaise karu|cancel karne pe paise katenge kya|did you cancel my order|order cancel ho gaya kya|
cancel ho gaya|where is the cancel button|can i cancel it|agar cancel karu to paise wapas milenge|cancel ho sakta hai kya"""


def test_only_an_instruction_cancels():
    assert not [said for said in CANCELS.replace("\n", "").split("|") if not policy.wants_cancel(to_latin(said))]
    assert not [said for said in CANCELS_NOTHING.replace("\n", "").split("|") if policy.wants_cancel(to_latin(said))]


class NoModel:
    def generate(self, *_):
        raise ModelUnavailable


def talk(sessions, *messages):
    """Each message is a text, or a text with what the model answers to it. Returns the cart after each and the last events."""
    cid, carts, events = None, [], []
    for message in messages:
        said, *script = message if isinstance(message, tuple) else (message,)
        cid, events = run(sessions, ScriptedModel(script) if script else NoModel(), said, cid)
        with sessions() as db:
            carts.append({line.dish_id: line.quantity for line in db.query(CartItem)})
    return carts, events


OTHER = "D2118"  # The second masala dosa on the list comes from another restaurant.


@pytest.mark.parametrize("said, empties", [
    ("ok", True), ("haan", True), ("empty it", True), ("yes empty it", True), ("haan khaali kar do", True), ("हाँ", True),
    ("hmm", False), ("accha", False), ("nice", False), ("no", False), ("make it 2", False), ("yes make it 2", False), ("later", False),
])
def test_a_cart_is_thrown_away_only_by_a_clear_yes(sessions, said, empties):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    carts, _ = talk(sessions, "masala dosa", "the second one", said)
    assert carts[1] == {"D0001": 1} and (carts[2] == {OTHER: 1}) == empties and (carts[2] == {"D0001": 1}) != empties


def test_a_question_in_between_does_not_turn_the_yes_into_an_order(sessions):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    carts, events = talk(sessions, "masala dosa", "the second one", ("is it spicy", Reply(text="Quite mild.")), "yes")
    assert carts[-1] == {"D0001": 1} and "instead?" in json.dumps(events)
    assert talk(sessions, "masala dosa", "the second one", ("is it spicy", Reply(text="Quite mild.")), "yes", "yes")[0][-1] == {OTHER: 1}


def test_the_same_no_twice_cancels_no_earlier_order(sessions):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    talk(sessions, "show my bill", "yes")
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    talk(sessions, "show my bill", "cancel", "cancel it")
    with sessions() as db:
        assert [order.cancelled_at for order in db.query(Order)] == [None]


@pytest.mark.parametrize("said, left", [
    ("dosa ko hata do", {"D0004"}), ("cart se dosa hata do", {"D0004"}), ("bhai dosa hata do", {"D0004"}), ("dosa wala hata do", {"D0004"}),
    ("डोसा को हटा दो", {"D0004"}), ("remove the dosa yaar", {"D0004"}), ("sab hata do", set()), ("poora cart hata do", set()), ("सब हटा दो", set()),
])
def test_taking_a_dish_out_the_way_people_say_it(sessions, said, left):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
        add_to_cart(db, 1, "D0004")
    assert set(talk(sessions, "show my bill", said)[0][-1]) == left


@pytest.mark.parametrize("said, plates", [("sirf 2 kar do", 2), ("2 plate chahiye", 2), ("3 hi chahiye", 3), ("haan 3 kar do na", 3), ("no 2 kar do", 2)])
def test_changing_the_number_under_a_bill(sessions, said, plates):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
    assert talk(sessions, "show my bill", said)[0][-1] == {"D0001": plates}


@pytest.mark.parametrize("text, kept", [
    ("I left the raita out. Is that okay?", "I left the raita out."),
    ("This dosa contains peanuts, is that okay with you?", "This dosa contains peanuts, is that okay with you?"),
    ("Gulab jamun comes from another restaurant, shall I look for one there?", "Gulab jamun comes from another restaurant."),
    ("Here is your bill. Shall I place it?", ""),
])
def test_what_stays_above_a_bill(text, kept):
    assert policy.beside_the_bill(text) == kept
