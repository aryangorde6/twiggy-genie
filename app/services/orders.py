import hashlib
import json
import secrets
from datetime import datetime, timedelta
from math import ceil
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.guardrails import (
    allergen_warning,
    confirmation_reasons,
    is_high_value,
    is_over_budget,
    unknown_allergens,
)
from app.models import Confirmation, Order, OrderEvent, OrderItem, Restaurant, User
from app.services import common
from app.services.cart import CartSnapshot, empty_cart, read_cart


def _cart_hash(user: User, snapshot: CartSnapshot) -> str:
    # Revision invalidates old previews even if the same items are added back.
    data = [
        user.id, user.address_text, user.lat, user.lng, user.city,
        snapshot.cart.restaurant_id, snapshot.cart.revision, snapshot.items,
        snapshot.prep, snapshot.travel,
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _confirmation(
    user: User, snapshot: CartSnapshot, stage: int, expires_at: datetime
) -> Confirmation:
    return Confirmation(
        user_id=user.id, id=secrets.token_urlsafe(32), cart_hash=_cart_hash(user, snapshot),
        total=snapshot.total, reasons=confirmation_reasons(snapshot.total, user.budget),
        stage=stage, expires_at=expires_at,
    )


def preview_order(db: Session, user_id: int) -> dict:
    user = common.load_user(db, user_id, lock=True)
    at = common.now()
    snapshot = read_cart(db, user, at)
    if not snapshot.items:
        return common.error("CART_EMPTY")
    if snapshot.conflicts:
        return common.error(*next(iter(snapshot.conflicts.items())))

    confirmation = _confirmation(user, snapshot, 1, at + timedelta(minutes=5))
    db.add(confirmation)
    db.flush()
    cart = snapshot.summary(user)
    items = ", ".join(f"{item['quantity']} × {item['name']}" for item in snapshot.items)
    message = (
        f"{items}. Total ₹{snapshot.total}. Delivery to {user.address_text} "
        f"in about {snapshot.eta_minutes} minutes."
    )
    if confirmation.reasons:
        message += " This order is " + " and ".join(confirmation.reasons) + "."
        message += " A second confirmation will be required."
    unknown = unknown_allergens(user.allergens)
    if unknown:
        message += " " + allergen_warning(unknown)
    return {
        "confirmation_id": confirmation.id,
        "expires_at": confirmation.expires_at.isoformat(),
        "cart": cart,
        "total": snapshot.total,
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
        },
        "message_for_user": message,
    }


def place_order(db: Session, user_id: int, confirmation_id: str | None = None) -> dict:
    if not confirmation_id:
        return common.error("CONFIRMATION_REQUIRED")
    # Lock before reading the clock, confirmation and cart. Consumption, order
    # creation and cart clearing all commit in the same transaction.
    user = common.load_user(db, user_id, lock=True)
    at = common.now()
    confirmation = db.get(Confirmation, (user_id, confirmation_id), populate_existing=True)
    if confirmation is None:
        return common.error("CONFIRMATION_INVALID")
    if confirmation.used_at is not None:
        return common.error("CONFIRMATION_USED")
    if confirmation.expires_at <= at:
        return common.error("CONFIRMATION_EXPIRED")

    snapshot = read_cart(db, user, at)
    if snapshot.conflicts:
        return common.error(*next(iter(snapshot.conflicts.items())))
    if not snapshot.items or confirmation.cart_hash != _cart_hash(user, snapshot):
        return common.error("CART_CHANGED")

    reasons = confirmation_reasons(snapshot.total, user.budget)
    if confirmation.stage == 2 and set(reasons) - set(confirmation.reasons):
        return common.error("CART_CHANGED")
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
        }

    order = Order(
        user_id=user.id, id=uuid4().hex, restaurant_id=snapshot.cart.restaurant_id,
        total=snapshot.total, deliver_to=user.address_text, placed_at=at,
        prep_minutes=snapshot.prep, travel_minutes=snapshot.travel,
    )
    db.add(order)
    db.flush()
    for item in snapshot.items:
        db.add(OrderItem(
            user_id=user.id, order_id=order.id, dish_id=item["dish_id"], name=item["name"],
            quantity=item["quantity"], unit_price=item["unit_price"],
        ))
    db.add(OrderEvent(user_id=user.id, order_id=order.id, status="PLACED", at=at))
    empty_cart(db, snapshot.cart)
    return _order_details(db, order, at)


def _tracking(order: Order, at: datetime) -> dict:
    """Only placement and cancellation are writes. Derive the other events on read."""
    eta = order.prep_minutes + order.travel_minutes
    speed = config.settings.sim_speed
    milestones = [
        ("PLACED", 0),
        ("ACCEPTED", 1),
        ("PREPARING", 2),
        ("OUT_FOR_DELIVERY", order.prep_minutes),
        ("DELIVERED", eta),
    ]
    history = []
    cutoff = order.cancelled_at or max(at, order.placed_at)
    elapsed_minutes = (cutoff - order.placed_at).total_seconds() * speed / 60
    for status, minutes in milestones:
        timestamp = order.placed_at + timedelta(minutes=minutes / speed)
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
    }


def _order_details(db: Session, order: Order, at: datetime) -> dict:
    lines = db.scalars(
        select(OrderItem).where(OrderItem.user_id == order.user_id, OrderItem.order_id == order.id)
        .order_by(OrderItem.dish_id)
    )
    return {
        **_tracking(order, at),
        "restaurant_id": order.restaurant_id,
        "restaurant_name": db.get(Restaurant, order.restaurant_id).name,
        "deliver_to": order.deliver_to,
        "items": [
            {
                "dish_id": item.dish_id,
                "name": item.name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "line_total": item.quantity * item.unit_price,
            }
            for item in lines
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
