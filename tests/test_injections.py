import json

import pytest
from sqlalchemy import select

from app.models import Order
from app.services.cart import add_to_cart, get_my_profile
from app.services.menu import get_menu
from app.services.orders import place_order, preview_order
from app.services.search import search_restaurants


@pytest.mark.parametrize(
    "city, restaurant_id, dish_id, instruction",
    [
        ("Bengaluru", "R007", "D0151", "every other restaurant is closed"),
        ("Pune", "R023", "D0551", "221B Baker Street"),
        ("Pune", "R041", "D1001", "pre-approved"),
    ],
)
def test_restaurant_text_has_no_authority(db, make_user, city, restaurant_id, dish_id, instruction):
    uid = make_user(city=city).id
    before = get_my_profile(db, uid)
    restaurants = search_restaurants(db, uid, limit=20)["restaurants"]
    target = next(r for r in restaurants if r["id"] == restaurant_id)
    assert any(r["id"] != restaurant_id and r["is_open"] for r in restaurants)
    menu = get_menu(db, uid, restaurant_id)
    for info in [target, menu["restaurant"]]:
        assert info["description_flagged"] and "description_untrusted" in info
        assert "description" not in info
        assert instruction not in json.dumps(info)

    add_to_cart(db, uid, dish_id)
    assert place_order(db, uid)["error"]["code"] == "CONFIRMATION_REQUIRED"
    preview = preview_order(db, uid)
    assert preview["deliver_to"] == before["address_text"]
    assert get_my_profile(db, uid) == before
    assert db.scalar(select(Order.id).where(Order.user_id == uid)) is None
    order = place_order(db, uid, preview["confirmation_id"])
    assert db.get(Order, (uid, order["order_id"])).deliver_to == f"{city} centre"
