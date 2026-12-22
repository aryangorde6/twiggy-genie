from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Dish, Restaurant
from app.services import common
from app.services.menu import dish_info, restaurant_info


def search_restaurants(
    db: Session,
    user_id: int,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_dish_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    include_closed: bool = False,
    limit: int = 10,
) -> dict:
    user = common.load_user(db, user_id)
    at = common.now()
    restaurants = select(Restaurant).where(func.lower(Restaurant.city) == user.city.lower())
    if cuisine:
        restaurants = restaurants.where(
            func.lower(Restaurant.cuisine).contains(cuisine.strip().lower(), autoescape=True)
        )
    if min_rating is not None:
        restaurants = restaurants.where(Restaurant.rating >= min_rating)

    candidates = {
        r.id: r for r in db.scalars(restaurants)
        if include_closed or not common.serviceability(user, r, at)
    }
    dishes = select(Dish).where(Dish.restaurant_id.in_(candidates.keys()))
    if veg_only:
        dishes = dishes.where(Dish.veg_type == "veg")
    if max_dish_price is not None:
        dishes = dishes.where(Dish.price <= max_dish_price)
    if min_spice is not None:
        dishes = dishes.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        dishes = dishes.where(Dish.spice_level <= max_spice)

    text = (query or "").strip().casefold()
    journeys = {rid: common.journey(user, r) for rid, r in candidates.items()}
    results = {}
    shown = set()
    # Fastest safe match supplies the restaurant ETA. Apply limit after safety checks.
    for dish in db.scalars(dishes.order_by(Dish.prep_minutes, Dish.price, Dish.id)):
        r = candidates[dish.restaurant_id]
        if text and not any(text in field.casefold() for field in (
            r.name, r.id, r.cuisine, dish.name, dish.id,
        )):
            continue
        distance, travel = journeys[r.id]
        if max_eta_minutes is not None and dish.prep_minutes + travel > max_eta_minutes:
            continue
        # Keep the three suggestions varied. The full menu retains every size
        # and id, and a query for a specific variant is matched before grouping.
        choice = (r.id, dish.name.partition(" (")[0].casefold())
        if choice in shown:
            continue
        info = dish_info(user, dish, travel)
        if not info["safe_for_you"]:
            continue
        if r.id not in results:
            results[r.id] = {
                **restaurant_info(r, distance, at),
                "eta_minutes": info["eta_minutes"],
                "matching_dishes": [],
            }
        matches = results[r.id]["matching_dishes"]
        if len(matches) < 3:
            matches.append(info)
            shown.add(choice)
    ranked = sorted(results.values(), key=lambda r: (-r["rating"], r["eta_minutes"], r["id"]))
    return {"restaurants": ranked[:max(0, limit)]}
