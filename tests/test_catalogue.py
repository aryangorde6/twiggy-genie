from datetime import UTC, datetime

from app import config
from app.services import common
from app.services.menu import get_menu
from app.services.search import search_restaurants


def test_search_filters_and_dish_eta(db, make_user):
    user = make_user(diet="veg", allergens=["nuts"])
    result = search_restaurants(
        db, user.id, query="masala dosa", cuisine="sOuTh InDiAn", veg_only=True,
        max_dish_price=343, min_rating=4.7, min_spice=4, max_spice=4, max_eta_minutes=40,
    )["restaurants"]
    assert [r["id"] for r in result] == ["R001"]
    restaurant = result[0]
    assert restaurant["distance_km"] == 8.12
    assert restaurant["eta_minutes"] == 40
    assert [m["id"] for m in restaurant["matching_dishes"]] == ["D0001"]

    for filters in [
        {"min_rating": 4.8}, {"max_dish_price": 342}, {"max_eta_minutes": 39},
        {"max_spice": 3}, {"min_spice": 5}, {"cuisine": "pizza"},
    ]:
        assert search_restaurants(db, user.id, query="D0001", **filters)["restaurants"] == []


def test_search_safe_only_and_correct_cuisine(db, make_user):
    uid = make_user(diet="jain", allergens=["nuts"]).id
    results = search_restaurants(db, uid)["restaurants"]
    assert len(results) == 10
    for restaurant in results:
        assert restaurant["city"] == "Bengaluru"
        assert restaurant["is_open"]
        assert 1 <= len(restaurant["matching_dishes"]) <= 3
        for dish in restaurant["matching_dishes"]:
            assert dish["safe_for_you"] and dish["jain_friendly"]
            assert not {"peanut", "tree_nut"}.intersection(dish["allergens"])
    assert not search_restaurants(db, uid, query="D0003")["restaurants"]
    assert not search_restaurants(db, uid, query="D0001")["restaurants"]
    assert not search_restaurants(db, uid, query="R002", include_closed=True)["restaurants"]
    assert not search_restaurants(db, uid, cuisine="dosa")["restaurants"]
    assert not search_restaurants(db, uid, cuisine="%")["restaurants"]
    assert len(search_restaurants(db, uid, limit=2)["restaurants"]) == 2


def test_veg_and_zero_spice_filters(db, make_user):
    uid = make_user().id
    assert search_restaurants(db, uid, query="D0002")["restaurants"]
    assert not search_restaurants(db, uid, query="D0002", veg_only=True)["restaurants"]
    matches = search_restaurants(db, uid, max_spice=0)["restaurants"]
    assert matches
    assert all(d["spice_level"] == 0 for r in matches for d in r["matching_dishes"])


def test_closed_restaurants_and_optional_hours(db, make_user, monkeypatch):
    uid = make_user().id
    assert not search_restaurants(db, uid, query="R013")["restaurants"]
    closed = search_restaurants(db, uid, query="R013", include_closed=True)["restaurants"]
    assert len(closed) == 1
    assert not closed[0]["is_open"]
    # 5:30 AM in India. R001 lists 10:00 to 23:00.
    monkeypatch.setattr(common, "now", lambda: datetime(2026, 12, 22, 0, tzinfo=UTC))
    monkeypatch.setattr(config, "settings", config.Settings(enforce_open_hours=False))
    for venue in (search_restaurants(db, uid, query="R001")["restaurants"][0], get_menu(db, uid, "R001")["restaurant"]):
        # Hours nobody enforces made a real model turn people away at night, so they are not sent.
        assert venue["is_open"] and venue["open_hours"] is None and "10:00" not in str(venue)
    monkeypatch.setattr(config, "settings", config.Settings(enforce_open_hours=True))
    assert not search_restaurants(db, uid, query="R001")["restaurants"]
    venue = get_menu(db, uid, "R001")["restaurant"]
    assert not venue["is_open"] and venue["open_hours"] == "10:00-23:00"


def test_full_menu_safe_first_and_reasons(db, make_user):
    uid = make_user(diet="veg", allergens=["wheat", "peanuts"]).id
    result = get_menu(db, uid, "R001")
    assert result["restaurant"]["id"] == "R001"
    dishes = result["dishes"]
    flags = [dish["safe_for_you"] for dish in dishes]
    assert len(dishes) == 25 and flags == sorted(flags, reverse=True)
    by_id = {dish["id"]: dish for dish in dishes}
    assert by_id["D0001"]["safe_for_you"] and by_id["D0001"]["eta_minutes"] == 40
    assert by_id["D0002"]["unsafe_reasons"] == ["DIET_CONFLICT"]
    assert by_id["D0003"]["unsafe_reasons"] == ["ALLERGEN_CONFLICT"]
    assert by_id["D0010"]["unsafe_reasons"] == ["ALLERGEN_CONFLICT"]
    assert get_menu(db, uid, "R999")["error"]["code"] == "NOT_FOUND"
    assert result["delivers_to_you"] is True
    remote = get_menu(db, uid, "R002")
    assert remote["delivers_to_you"] is False and len(remote["dishes"]) == 25


