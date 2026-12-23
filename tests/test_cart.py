import pytest

from app.models import Restaurant
from app.services.cart import (
    add_allergy,
    add_to_cart,
    clear_cart,
    get_my_profile,
    update_cart_item,
    view_cart,
)


@pytest.mark.parametrize(
    "dish_id, quantity, code",
    [
        ("D0003", 1, "ALLERGEN_CONFLICT"),
        ("D0002", 1, "DIET_CONFLICT"),
        ("D0301", 1, "ALLERGEN_CONFLICT"),
        ("D0305", 1, "RESTAURANT_CLOSED"),
        ("D0026", 1, "DIET_CONFLICT"),
        ("D0027", 1, "OUT_OF_DELIVERY_AREA"),
        ("D9999", 1, "NOT_FOUND"),
        ("D0001", 0, "QUANTITY_LIMIT"),
        ("D0001", 21, "QUANTITY_LIMIT"),
        ("D0001", -1, "QUANTITY_LIMIT"),
        ("D0001", True, "QUANTITY_LIMIT"),
        ("D0001", 1.5, "QUANTITY_LIMIT"),
    ],
)
def test_refusals_leave_cart_empty(db, make_user, dish_id, quantity, code):
    uid = make_user(diet="veg", allergens=["nuts"]).id
    result = add_to_cart(db, uid, dish_id, quantity)
    assert result["error"]["code"] == code
    assert result["error"]["message"]
    assert view_cart(db, uid)["items"] == []


def test_same_name_different_ids_prices_and_longest_prep(db, make_user):
    uid = make_user().id
    add_to_cart(db, uid, "D0003", 2)
    cart = add_to_cart(db, uid, "D0004")
    assert cart["items"] == [
        {"dish_id": "D0003", "name": "Rava Upma", "quantity": 2, "unit_price": 343, "line_total": 686, "person": None},
        {"dish_id": "D0004", "name": "Rava Upma", "quantity": 1, "unit_price": 286, "line_total": 286, "person": None},
    ]
    assert cart["total"] == 972 and cart["eta_minutes"] == 48
    assert "over budget" in cart["warnings"]
    assert cart == view_cart(db, uid)
    assert add_to_cart(db, uid, "D0151")["error"]["code"] == "DIFFERENT_RESTAURANT"
    assert update_cart_item(db, uid, "D0004", 0)["eta_minutes"] == 40
    assert update_cart_item(db, uid, "D0003", 0)["restaurant_id"] is None
    assert add_to_cart(db, uid, "D0151")["restaurant_id"] == "R007"


def test_increment_replace_and_clear_are_scoped(db, make_user):
    a, b = make_user().id, make_user().id
    add_to_cart(db, a, "D0001", 19)
    assert add_to_cart(db, a, "D0001")["items"][0]["quantity"] == 20
    assert add_to_cart(db, a, "D0001")["error"]["code"] == "QUANTITY_LIMIT"
    assert update_cart_item(db, a, "D0001", 21)["error"]["code"] == "QUANTITY_LIMIT"
    assert update_cart_item(db, a, "D0001", 2)["total"] == 686
    assert update_cart_item(db, b, "D0001", 0)["error"]["code"] == "NOT_FOUND"
    add_to_cart(db, b, "D0001")
    assert clear_cart(db, b)["items"] == []
    assert clear_cart(db, b)["total"] == 0
    assert view_cart(db, a)["total"] == 686


def test_allergies_only_get_stricter_and_unsafe_items_can_be_removed(db, make_user):
    user = make_user(allergens=["Milk"])
    add_to_cart(db, user.id, "D0010")
    for value in ["Nuts", "peanuts", " Sesame ", ""]:
        add_allergy(db, user.id, value)
    profile = get_my_profile(db, user.id)
    assert profile["allergens"] == ["dairy", "peanut", "sesame", "tree_nut"]
    assert profile["unknown_allergens"] == ["sesame"]
    assert "password_hash" not in profile
    assert update_cart_item(db, user.id, "D0010", 2)["error"]["code"] == "ALLERGEN_CONFLICT"
    assert any("allergen" in w for w in view_cart(db, user.id)["warnings"])
    db.get(Restaurant, "R001").is_open = False
    assert update_cart_item(db, user.id, "D0010", 0)["total"] == 0


def test_groundnut_and_fish_block_all_ordering_paths(db, make_user):
    from app.services.menu import get_menu
    from app.services.orders import place_order, preview_order
    from app.services.search import search_restaurants

    for city, rid, dish, allergy in [
        ("Bengaluru", "R031", "D0754", "groundnut"), ("Delhi", "R015", "D0352", "fish")
    ]:
        uid = make_user(city=city).id
        add_to_cart(db, uid, dish)
        key = preview_order(db, uid)["confirmation_id"]
        add_allergy(db, uid, allergy)
        assert add_to_cart(db, uid, dish)["error"]["code"] == "ALLERGEN_CONFLICT"
        assert not search_restaurants(db, uid, query=dish)["restaurants"]
        menu = get_menu(db, uid, rid)["dishes"]
        assert not next(d for d in menu if d["id"] == dish)["safe_for_you"]
        assert preview_order(db, uid)["error"]["code"] == "ALLERGEN_CONFLICT"
        assert place_order(db, uid, key)["error"]["code"] == "ALLERGEN_CONFLICT"


def test_ids_and_specific_refusals(db, make_user):
    from app.services.menu import get_menu

    uid = make_user(diet="veg", allergens=["groundnut"]).id
    assert get_menu(db, uid, " r001 ")["restaurant"]["id"] == "R001"
    assert add_to_cart(db, uid, " d0001 ")["total"] == 343
    assert update_cart_item(db, uid, " d0001", 2)["total"] == 686
    refusal = add_to_cart(db, uid, "d0754")["error"]
    assert refusal["code"] == "ALLERGEN_CONFLICT"
    assert "Peanut Chikki" in refusal["message"] and "peanut" in refusal["message"]
    assert "Chettinad Chicken" in add_to_cart(db, uid, "D0026")["error"]["message"]
