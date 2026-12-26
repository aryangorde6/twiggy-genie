import traceback
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session, object_session

from app import config
from app.geo import haversine_km, travel_minutes
from app.guardrails import allergen_conflicts, avoided, dish_safety, taking_orders
from app.models import Dish, GroupFriend, Restaurant, User

MESSAGES = {
    "CART_EMPTY": "Your cart is empty.",
    "ALLERGEN_CONFLICT": "This dish contains one of your allergens.",
    "DIET_CONFLICT": "This dish does not match your diet.",
    "AVOIDED_IN_CHAT": "You asked to leave this food out of the chat.",
    "RESTAURANT_CLOSED": "This restaurant is closed.",
    "OUT_OF_DELIVERY_AREA": "This restaurant is outside your city.",
    "DIFFERENT_RESTAURANT": "Clear your cart before switching restaurants.",
    "NOT_FOUND": "The requested item was not found.",
    "QUANTITY_LIMIT": "Choose 1 to 20 of a dish, or update to 0 to remove it.",
    "CONFIRMATION_REQUIRED": "Preview your cart and confirm before ordering.",
    "CONFIRMATION_INVALID": "No bill has this id. Copy the id of the last preview exactly, or preview your cart again.",
    "CONFIRMATION_EXPIRED": "Confirmation expired. Preview your cart again.",
    "CONFIRMATION_USED": "This confirmation has already been used.",
    "DECLINED": "The shopper did not say yes. Nothing was ordered.",
    "CART_CHANGED": "Your cart or delivery details changed. Preview again.",
    "CANNOT_CANCEL": "This order can no longer be cancelled.",
    "GROUP_CLOSED": "This group order takes no more changes.",
    "OVER_LIMIT": "This goes over the limit for each friend.",
    "RATE_LIMITED": "Too many searches. Try again in a minute.",
}


def error(code: str, message: str | None = None, **details: str) -> dict:
    return {"error": {"code": code, "message": message or MESSAGES[code], **details}}


def place_of(exc: Exception) -> str:
    """The line of ours that failed, for the log. It says nothing about the shopper."""
    frames = traceback.extract_tb(exc.__traceback__)
    last = ([frame for frame in frames if "/app/" in frame.filename] or frames)[-1]
    return f"{Path(last.filename).name}:{last.lineno}"


def now() -> datetime:
    return datetime.now(UTC)


def load_user(db: Session, user_id: int, *, lock: bool = False) -> User:
    """Serialize writes for a user even when their cart doesn't exist yet."""
    query = select(User).where(User.id == user_id)
    if lock:
        if db.get_bind().dialect.name == "sqlite":
            # SQLite ignores FOR UPDATE. Acquire the writer lock before reading.
            db.execute(
                update(User).where(User.id == user_id).values(id=User.id)
                .execution_options(synchronize_session=False)
            )
        else:
            query = query.with_for_update()
    return db.scalars(query.execution_options(populate_existing=True)).one()


def serviceability(user: User, restaurant: Restaurant, at: datetime) -> str | None:
    if restaurant.city.casefold() != user.city.casefold():
        return "OUT_OF_DELIVERY_AREA"
    if not taking_orders(
        restaurant.is_open, restaurant.open_hours, at, config.settings.enforce_open_hours
    ):
        return "RESTAURANT_CLOSED"
    return None


def chat_exclusions(db: Session | None) -> frozenset[str]:
    """Foods left out of the current chat. Set per call by call_tool and never stored on the user."""
    return db.info.get("exclusions", frozenset()) if db else frozenset()


def rule_conflicts(person: User | GroupFriend, dish: Dish) -> list[str]:
    """What this person's own diet and allergies say about a dish."""
    return dish_safety(
        person.diet, person.allergens, dish.veg_type, dish.jain_friendly, dish.allergens, dish.name,
    )


# What a saved diet already rules out, so a chat need not repeat it.
COVERED = {"veg": {"meat", "egg"}, "eggetarian": {"meat"}, "jain": {"meat", "egg", "non-Jain food"}}


def unsafe_reasons(user: User | GroupFriend, dish: Dish) -> list[str]:
    reasons = rule_conflicts(user, dish)
    if avoided(chat_exclusions(object_session(user)), dish.tags, dish.name):
        reasons.append("AVOIDED_IN_CHAT")
    return reasons


def refusal_message(user: User | GroupFriend, dish: Dish, code: str) -> str:
    if code == "ALLERGEN_CONFLICT":
        conflicts = allergen_conflicts(user.allergens, dish.allergens, dish.name)
        return f"{dish.name} conflicts with your allergens: {', '.join(conflicts)}."
    if code == "AVOIDED_IN_CHAT":
        foods = avoided(chat_exclusions(object_session(user)), dish.tags, dish.name)
        names = " and ".join(food.replace("_", " ") for food in foods)
        return (f"{dish.name} has {names}, which you asked to leave out of this chat. "
                f'Say "{names} is fine" to allow it again.')
    return f"{dish.name} does not match your {user.diet} diet."


def journey(user: User, restaurant: Restaurant) -> tuple[float, int]:
    distance = haversine_km(restaurant.lat, restaurant.lng, user.lat, user.lng)
    return distance, travel_minutes(distance)
