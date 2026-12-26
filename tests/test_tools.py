import json
import re

import pytest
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
        # An assistant that sends a name is told where to find the id.
        for name, field in (("get_menu", "restaurant_id"), ("add_to_cart", "dish_id")):
            refused = call(name, **{field: "Dosa House 41"})["error"]
            assert refused["code"] == "NOT_FOUND" and "Take the id from a search" in refused["message"]
        assert call("remove_allergy")["error"]["code"] == "NOT_FOUND"
        outer.rollback()


def test_assistant_numbers_nulls_and_specific_errors():
    from app.tools import Add, Update

    for value in (300, 300.0, "300"):
        args = Search(max_dish_price=value, limit=None, veg_only=None, query=None)
        assert args.max_dish_price == 300 and args.limit == 10 and not args.veg_only
    assert Add(dish_id="D0001", quantity=None).quantity == 1
    assert Update(dish_id="D0001", quantity="2").quantity == 2
    for arg, value in [("max_dish_price", 2.5), ("limit", True), ("price", None), ("cuisine", 13)]:
        failure = call_tool(None, 1, "search_restaurants", {arg: value})["error"]
        assert failure["code"] == "INVALID_INPUT"
        assert arg in failure["message"] and "expected" in failure["message"].lower()


def test_a_model_that_fills_in_every_field_can_still_search():
    empty = dict.fromkeys(("cuisine", "max_dish_price", "max_eta_minutes", "min_rating", "min_spice", "limit"), [])
    read = Search.model_validate({"query": "biryani", "veg_only": "", **empty})
    assert read == Search(query="biryani")
    # An empty value is never a dish: a required field still has to be there.
    assert call_tool(None, 1, "add_to_cart", {"dish_id": []})["error"]["code"] == "INVALID_INPUT"


def test_the_descriptions_name_no_real_dish_or_restaurant():
    """One assistant skipped the search and ordered the dish that was our example."""
    for spec in TOOLS.values():
        text = spec.description + json.dumps([spec.inputs.model_json_schema(), spec.output.model_json_schema()])
        assert not re.search(r"\b[DR]\d{3,4}\b", text), text


def test_internal_failure_is_traceable_without_private_data(caplog):
    class Broken:
        def begin(self):
            raise RuntimeError("private address or credential")

    result = call_tool(Broken(), 1, "search_restaurants", {"query": "private query"})
    assert result["error"]["code"] == "INTERNAL_ERROR"
    assert "RuntimeError" in caplog.text and "search_restaurants" in caplog.text
    assert re.search(r"request_id=[0-9a-f]{32}", caplog.text) and re.search(r"at=tools\.py:\d+ ", caplog.text)
    assert "private" not in caplog.text and "RuntimeError" not in str(result)


def test_loose_booleans_and_ratings():
    read = Search.model_validate({"veg_only": "True", "min_rating": "4", "include_closed": "false"})
    assert (read.veg_only, read.min_rating, read.include_closed) == (True, 4.0, False)
    for bad in ({"veg_only": "maybe"}, {"min_rating": "high"}):
        with pytest.raises(ValueError):
            Search.model_validate(bad)


def test_huge_input_is_refused_and_long_messages_stay_fast():
    from time import perf_counter

    from app.agent.preferences import exclusions, mentions_allergies
    from app.services.phrases import parse

    for name, field in (("search_restaurants", "query"), ("add_to_cart", "dish_id"), ("track_order", "order_id")):
        result = call_tool(None, 1, name, {field: "x" * 501})
        assert result["error"]["code"] == "INVALID_INPUT"
    start = perf_counter()
    for text in (" " * 4000, "\n" * 4000, "no a " * 800, "i have a " * 440, "nut and " * 500):
        for read in (parse, exclusions, mentions_allergies):
            read(text)
    assert perf_counter() - start < 2
