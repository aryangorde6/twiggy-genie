from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import config
from app.geo import haversine_km, travel_minutes
from app.guardrails import allergen_conflicts, dish_safety, taking_orders
from app.models import Dish, Restaurant, User

MESSAGES = {
    "CART_EMPTY": "Your cart is empty.",
    "ALLERGEN_CONFLICT": "This dish contains one of your allergens.",
    "DIET_CONFLICT": "This dish does not match your diet.",
    "RESTAURANT_CLOSED": "This restaurant is closed.",
    "OUT_OF_DELIVERY_AREA": "This restaurant is outside your city.",
    "DIFFERENT_RESTAURANT": "Clear your cart before switching restaurants.",
    "NOT_FOUND": "The requested item was not found.",
    "QUANTITY_LIMIT": "Choose 1 to 20 of a dish, or update to 0 to remove it.",
    "CONFIRMATION_REQUIRED": "Preview your cart and confirm before ordering.",
    "CONFIRMATION_INVALID": "Invalid confirmation. Preview your cart again.",
    "CONFIRMATION_EXPIRED": "Confirmation expired. Preview your cart again.",
    "CONFIRMATION_USED": "This confirmation has already been used.",
    "CART_CHANGED": "Your cart or delivery details changed. Preview again.",
    "CANNOT_CANCEL": "This order can no longer be cancelled.",
}


def error(code: str, message: str | None = None) -> dict:
    return {"error": {"code": code, "message": message or MESSAGES[code]}}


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


def unsafe_reasons(user: User, dish: Dish) -> list[str]:
    return dish_safety(user.diet, user.allergens, dish.veg_type, dish.jain_friendly, dish.allergens, dish.name)


def refusal_message(user: User, dish: Dish, code: str) -> str:
    if code == "ALLERGEN_CONFLICT":
        conflicts = allergen_conflicts(user.allergens, dish.allergens, dish.name)
        return f"{dish.name} conflicts with your allergens: {', '.join(conflicts)}."
    return f"{dish.name} does not match your {user.diet} diet."


def journey(user: User, restaurant: Restaurant) -> tuple[float, int]:
    distance = haversine_km(restaurant.lat, restaurant.lng, user.lat, user.lng)
    return distance, travel_minutes(distance)
