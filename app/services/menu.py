from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.guardrails import taking_orders, untrusted_description
from app.models import Dish, GroupFriend, Restaurant, User
from app.services import common


def restaurant_info(restaurant: Restaurant, distance: float, at: datetime) -> dict:
    """`is_open` is what an order would meet. Hours are left out unless they are enforced."""
    enforced = config.settings.enforce_open_hours
    return {
        "id": restaurant.id,
        "name": restaurant.name,
        "city": restaurant.city,
        "cuisine": restaurant.cuisine,
        "rating": restaurant.rating,
        "price_band": restaurant.price_band,
        "distance_km": round(distance, 2),
        "is_open": taking_orders(restaurant.is_open, restaurant.open_hours, at, enforced),
        "open_hours": restaurant.open_hours if enforced else None,
        **untrusted_description(restaurant.description),
    }


def dish_info(user: User | GroupFriend, dish: Dish, travel: int) -> dict:
    reasons = common.unsafe_reasons(user, dish)
    return {
        "id": dish.id,
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": list(dish.allergens),
        "price": dish.price,
        "rating": dish.rating,
        "prep_minutes": dish.prep_minutes,
        "eta_minutes": dish.prep_minutes + travel,
        "safe_for_you": not reasons,
        "unsafe_reasons": reasons,
    }


def get_menu(db: Session, user_id: int, restaurant_id: str) -> dict:
    user = common.load_user(db, user_id)
    restaurant_id = restaurant_id.strip().upper()
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        return common.error("NOT_FOUND", "No restaurant has this id. Take the id from a search.")

    distance, travel = common.journey(user, restaurant)
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id))
    menu = [dish_info(user, dish, travel) for dish in dishes]
    menu.sort(key=lambda dish: not dish["safe_for_you"])
    return {
        "delivers_to_you": restaurant.city.casefold() == user.city.casefold(),
        "restaurant": restaurant_info(restaurant, distance, common.now()),
        "dishes": menu,
    }
