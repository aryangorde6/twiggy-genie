import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app import config
from app.agent.policy import clean
from app.models import Dish, Order, OrderEvent, OrderItem, Restaurant
from app.services import common
from app.services.cart import add_allergy, add_to_cart, clear_cart, update_cart_item, view_cart
from app.services.orders import cancel_order, place_order, preview_order, seconds_to_next_stage, track_order

T0 = datetime(2026, 12, 22, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    def advance(minutes):
        monkeypatch.setattr(common, "now", lambda: T0 + timedelta(minutes=minutes))

    advance(0)
    return advance


def count_orders(db, uid):
    return db.scalar(select(func.count()).select_from(Order).where(Order.user_id == uid))


def preview_dosa(db, uid, quantity=1):
    add_to_cart(db, uid, "D0001", quantity)
    return preview_order(db, uid)["confirmation_id"]


def test_preview_shows_snapshot_address_and_uncheckable_allergens(db, make_user):
    uid = make_user(diet="veg", allergens=["SESAME", "milk"]).id
    assert preview_order(db, uid)["error"]["code"] == "CART_EMPTY"
    cart = add_to_cart(db, uid, "D0001")
    result = preview_order(db, uid)
    assert result["cart"] == cart
    assert result["deliver_to"] == "Bengaluru centre"
    assert result["total"] == 343 and result["eta_minutes"] == 40
    assert result["checks"]["diet_ok"] and result["checks"]["budget"] == 500
    assert result["checks"]["unknown_allergens"] == ["sesame"]
    assert "sesame" in result["message_for_user"] and "Cannot check" in result["message_for_user"]
    assert datetime.fromisoformat(result["expires_at"]) == T0 + timedelta(minutes=5)
    assert result["status"] == "not_ordered"
    assert count_orders(db, uid) == 0


def test_an_assistant_can_copy_the_id_of_a_bill(db, make_user):
    """It is short, says what it is and has no letters that look like digits. A wrong copy is still refused."""
    uid = make_user().id
    key = preview_dosa(db, uid)
    assert re.fullmatch(r"bill_[a-hjkmnp-z2-9]{16}", key)
    wrong = place_order(db, uid, key[:-1])["error"]
    assert wrong["code"] == "CONFIRMATION_INVALID" and "Copy the id" in wrong["message"]
    assert count_orders(db, uid) == 0
    assert clean({"text": f"Use {key} now"}) == {"text": "Use [redacted] now"}  # Our own model never sees one.
    assert place_order(db, uid, key)["status"] == "PLACED"


def test_missing_wrong_user_invalid_and_expired(db, make_user, clock):
    a, b = make_user().id, make_user().id
    key = preview_dosa(db, a)
    add_to_cart(db, b, "D0001")
    assert place_order(db, a)["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert place_order(db, a, "made-up")["error"]["code"] == "CONFIRMATION_INVALID"
    assert place_order(db, b, key)["error"]["code"] == "CONFIRMATION_INVALID"
    clock(5)
    assert place_order(db, a, key)["error"]["code"] == "CONFIRMATION_EXPIRED"
    assert count_orders(db, a) == count_orders(db, b) == 0
    assert view_cart(db, a)["total"] == view_cart(db, b)["total"] == 343


def test_confirmation_consumed_price_copied_and_order_private(db, make_user):
    uid, other = make_user().id, make_user().id
    key = preview_dosa(db, uid)
    placed = place_order(db, uid, key)
    oid = placed["order_id"]
    assert placed["status"] == "PLACED"
    assert view_cart(db, uid)["items"] == []
    assert place_order(db, uid, key)["error"]["code"] == "CONFIRMATION_USED"
    assert count_orders(db, uid) == 1
    db.get(Dish, "D0001").price = 999
    db.flush()
    assert db.get(OrderItem, (uid, oid, "D0001")).unit_price == 343
    assert track_order(db, uid, oid)["total"] == 343
    for operation in (track_order, cancel_order):
        assert operation(db, other, oid)["error"]["code"] == "NOT_FOUND"
    assert track_order(db, uid, oid)["status"] == "PLACED"


def test_a_retry_after_a_lost_answer_says_what_the_first_yes_bought(db, make_user):
    """The order was saved and the answer never arrived. "Already used" alone invites a second dinner."""
    uid, other = make_user().id, make_user().id
    key = preview_dosa(db, uid)
    placed = place_order(db, uid, key)
    refusal = place_order(db, uid, key)["error"]
    assert refusal["code"] == "CONFIRMATION_USED" and refusal["order_id"] == placed["order_id"]
    assert placed["restaurant_name"] in refusal["message"] and "₹343" in refusal["message"]
    assert "order_id" not in place_order(db, other, key)["error"]
    assert count_orders(db, uid) == 1


def test_a_used_first_yes_says_that_nothing_was_ordered(db, make_user):
    uid = make_user(budget=100).id
    key = preview_dosa(db, uid)
    assert place_order(db, uid, key)["status"] == "needs_second_confirmation"
    refusal = place_order(db, uid, key)["error"]
    assert refusal["code"] == "CONFIRMATION_USED" and "order_id" not in refusal
    assert "nothing was ordered" in refusal["message"].casefold()


@pytest.mark.parametrize("change", ["quantity", "clear", "rebuild", "price", "address"])
def test_stale_confirmation(db, make_user, change):
    user = make_user()
    key = preview_dosa(db, user.id)
    if change == "quantity":
        update_cart_item(db, user.id, "D0001", 2)
    elif change in ("clear", "rebuild"):
        clear_cart(db, user.id)
        if change == "rebuild":
            add_to_cart(db, user.id, "D0001")
    elif change == "price":
        db.get(Dish, "D0001").price += 1
    else:
        user.address_text = "New address"
    assert place_order(db, user.id, key)["error"]["code"] == "CART_CHANGED"
    assert count_orders(db, user.id) == 0


@pytest.mark.parametrize(
    "quantity, budget, expected_reason",
    [(6, 5000, "above ₹2,000"), (2, 500, "over budget"), (6, 500, "above ₹2,000 and over budget")],
)
def test_second_confirmation(db, make_user, quantity, budget, expected_reason):
    uid = make_user(budget=budget).id
    key = preview_dosa(db, uid, quantity)
    step = place_order(db, uid, key)
    assert step["status"] == "needs_second_confirmation" and step["reason"] == expected_reason
    second = step["second_confirmation_id"]
    assert second != key
    assert place_order(db, uid, key)["error"]["code"] == "CONFIRMATION_USED"
    assert count_orders(db, uid) == 0
    assert view_cart(db, uid)["total"] == 343 * quantity
    assert place_order(db, uid, second)["status"] == "PLACED"
    assert place_order(db, uid, second)["error"]["code"] == "CONFIRMATION_USED"
    assert count_orders(db, uid) == 1


def test_second_confirmation_cannot_extend_or_escape_the_preview(db, make_user, clock):
    uid, other = make_user().id, make_user().id
    key = preview_dosa(db, uid, 6)
    clock(4)
    second = place_order(db, uid, key)["second_confirmation_id"]
    assert place_order(db, other, second)["error"]["code"] == "CONFIRMATION_INVALID"
    update_cart_item(db, uid, "D0001", 7)
    assert place_order(db, uid, second)["error"]["code"] == "CART_CHANGED"
    clock(5)
    assert place_order(db, uid, second)["error"]["code"] == "CONFIRMATION_EXPIRED"
    assert count_orders(db, uid) == 0


@pytest.mark.parametrize(
    "change, code",
    [
        ("allergy", "ALLERGEN_CONFLICT"), ("diet", "DIET_CONFLICT"),
        ("closed", "RESTAURANT_CLOSED"), ("city", "OUT_OF_DELIVERY_AREA"),
    ],
)
def test_recheck_before_preview_and_both_placement_steps(db, make_user, change, code):
    user = make_user()
    uid = user.id
    add_to_cart(db, uid, "D0003", 6)
    first = preview_order(db, uid)["confirmation_id"]
    spare = preview_order(db, uid)["confirmation_id"]
    second = place_order(db, uid, first)["second_confirmation_id"]
    if change == "allergy":
        add_allergy(db, uid, "wheat")
    elif change == "diet":
        db.get(Dish, "D0003").jain_friendly = False
        user.diet = "jain"
    elif change == "closed":
        db.get(Restaurant, "R001").is_open = False
    else:
        user.city = "Delhi"
    assert preview_order(db, uid)["error"]["code"] == code
    assert place_order(db, uid, spare)["error"]["code"] == code
    assert place_order(db, uid, second)["error"]["code"] == code
    assert count_orders(db, uid) == 0


def test_budget_rechecked_at_placement(db, make_user):
    user = make_user(budget=1000)
    key = preview_dosa(db, user.id, 2)
    user.budget = 400
    assert place_order(db, user.id, key)["status"] == "needs_second_confirmation"
    assert count_orders(db, user.id) == 0


@pytest.mark.parametrize("speed", [1, 60])
def test_lifecycle_from_timestamps(db, make_user, clock, speed, monkeypatch):
    monkeypatch.setattr(config, "settings", config.Settings(sim_speed=speed))
    uid = make_user().id
    oid = place_order(db, uid, preview_dosa(db, uid))["order_id"]
    history = []
    for minute, status in [
        (0, "PLACED"), (1, "ACCEPTED"), (2, "PREPARING"),
        (10, "OUT_FOR_DELIVERY"), (40, "DELIVERED"),
    ]:
        clock(minute / speed)
        data = track_order(db, uid, oid)
        assert data["status"] == status
        assert data["eta_minutes"] == 40 and data["minutes_left"] == 40 - minute
        history.append({"status": status, "at": (T0 + timedelta(minutes=minute / speed)).isoformat()})
        assert data["history"] == history
        assert data["can_cancel"] == (minute < 2)
        if minute >= 2:
            error = cancel_order(db, uid, oid)["error"]
            assert error["code"] == "CANNOT_CANCEL" and status in error["message"]


@pytest.mark.parametrize("minutes", [0, 1, 1.999])
def test_cancellation_persists_and_freezes_history(db, make_user, clock, minutes):
    uid = make_user().id
    oid = place_order(db, uid, preview_dosa(db, uid))["order_id"]
    clock(minutes)
    result = cancel_order(db, uid, oid)
    assert result["status"] == "CANCELLED" and not result["can_cancel"]
    assert result["minutes_left"] == 0
    db.expire_all()
    clock(90)
    assert result == track_order(db, uid, oid)
    assert "PREPARING" not in [e["status"] for e in result["history"]]
    assert cancel_order(db, uid, oid)["error"]["code"] == "CANNOT_CANCEL"
    for status in ("PLACED", "CANCELLED"):
        assert db.get(OrderEvent, (uid, oid, status)) is not None


def test_fractional_event_times_and_clock_skew(db, make_user, clock, monkeypatch):
    monkeypatch.setattr(config, "settings", config.Settings(sim_speed=11))
    uid = make_user().id
    oid = place_order(db, uid, preview_dosa(db, uid))["order_id"]
    clock(40 / 11)
    result = track_order(db, uid, oid)
    assert result["status"] == "DELIVERED" and result["minutes_left"] == 0
    # A second host can read just before the placement timestamp.
    clock(-0.001)
    result = track_order(db, uid, oid)
    assert result["status"] == "PLACED" and result["minutes_left"] == 40


def test_enforced_hours_rechecked_when_restaurant_closes(db, make_user, clock, monkeypatch):
    monkeypatch.setattr(config, "settings", config.Settings(enforce_open_hours=True))
    uid = make_user().id
    clock(449)  # 22:59 IST
    key = preview_dosa(db, uid)
    clock(450)
    assert add_to_cart(db, uid, "D0001")["error"]["code"] == "RESTAURANT_CLOSED"
    assert preview_order(db, uid)["error"]["code"] == "RESTAURANT_CLOSED"
    assert place_order(db, uid, key)["error"]["code"] == "RESTAURANT_CLOSED"
    assert count_orders(db, uid) == 0


def test_exact_threshold_and_preview_reasons_agree_with_checkout(db, make_user):
    uid = make_user(budget=2000).id
    db.get(Dish, "D0001").price = 500
    add_to_cart(db, uid, "D0001", 4)
    preview = preview_order(db, uid)
    assert preview["total"] == 2000
    assert not preview["checks"]["above_2000"] and not preview["checks"]["over_budget"]
    assert place_order(db, uid, preview["confirmation_id"])["status"] == "PLACED"

    add_to_cart(db, uid, "D0001", 5)
    preview = preview_order(db, uid)
    assert preview["checks"]["above_2000"] and preview["checks"]["over_budget"]
    step = place_order(db, uid, preview["confirmation_id"])
    assert step["status"] == "needs_second_confirmation"
    assert step["reason"] in preview["message_for_user"]


def test_order_details_survive_cart_and_profile_changes(db, make_user):
    user = make_user(budget=2000)
    uid = user.id
    cart = add_to_cart(db, uid, "D0001", 2)
    assert cart["restaurant_name"] == "Chaat Hub 1"
    key = preview_order(db, uid)["confirmation_id"]
    order = place_order(db, uid, key)
    assert view_cart(db, uid)["restaurant_name"] is None
    user.address_text = "A different address"
    db.get(Dish, "D0001").price += 100
    for result in [order, track_order(db, uid, order["order_id"])]:
        assert result["restaurant_id"] == "R001" and result["restaurant_name"] == "Chaat Hub 1"
        assert result["items"] == cart["items"]
        assert result["deliver_to"] == "Bengaluru centre"


def test_a_fast_kitchen_still_leaves_two_minutes_to_cancel(db, make_user, monkeypatch):
    """Somebody who tries the live link has five minutes, and never saw an order leave the kitchen."""
    monkeypatch.setattr(config, "settings", config.Settings(kitchen_speed=12))
    start, passed = datetime(2026, 12, 26, 12, tzinfo=UTC), [0]
    monkeypatch.setattr(common, "now", lambda: start + timedelta(seconds=passed[0]))
    user = make_user(budget=1000)
    add_to_cart(db, user.id, "D0001")
    order = place_order(db, user.id, preview_order(db, user.id)["confirmation_id"])
    assert (order["eta_minutes"], order["demo_speed"]) == (40, 12)
    first, left = {}, 40
    for passed[0] in range(320):
        now = track_order(db, user.id, order["order_id"])
        first.setdefault(now["status"], passed[0])
        assert now["can_cancel"] == (passed[0] < 120) and now["minutes_left"] <= left
        left = now["minutes_left"]
        if (wait := seconds_to_next_stage(db, user.id, order["order_id"])) and passed[0] == 130:
            assert round(wait) == 30
    assert first == {"PLACED": 0, "ACCEPTED": 60, "PREPARING": 120, "OUT_FOR_DELIVERY": 160, "DELIVERED": 310} and left == 0
