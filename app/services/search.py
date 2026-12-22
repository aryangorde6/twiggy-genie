from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.guardrails import words
from app.models import Dish, Restaurant
from app.services import common
from app.services.menu import dish_info, restaurant_info


FILLERS = set("i me want would like to have get show find order please some something food a an the for".split())


def _matches(db, rows, restaurants, terms):
    direct, by_name = [], []
    for dish in rows:
        restaurant = restaurants[dish.restaurant_id]
        dish_words = {*words(dish.name), dish.id.casefold()}
        cuisine = set(words(restaurant.cuisine))
        if terms <= dish_words:
            direct.append((dish, "dish"))
        elif terms <= cuisine | dish_words:
            direct.append((dish, "cuisine"))
        elif terms <= {*words(restaurant.name), restaurant.id.casefold()}:
            by_name.append((dish, "restaurant_name"))
    if direct or not by_name:
        return direct
    # A food absent from this city is still a food. A venue with that word
    # in its name is only relevant for an actual venue query.
    if any(terms <= set(words(name)) for name in db.scalars(select(Restaurant.cuisine).distinct())):
        return []
    if any(terms <= set(words(name)) for name in db.scalars(select(Dish.name).distinct())):
        return []
    return by_name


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
    }
    dishes = select(Dish).where(Dish.restaurant_id.in_(candidates.keys()))
    tokens = set(words(query or ""))
    terms = tokens - FILLERS - {"veg", "vegetarian", "spicy"}
    if "spicy" in tokens:
        min_spice = max(3, min_spice or 0)
    if veg_only or tokens.intersection({"veg", "vegetarian"}):
        dishes = dishes.where(Dish.veg_type == "veg")
    if max_dish_price is not None:
        dishes = dishes.where(Dish.price <= max_dish_price)
    if min_spice is not None:
        dishes = dishes.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        dishes = dishes.where(Dish.spice_level <= max_spice)

    journeys = {rid: common.journey(user, r) for rid, r in candidates.items()}
    results = {}
    shown = set()
    excluded = {"ALLERGEN_CONFLICT": 0, "DIET_CONFLICT": 0, "RESTAURANT_CLOSED": 0}
    closed = {rid for rid, r in candidates.items() if common.serviceability(user, r, at)}
    # Fastest safe match supplies the restaurant ETA. Apply limit after safety checks.
    rows = db.scalars(dishes.order_by(Dish.prep_minutes, Dish.price, Dish.id))
    for dish, matched_on in _matches(db, rows, candidates, terms):
        r = candidates[dish.restaurant_id]
        distance, travel = journeys[r.id]
        if max_eta_minutes is not None and dish.prep_minutes + travel > max_eta_minutes:
            continue
        if not include_closed and r.id in closed:
            excluded["RESTAURANT_CLOSED"] += 1
            continue
        info = dish_info(user, dish, travel)
        if not info["safe_for_you"]:
            for code in info["unsafe_reasons"]:
                excluded[code] += 1
            continue
        # Keep the three suggestions varied. The full menu retains every size
        # and id, and a query for a specific variant is matched before grouping.
        choice = (r.id, dish.name.partition(" (")[0].casefold())
        if choice in shown:
            continue
        if r.id not in results:
            results[r.id] = {
                **restaurant_info(r, distance, at),
                "eta_minutes": info["eta_minutes"],
                "matched_on": matched_on,
                "matching_dishes": [],
            }
        matches = results[r.id]["matching_dishes"]
        if len(matches) < 3:
            matches.append(info)
            shown.add(choice)
    ranked = sorted(results.values(), key=lambda r: (-r["rating"], r["eta_minutes"], r["id"]))
    note = None
    if not ranked:
        reasons = []
        if excluded["ALLERGEN_CONFLICT"]:
            reasons.append("allergen conflicts")
        if excluded["DIET_CONFLICT"]:
            reasons.append("diet conflicts")
        if excluded["RESTAURANT_CLOSED"]:
            reasons.append("closed restaurants")
        note = f"No matching dishes in {user.city} with these filters."
        if reasons:
            note = f"No available matches in {user.city} due to " + ", ".join(reasons) + "."
    return {"restaurants": ranked[:max(0, limit)], "excluded": excluded, "note": note}