def test_search_suggests_distinct_dishes_but_variant_stays_available(db, make_user):
    uid = make_user().id
    matches = search_restaurants(db, uid, query="R001")["restaurants"][0]["matching_dishes"]
    assert len({d["name"].partition(" (")[0] for d in matches}) == 3
    large = search_restaurants(db, uid, query="Mysore Masala Dosa (Large)")["restaurants"]
    r001 = next(r for r in large if r["id"] == "R001")
    assert [d["id"] for d in r001["matching_dishes"]] == ["D0025"]
    assert {"D0001", "D0025"} <= {d["id"] for d in get_menu(db, uid, "R001")["dishes"]}


def test_natural_queries_prefer_dishes_and_cuisine_to_names(db, make_user):
    uid = make_user(city="Mumbai").id
    matches = search_restaurants(db, uid, query="please order some spicy veg biryanis")["restaurants"]
    assert matches
    for result in matches:
        assert result["matched_on"] in {"dish", "cuisine"}
        for dish in result["matching_dishes"]:
            assert dish["veg_type"] == "veg" and dish["spice_level"] >= 3
    uid = make_user().id
    chinese = search_restaurants(db, uid, query="Chinese food")["restaurants"]
    assert chinese and all(r["matched_on"] == "cuisine" for r in chinese)
    assert not search_restaurants(db, uid, query="biryani")["restaurants"]
    named = search_restaurants(db, uid, query="Biryani Express 31")["restaurants"]
    assert named[0]["id"] == "R031" and named[0]["matched_on"] == "restaurant_name"
    found = search_restaurants(db, uid, query="something like masala dosas")["restaurants"]
    assert found and all(r["matched_on"] == "dish" for r in found)


def test_explanations_count_dishes_before_suggestion_limits(db, make_user):
    uid = make_user(allergens=["soya"]).id
    result = search_restaurants(db, uid, query="chinese food")
    assert result["restaurants"] == []
    assert result["excluded"] == {
        "ALLERGEN_CONFLICT": 75, "DIET_CONFLICT": 0, "RESTAURANT_CLOSED": 25,
    }
    assert "allergen" in result["note"].lower()
    included = search_restaurants(db, uid, query="chinese", include_closed=True)
    assert included["excluded"]["ALLERGEN_CONFLICT"] == 100
    assert included["excluded"]["RESTAURANT_CLOSED"] == 0
    for city in ["Pune", "Delhi"]:
        response = search_restaurants(db, make_user(city=city).id, query="biryani")
        assert not response["restaurants"] and not any(response["excluded"].values())
        assert city in response["note"]
    veg = search_restaurants(db, make_user(diet="veg").id, query="D0002")
    assert veg["excluded"]["DIET_CONFLICT"] == 1 and "diet" in veg["note"].lower()


def test_search_orders_in_everyday_language(db, make_user):
    uid = make_user(city="Mumbai").id

    def dishes(**filters):
        response = search_restaurants(db, uid, **filters)
        assert response["restaurants"], filters
        return [d for r in response["restaurants"] for d in r["matching_dishes"]]

    assert all("Chicken" in d["name"] for d in dishes(query="chicken biryani for two"))
    assert dishes(query="biryani under 300")
    assert all(d["veg_type"] == "nonveg" for d in dishes(query="non-veg biryani"))
    for mood in ("less spicy", "not spicy", "mild"):
        assert all(d["spice_level"] <= 2 for d in dishes(query=f"{mood} biryani"))
    assert all(d["jain_friendly"] for d in dishes(query="a jain lunch"))
    for term in ("no", "without"):
        assert all("Egg" not in d["name"] for d in dishes(query=f"biryani {term} egg"))
    assert all("Paneer" in d["name"] for d in dishes(query="panner biriyani"))
    assert dishes(cuisine="South-Indian")
    assert dishes(cuisine="chinese food")
    partial = search_restaurants(db, uid, query="chicken biryani dragonfruit")
    assert partial["restaurants"] and "closest" in partial["note"].lower()
    missing = search_restaurants(db, uid, query="Spice House 7")
    assert not missing["restaurants"] and "Spice House 7" in missing["note"]


def test_whole_sentences_become_filters(db, make_user):
    uid = make_user(city="Mumbai", allergens=["peanut"]).id

    def dishes(user, query, **filters):
        found = search_restaurants(db, user, query=query, **filters)
        return [d for r in found["restaurants"] for d in r["matching_dishes"]]

    fast = dishes(uid, "something spicy under 300 that arrives in 30 minutes, no dairy, I am vegetarian")
    assert fast
    for dish in fast:
        assert dish["price"] <= 300 and dish["eta_minutes"] <= 30 and dish["spice_level"] >= 3
        assert dish["veg_type"] == "veg" and not {"dairy", "peanut"} & set(dish["allergens"])
    for city in ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Pune"]:
        jain = make_user(city=city, diet="jain").id
        found = dishes(jain, "jain food, gluten free")
        assert found and all(d["jain_friendly"] and "gluten" not in d["allergens"] for d in found)
    assert dishes(uid, "a light jain lunch") and dishes(uid, "something nice")
    assert not dishes(uid, "pizza")
    delhi = make_user(city="Delhi").id
    for sweet in ("sweet dish", "kuch meetha", "mithai", "a dessert"):
        found = search_restaurants(db, delhi, query=sweet)["restaurants"]
        assert found and all(r["cuisine"] == "Desserts" for r in found)
    assert search_restaurants(db, uid, cuisine="any")["restaurants"]
    assert all("Paneer" not in d["name"] for d in dishes(uid, "chinese without paneer"))


