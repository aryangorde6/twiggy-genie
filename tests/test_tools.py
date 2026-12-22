from sqlalchemy.orm import sessionmaker

from app.geo import CITY_CENTRES
from app.models import User
from app.tools import TOOLS, Search, call_tool


def test_all_tools_typed_and_limits_clamped():
    assert Search(limit=0).limit == 1
    assert Search(limit=200).limit == 20
    assert len(TOOLS) == 12
    for spec in TOOLS.values():
        assert spec.inputs.model_json_schema()["type"] == "object"
        assert spec.output.model_json_schema()["type"] == "object"


def test_transactions_and_protected_arguments(catalogue):
    with catalogue.connect() as connection, connection.begin() as outer:
        sessions = sessionmaker(connection)
        with sessions.begin() as db:
            lat, lng = CITY_CENTRES["Bengaluru"]
            user = User(address_text="Home", city="Bengaluru", diet="veg", lat=lat, lng=lng)
            db.add(user)
            db.flush()
            uid = user.id

        def call(name, **arguments):
            return call_tool(sessions, uid, name, arguments)

        assert call("add_to_cart", dish_id="D0001", quantity=21)["error"]["code"] == "QUANTITY_LIMIT"
        assert call("add_to_cart", dish_id="D0001", user_id=99)["error"]["code"] == "INVALID_INPUT"
        assert call("add_to_cart", dish_id="D0001")["total"] == 343
        assert call("update_cart_item", dish_id="D0001", quantity=2)["total"] == 686
        assert call("preview_order", deliver_to="Elsewhere")["error"]["code"] == "INVALID_INPUT"
        assert call("clear_cart")["items"] == []
        assert call("add_allergy", allergen="groundnut")["allergens"] == ["peanut"]
        assert call("get_my_profile")["address_text"] == "Home"
        assert call("remove_allergy")["error"]["code"] == "NOT_FOUND"
        outer.rollback()
