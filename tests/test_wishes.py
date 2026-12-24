"""Searches for more than one thing: lists of dishes, the cheapest, and what to offer when nobody sells it."""

from sqlalchemy import select

from app.models import Dish, Restaurant
from app.services.search import search_restaurants


def wanted(db, make_user, query, city="Bengaluru", **profile):
    result = search_restaurants(db, make_user(city, **profile).id, query=query)
    return result, [[dish["name"].partition(" (")[0] for dish in venue["matching_dishes"]] for venue in result["restaurants"]]


def test_a_list_of_dishes_finds_one_kitchen_that_has_them_all(db, make_user):
    result, menus = wanted(db, make_user, "2 masala dosa, 1 medu vada and 3 idli", diet="veg")
    assert menus and result["note"] is None
    for menu in menus:
        # "Masala dosa" also fits a Mysore Masala Dosa. The plain one is what they asked for.
        assert sorted(menu) == ["Idli Sambar", "Masala Dosa", "Medu Vada"]


def test_a_list_nobody_has_in_full_says_so(db, make_user):
    result, menus = wanted(db, make_user, "butter chicken with jeera rice and gulab jamun", "Delhi")
    assert menus and all(sorted(menu) == ["Butter Chicken", "Jeera Rice"] for menu in menus)
    assert "2 of the 3" in result["note"]
    result, menus = wanted(db, make_user, "dosa and paneer butter masala")
    assert all(len(menu) == 1 for menu in menus) and "one restaurant" in result["note"]


def test_veg_for_one_person_does_not_make_the_whole_order_veg(db, make_user):
    """Genie said there is no chicken biryani in Hyderabad, because the friend is vegetarian."""
    query = "one chicken biryani for me and something veg for my friend, same place"
    result, menus = wanted(db, make_user, query, "Hyderabad")
    assert menus and result["note"] is None
    for venue in result["restaurants"]:
        chicken, other = sorted(venue["matching_dishes"], key=lambda dish: dish["veg_type"])
        assert "Chicken Biryani" in chicken["name"] and other["veg_type"] == "veg"
    for query in ("veg biryani and veg fried rice", "something veg and spicy", "veg biryani"):
        for venue in wanted(db, make_user, query, "Mumbai")[0]["restaurants"]:
            assert all(dish["veg_type"] == "veg" for dish in venue["matching_dishes"]), query


def test_a_list_still_obeys_the_profile(db, make_user):
    result, menus = wanted(db, make_user, "pani puri, bhel and vada pav", allergens=["peanut"])
    assert menus and all(menu == ["Pani Puri"] for menu in menus)
    assert result["excluded"]["ALLERGEN_CONFLICT"]


def test_a_word_that_is_in_half_the_menu_finds_no_dish(db, make_user):
    """Delhi has no dosa. "Masala dosa" used to bring Paneer Butter Masala, and people ordered it."""
    for query in ("masala dosa", "dosa (large)"):
        result, menus = wanted(db, make_user, query, "Delhi")
        assert not menus and result["note"] == "No place in Delhi sells that."
        assert "Paneer" not in str(result["alternatives"])
    assert wanted(db, make_user, "masala", "Delhi")[1], "On its own it is all there is to go by"


def test_words_around_the_food_are_not_food(db, make_user):
    for query in ("we are 5 people, need lunch under 1000 total", "surprise me", "mujhe kuch halka khana hai",
                  "ek dosa", "which is better rated, a dosa", "a couple of idli each"):
        result, menus = wanted(db, make_user, query)
        assert menus and result["note"] is None, query
    assert wanted(db, make_user, "something healthier", "Mumbai")[0]["restaurants"][0]["cuisine"] == "Healthy"


def test_a_dish_nobody_sells_gets_the_nearest_kind_of_food(db, make_user):
    for query, city, kind in (("biryani", "Bengaluru", "Rice"), ("biryani", "Pune", "Rice"), ("pepperoni pizza", "Mumbai", "Dabeli")):
        result, menus = wanted(db, make_user, query, city)
        assert not menus and result["note"] == f"No place in {city} sells that."
        assert kind in result["alternatives"][0]["name"], query


def test_cheapest_and_fastest_are_sorted_that_way(db, make_user):
    for query in ("cheapest thing you have", "sabse sasta kya hai", "cheapest dosa"):
        result, _ = wanted(db, make_user, query)
        first = [venue["matching_dishes"][0]["price"] for venue in result["restaurants"]]
        assert first == sorted(first) and len(first) > 1 and result["note"] is None, query
    prices = db.scalars(select(Dish.price).join(Restaurant).where(
        Restaurant.city == "Bengaluru", Restaurant.is_open, Dish.name.contains("Dosa")))
    assert first[0] == min(prices), "The cheapest dosa in town, not the first dish of the cheapest place"
    result, _ = wanted(db, make_user, "what arrives fastest")
    minutes = [venue["eta_minutes"] for venue in result["restaurants"]]
    assert minutes == sorted(minutes) and len(minutes) > 1
    rated = [venue["rating"] for venue in wanted(db, make_user, "dosa")[0]["restaurants"]]
    assert rated == sorted(rated, reverse=True)


def test_a_very_long_list_stays_quick(db, make_user):
    from time import perf_counter

    start = perf_counter()
    wanted(db, make_user, " and ".join(f"dosa vada{n} idli" for n in range(40))[:500])
    assert perf_counter() - start < 1.5