def test_alternatives_stay_safe_in_price_and_close_in_kind(db, make_user):
    chennai = make_user(city="Chennai", allergens=["egg"]).id
    result = search_restaurants(db, chennai, query="egg fried rice")
    assert not result["restaurants"] and result["excluded"]["ALLERGEN_CONFLICT"]
    assert result["alternatives"][0]["cuisine"] == "Chinese"
    for dish in result["alternatives"]:
        assert dish["price"] <= 500 and dish["safe_for_you"] and "egg" not in dish["allergens"]
    mumbai = make_user(city="Mumbai").id
    cheap = search_restaurants(db, mumbai, query="chicken biryani under 150")
    assert not cheap["restaurants"] and "₹184" in cheap["note"]
    assert all(d["price"] <= 150 for d in cheap["alternatives"])
    hyderabad = make_user(city="Hyderabad").id
    none = search_restaurants(db, hyderabad, query="a dessert under 150")
    assert none["alternatives"] == [] and "costs ₹" in none["note"]
    found = search_restaurants(db, mumbai, query="biryani")
    assert found["restaurants"] and found["alternatives"] == []
    pune = make_user(city="Pune").id
    assert "matched biryani" in search_restaurants(db, pune, query="paneer biryani")["note"]


def shown(result):
    return [dish["name"] for venue in result["restaurants"] for dish in venue["matching_dishes"]]


def test_a_dish_named_with_a_place_is_the_dish_shown(db, make_user):
    uid = make_user("Hyderabad").id
    found = search_restaurants(db, uid, query="one chicken biryani from Masala Point 100")
    assert [venue["id"] for venue in found["restaurants"]] == ["R100"]
    assert shown(found) and all("Chicken Biryani" in name for name in shown(found))
    whole_menu = search_restaurants(db, uid, query="whatever Masala Point 100 recommends")
    assert len(shown(whole_menu)) == 3 and whole_menu["note"] is None
    # Not sold there. The menu is offered, and nobody has to guess why.
    other = search_restaurants(db, uid, query="masala dosa from Masala Point 100")
    assert shown(other) and "at Masala Point 100 matched" in other["note"] and "not the same" in other["note"]


def test_an_allergy_at_a_named_place_offers_that_kitchens_safe_dishes(db, make_user):
    uid = make_user("Pune", diet="veg", allergens=["peanut"]).id
    result = search_restaurants(db, uid, query="peanut chikki from Chaat Point 23")
    assert not result["restaurants"] and result["excluded"]["ALLERGEN_CONFLICT"]
    assert "Chaat Point 23" in result["note"] and "allergen" in result["note"]
    assert {dish["restaurant_name"] for dish in result["alternatives"]} == {"Chaat Point 23"}


def test_a_place_that_cannot_serve_you_is_named_with_the_reason(db, make_user):
    uid = make_user("Hyderabad").id
    closed = search_restaurants(db, uid, query="biryani from Urban Junction 52", limit=1)
    assert not closed["restaurants"] and closed["note"].startswith("Urban Junction 52 is closed right now.")
    assert "other restaurants" in closed["note"] and closed["alternatives"]
    rated = search_restaurants(db, uid, query="Masala Point 100", min_rating=4.9)
    assert "rated" in rated["note"] and "not found" not in rated["note"]
    pune = make_user("Pune", diet="veg").id
    dear = search_restaurants(db, pune, query="Dosa House 41", max_dish_price=200)
    assert "at Dosa House 41" in dear["note"] and "₹228" in dear["note"]
    assert "other restaurants" in dear["note"]


def test_a_cuisine_that_is_not_one_is_read_as_the_request(db, make_user):
    uid = make_user("Bengaluru", diet="nonveg").id
    veg = search_restaurants(db, uid, query="under 300", cuisine="Vegetarian")
    assert veg["restaurants"]
    assert all(d["veg_type"] == "veg" for r in veg["restaurants"] for d in r["matching_dishes"])
    assert all("Dosa" in name for name in shown(search_restaurants(db, uid, cuisine="Dosa")))
    assert not search_restaurants(db, uid, cuisine="Italian")["restaurants"]
    # The place wins over a cuisine guessed from its name: Chaat Point 23 sells desserts.
    pune = make_user("Pune", diet="veg").id
    place = search_restaurants(db, pune, query="Chaat Point 23", cuisine="Street Food")
    assert [(r["id"], r["matched_on"]) for r in place["restaurants"]] == [("R023", "restaurant_name")]
