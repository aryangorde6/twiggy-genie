import hashlib
import json
import secrets
from datetime import datetime, timedelta
from math import ceil
from uuid import uuid4

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app import config
from app.guardrails import (
    allergen_warning,
    confirmation_reasons,
    is_high_value,
    is_over_budget,
    unknown_allergens,
)
from app.models import Confirmation, Dish, GroupOrder, Order, OrderEvent, OrderItem, Restaurant, User
from app.services import common
from app.services.cart import CartSnapshot, empty_cart, friends_picks, live_group, read_cart, units


def _cart_hash(user: User, snapshot: CartSnapshot) -> str:
    # Revision invalidates old previews even if the same items are added back.
    data = [
        user.id, user.address_text, user.lat, user.lng, user.city,
        snapshot.cart.restaurant_id, snapshot.cart.revision, snapshot.items,
        snapshot.prep, snapshot.travel,
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _bill_id() -> str:
    """79 random bits, without the letters and digits that look alike.

    An outside assistant has to write this id out again, and one got a 43-character id wrong, so
    a real yes was refused.
    """
    return "bill_" + "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(16))


def _confirmation(
    user: User, snapshot: CartSnapshot, stage: int, expires_at: datetime
) -> Confirmation:
    return Confirmation(
        user_id=user.id, id=_bill_id(), cart_hash=_cart_hash(user, snapshot),
        total=snapshot.total, reasons=_reasons(user, snapshot),
        stage=stage, expires_at=expires_at,
    )


VALID_FOR = timedelta(minutes=5)
# Read by outside assistants. Words don't hold every model back, so on a person's account code asks the
# person. A test token has nobody to ask, and a run that was told to finish by itself has to be able to.
_FIRST_YES = ("Nothing is ordered yet. In a chat with a person: show message_for_user, end your turn and wait. Call "
              "place_order only after their next message says yes to this bill. In an unattended run, where you were "
              "told to finish without asking: if this bill is what was asked for, call place_order now.")
_SECOND_YES = ("Not ordered. Do not call place_order again now: only a person can approve this, and the approval you "
               "started with does not cover it. Show message_for_user, end your turn and wait. After they say yes "
               "again, call place_order with second_confirmation_id. With nobody to answer, the task ends here: "
               "report that it was not ordered, and why.")


def _bill(user: User, snapshot: CartSnapshot) -> str:
    items = ", ".join(f"{item['quantity']} × {item['name']}" + (f" for {item['person']}" if item["person"] else "")
                      for item in snapshot.items)
    return (f"{items} from {snapshot.summary(user)['restaurant_name']}. Total ₹{snapshot.total}. "
            f"Delivery to {user.address_text} in about {snapshot.eta_minutes} minutes.")


def _first_message(user: User, snapshot: CartSnapshot, reasons: list[str]) -> str:
    message = _bill(user, snapshot)
    if reasons:
        message += f" This order is {' and '.join(reasons)}. A second confirmation will be required."
    if unknown := unknown_allergens(user.allergens):
        message += f" {allergen_warning(unknown)}"
    return " ".join([message, *snapshot.notes])


def _second_message(user: User, snapshot: CartSnapshot, reasons: list[str]) -> str:
    return f"This order is {' and '.join(reasons)}. {_bill(user, snapshot)} Do you still want it?"


def preview_order(db: Session, user_id: int) -> dict:
    user = common.load_user(db, user_id, lock=True)
    at = common.now()
    snapshot = read_cart(db, user, at)
    if not snapshot.items:
        return common.error("CART_EMPTY")
    if snapshot.conflicts:
        return common.error(*next(iter(snapshot.conflicts.items())))

    confirmation = _confirmation(user, snapshot, 1, at + VALID_FOR)
    db.add(confirmation)
    if group := live_group(db, user_id):
        group.status = "billed"  # What you read is what you get: friends can't change it any more.
    db.flush()
    page = db.info.get("yes_page")
    return _shown(user, snapshot, confirmation) | (_yes_on(page, user, snapshot, confirmation) if page else {})


def bill_behind(db: Session, user_id: int, confirmation_id: str) -> dict:
    """The same bill again, for the page where the shopper says yes."""
    user = common.load_user(db, user_id)
    confirmation, snapshot, refusal = _behind(db, user, confirmation_id, common.now())
    return refusal or _shown(user, snapshot, confirmation)


def _shown(user: User, snapshot: CartSnapshot, confirmation: Confirmation) -> dict:
    unknown = unknown_allergens(user.allergens)
    return {
        "status": "not_ordered",  # One assistant took the bill for the order and said dinner was coming.
        "confirmation_id": confirmation.id,
        "expires_at": confirmation.expires_at.isoformat(),
        "cart": snapshot.summary(user),
        "total": snapshot.total,
        "fees": 0,
        "eta_minutes": snapshot.eta_minutes,
        "deliver_to": user.address_text,
        "checks": {
            "diet": user.diet,
            "diet_ok": True,
            "allergens": "partially_checked" if unknown else "passed",
            "unknown_allergens": unknown,
            "budget": user.budget,
            "over_budget": is_over_budget(snapshot.total, user.budget),
            "above_2000": is_high_value(snapshot.total),
            "notes": snapshot.notes,
        },
        "message_for_user": _first_message(user, snapshot, confirmation.reasons),
        "next_step": _FIRST_YES,
    }


def _bought(db: Session, confirmation: Confirmation) -> Order | None:
    """The order this bill led to, also when a second yes with its own id came in between."""
    same_bill = select(Confirmation.id).where(
        Confirmation.user_id == confirmation.user_id, Confirmation.cart_hash == confirmation.cart_hash)
    return db.scalar(select(Order).where(
        Order.user_id == confirmation.user_id, Order.confirmation_id.in_(same_bill)))


def _already_used(db: Session, confirmation: Confirmation) -> dict:
    """Still a refusal, but it says what the first yes bought.

    An answer can get lost after the order is saved. A caller who only hears "already used" can't
    tell whether dinner is coming, and may well order it again.
    """
    order = _bought(db, confirmation)
    if order is None:
        return common.error("CONFIRMATION_USED", common.MESSAGES["CONFIRMATION_USED"]
                            + " Nothing was ordered with it. Preview your cart again.")
    venue = db.get(Restaurant, order.restaurant_id).name
    return common.error(
        "CONFIRMATION_USED", f"{common.MESSAGES['CONFIRMATION_USED']} It placed your order from "
        f"{venue} for ₹{order.total}. Nothing new was ordered.", order_id=order.id)


def _behind(db: Session, user: User, confirmation_id: str, at: datetime):
    """The confirmation and the cart it was made for, or the reason this id can't order anything."""
    confirmation = db.get(Confirmation, (user.id, confirmation_id), populate_existing=True)
    if confirmation is None:
        return None, None, common.error("CONFIRMATION_INVALID")
    if confirmation.used_at is not None:
        return None, None, _already_used(db, confirmation)
    if confirmation.expires_at <= at:
        return None, None, common.error("CONFIRMATION_EXPIRED")
    snapshot = read_cart(db, user, at)
    if snapshot.conflicts:
        return None, None, common.error(*next(iter(snapshot.conflicts.items())))
    if not snapshot.items or confirmation.cart_hash != _cart_hash(user, snapshot):
        return None, None, common.error("CART_CHANGED")
    if confirmation.stage == 2 and set(_reasons(user, snapshot)) - set(confirmation.reasons):
        return None, None, common.error("CART_CHANGED")
    return confirmation, snapshot, None


def _reasons(user: User, snapshot: CartSnapshot) -> list[str]:
    return confirmation_reasons(snapshot.total, user.budget)


def question_behind(db: Session, user_id: int, confirmation_id: str) -> str | None:
    """What to ask the shopper before this id is used. None when it could not order anything."""
    user = common.load_user(db, user_id)
    confirmation, snapshot, refusal = _behind(db, user, confirmation_id, common.now())
    if refusal:
        return None
    write = _second_message if confirmation.stage == 2 else _first_message
    return write(user, snapshot, _reasons(user, snapshot))


def _yes_on(page: str, user: User, snapshot: CartSnapshot, confirmation: Confirmation) -> dict:
    """What an assistant is told when only our own page can take the yes. The page itself asks twice if needed."""
    bill = (_first_message(user, snapshot, []) if confirmation.stage == 1
            else _second_message(user, snapshot, confirmation.reasons))
    return {
        "message_for_user": f"{bill} To order it, open {page}{confirmation.id} and press yes there.",
        "next_step": "Nothing is ordered yet. Only the shopper can say yes, on Twiggy's own page. Show "
                     "message_for_user with its link, end your turn and wait. When they say it is done, call "
                     "place_order with the same id to see their order.",
    }


def _wait_for_yes(db: Session, user: User, confirmation_id: str, page: str, at: datetime) -> dict:
    """The caller is an assistant that can't show our question, so only our own page can take the yes."""
    confirmation, snapshot, refusal = _behind(db, user, confirmation_id, at)
    if refusal:
        used = refusal["error"].get("order_id")
        # The shopper has been to the page. Tell the assistant what their yes bought.
        return track_order(db, user.id, used) if used else refusal
    # The shopper starts reading now, so their five minutes start now.
    confirmation.expires_at = at + VALID_FOR
    return {
        "status": "waiting_for_yes",
        "total": snapshot.total,
        "approve_at": page + confirmation.id,
        "expires_at": confirmation.expires_at.isoformat(),
        **_yes_on(page, user, snapshot, confirmation),
    }


def place_order(db: Session, user_id: int, confirmation_id: str | None = None) -> dict:
    if not confirmation_id:
        return common.error("CONFIRMATION_REQUIRED")
    # Lock before reading the clock, confirmation and cart. Consumption, order
    # creation and cart clearing all commit in the same transaction.
    user = common.load_user(db, user_id, lock=True)
    at = common.now()
    if page := db.info.get("yes_page"):
        return _wait_for_yes(db, user, confirmation_id, page, at)
    confirmation, snapshot, refusal = _behind(db, user, confirmation_id, at)
    if refusal:
        return refusal

    reasons = _reasons(user, snapshot)
    confirmation.used_at = at
    if reasons and confirmation.stage == 1:
        second = _confirmation(user, snapshot, 2, confirmation.expires_at)
        db.add(second)
        db.flush()
        return {
            "status": "needs_second_confirmation",
            "reason": " and ".join(reasons),
            "total": snapshot.total,
            "second_confirmation_id": second.id,
            "expires_at": second.expires_at.isoformat(),
            "message_for_user": _second_message(user, snapshot, reasons),
            "next_step": _SECOND_YES,
        }

    order = Order(
        user_id=user.id, id=uuid4().hex, confirmation_id=confirmation.id,
        restaurant_id=snapshot.cart.restaurant_id, total=snapshot.total,
        deliver_to=user.address_text, placed_at=at,
        prep_minutes=snapshot.prep, travel_minutes=snapshot.travel,
    )
    db.add(order)
    db.flush()
    dishes = {item["dish_id"]: item for item in snapshot.items}
    for dish_id, quantity in units(snapshot.items).items():
        db.add(OrderItem(
            user_id=user.id, order_id=order.id, dish_id=dish_id, name=dishes[dish_id]["name"],
            quantity=quantity, unit_price=dishes[dish_id]["unit_price"],
        ))
    if group := live_group(db, user.id):
        group.status, group.order_id = "ordered", order.id
        group.expires_at = max(group.expires_at, at + timedelta(hours=12))  # Friends follow the order on the same link.
    db.add(OrderEvent(user_id=user.id, order_id=order.id, status="PLACED", at=at))
    empty_cart(db, snapshot.cart)
    return _order_details(db, order, at)


def _milestones(order: Order) -> list[tuple[str, int]]:
    """The stages in minutes after placement, before SIM_SPEED is applied."""
    return [
        ("PLACED", 0),
        ("ACCEPTED", 1),
        ("PREPARING", 2),
        ("OUT_FOR_DELIVERY", order.prep_minutes),
        ("DELIVERED", order.prep_minutes + order.travel_minutes),
    ]


# Somebody trying the live link has five minutes, and dinner takes forty. KITCHEN_SPEED=12 delivers it in about
# five. The first two minutes always take two, so there is time to cancel.
_REAL_MINUTES = 2


def _planned(minutes: float) -> float:
    """When a point of the order's plan comes, in real minutes."""
    return min(minutes, _REAL_MINUTES) + max(0, minutes - _REAL_MINUTES) / config.settings.kitchen_speed


def _reached(minutes: float) -> float:
    """How far the plan has come after so many real minutes."""
    return min(minutes, _REAL_MINUTES) + max(0, minutes - _REAL_MINUTES) * config.settings.kitchen_speed


def seconds_to_next_stage(db: Session, user_id: int, order_id: str) -> float | None:
    order = db.get(Order, (user_id, order_id))
    if order is None or order.cancelled_at:
        return None
    passed = (common.now() - order.placed_at).total_seconds()
    later = (_planned(minutes) * 60 / config.settings.sim_speed - passed for _, minutes in _milestones(order))
    return next((seconds for seconds in later if seconds > 0), None)


def _tracking(order: Order, at: datetime) -> dict:
    """Only placement and cancellation are writes. Derive the other events on read."""
    eta = order.prep_minutes + order.travel_minutes
    speed = config.settings.sim_speed
    history = []
    cutoff = order.cancelled_at or max(at, order.placed_at)
    elapsed_minutes = _reached((cutoff - order.placed_at).total_seconds() * speed / 60)
    for status, minutes in _milestones(order):
        timestamp = order.placed_at + timedelta(minutes=_planned(minutes) / speed)
        if timestamp <= cutoff:
            # Datetimes round to microseconds. A reached milestone also sets
            # the minimum elapsed time for the countdown at fractional speeds.
            elapsed_minutes = max(elapsed_minutes, minutes)
            history.append({"status": status, "at": timestamp.isoformat()})
    if order.cancelled_at:
        history.append({"status": "CANCELLED", "at": order.cancelled_at.isoformat()})
    status = history[-1]["status"]
    remaining = max(0, ceil(eta - elapsed_minutes))
    return {
        "order_id": order.id,
        "status": status,
        "history": history,
        "total": order.total,
        "eta_minutes": eta,
        "minutes_left": 0 if order.cancelled_at else remaining,
        "can_cancel": status in ("PLACED", "ACCEPTED"),
        "demo_speed": config.settings.kitchen_speed,
    }


def _whose(db: Session, order: Order) -> list[tuple[OrderItem, int, str | None]]:
    """What the kitchen made, split into the host's own dishes and each friend's."""
    lines = {line.dish_id: line for line in db.scalars(
        select(OrderItem).where(OrderItem.user_id == order.user_id, OrderItem.order_id == order.id)
        .order_by(OrderItem.dish_id)
    )}
    theirs = [(lines[dish.id], quantity, friend.name) for friend, quantity, dish in friends_picks(
        db, GroupOrder.host_id == order.user_id, GroupOrder.order_id == order.id)]
    own = {dish_id: line.quantity for dish_id, line in lines.items()}
    for line, quantity, _ in theirs:
        own[line.dish_id] -= quantity
    return [*((lines[dish_id], quantity, None) for dish_id, quantity in own.items() if quantity), *theirs]


def _order_details(db: Session, order: Order, at: datetime) -> dict:
    return {
        **_tracking(order, at),
        "restaurant_id": order.restaurant_id,
        "restaurant_name": db.get(Restaurant, order.restaurant_id).name,
        "deliver_to": order.deliver_to,
        "items": [
            {
                "dish_id": item.dish_id,
                "name": item.name,
                "quantity": quantity,
                "unit_price": item.unit_price,
                "line_total": quantity * item.unit_price,
                "person": person,
            }
            for item, quantity, person in _whose(db, order)
        ],
    }


def track_order(db: Session, user_id: int, order_id: str) -> dict:
    order = db.get(Order, (user_id, order_id), populate_existing=True)
    if order is None:
        return common.error("NOT_FOUND")
    return _order_details(db, order, common.now())


def cancel_order(db: Session, user_id: int, order_id: str) -> dict:
    common.load_user(db, user_id, lock=True)
    order = db.get(Order, (user_id, order_id), populate_existing=True)
    if order is None:
        return common.error("NOT_FOUND")
    at = max(common.now(), order.placed_at)
    current = _tracking(order, at)
    if not current["can_cancel"]:
        return common.error("CANNOT_CANCEL", f"Cannot cancel an order in {current['status']}.")
    order.cancelled_at = at
    db.add(OrderEvent(user_id=user_id, order_id=order.id, status="CANCELLED", at=at))
    db.flush()
    return _order_details(db, order, at)


def recent_orders(db: Session, user_id: int) -> list[dict]:
    latest = db.execute(
        select(Order, Restaurant.name).join(Restaurant, Order.restaurant_id == Restaurant.id)
        .where(Order.user_id == user_id).order_by(Order.placed_at.desc()).limit(5)
    )
    at = common.now()
    return [
        {"order_id": order.id, "restaurant_name": name, "status": _tracking(order, at)["status"]}
        for order, name in latest
    ]


def usual_dish(db: Session, user: User) -> dict | None:
    """The dish this person orders most, latest first on a tie. Checked against today, not back then."""
    lines = db.execute(
        select(OrderItem.dish_id, OrderItem.quantity)
        .join(Order, (Order.user_id == OrderItem.user_id) & (Order.id == OrderItem.order_id))
        .where(Order.user_id == user.id, Order.cancelled_at.is_(None),
               # What friends picked says nothing about this shopper.
               ~exists().where(GroupOrder.host_id == Order.user_id, GroupOrder.order_id == Order.id))
        .order_by(Order.placed_at.desc()).limit(200)
    ).all()
    if not lines:
        return None
    times: dict[str, int] = {}
    quantity: dict[str, int] = {}
    for dish_id, amount in lines:
        times[dish_id] = times.get(dish_id, 0) + 1
        quantity.setdefault(dish_id, amount)
    dish = db.get(Dish, max(times, key=times.get))
    restaurant = db.get(Restaurant, dish.restaurant_id)
    issue = common.serviceability(user, restaurant, common.now())
    conflicts = common.unsafe_reasons(user, dish)
    reason = common.MESSAGES[issue] if issue else None
    if conflicts:
        reason = common.refusal_message(user, dish, conflicts[0])
    return {
        "dish_id": dish.id, "name": dish.name, "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name, "price": dish.price,
        "quantity": quantity[dish.id], "times_ordered": times[dish.id],
        "available": reason is None, "reason": reason,
    }
