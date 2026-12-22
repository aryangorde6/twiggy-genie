import re
from difflib import get_close_matches

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.guardrails import allergen_conflicts, words
from app.models import Dish, Restaurant
from app.services import common
from app.services.menu import dish_info, restaurant_info

FILLERS = set("""
    i me want would like to have get show find order please some something food a an the for
    under below above over within at most than up around budget rs rupee inr cost price cheap
    one two three four five six seven eight nine ten people person pax serving portion
    breakfast lunch dinner meal snack brunch tonight today now and with from restaurant
""".split())
_MODIFIERS = {"veg", "vegetarian", "nonveg", "jain", "mild", "spicy"}


def _correct(terms: set[str], vocabulary: set[str]) -> set[str]:
    result = set()
    for word in terms:
        if len(word) >= 4 and word.isalpha() and word not in vocabulary:
            match = get_close_matches(word, vocabulary, n=1, cutoff=0.8)
            if match:
                word = match[0]
        result.add(word)
    return result


def _parse(query: str):
    text = re.sub(r"\bnon[\s_-]*veg(?:etarian)?\b", "nonveg", query.casefold())
    text = re.sub(r"\b(?:less|not)[\s_-]+spicy\b", "mild", text)
    terms, excluded = set(), set()
    negative = False
    for word in words(text):
        if word in {"no", "without"}:
            negative = True
        elif word == "with":
            negative = False
        elif word not in FILLERS and not word.isdigit():
            if negative:
                excluded.add(word)
            else:
                terms.add(word)
    return terms - _MODIFIERS, terms & _MODIFIERS, excluded


def _matches(rows, restaurants, terms, omitted, named):
    """Prefer food matches, then a venue name, then the most matching food words."""
    direct, venues = [], []
    best = -1
    for dish in rows:
        restaurant = restaurants[dish.restaurant_id]
        dish_words = {*words(dish.name), dish.id.casefold()}
        cuisine = set(words(restaurant.cuisine))
        if omitted and (omitted & (dish_words | cuisine) or
                        allergen_conflicts(omitted, dish.allergens, dish.name)):
            continue
        if named or terms <= {*words(restaurant.name), restaurant.id.casefold()}:
            venues.append((dish, "restaurant_name"))
        score = len(terms & (dish_words | cuisine))
        if terms and not score:
            continue
        if score > best:
            best = score
            direct.clear()
        if score == best:
            direct.append((dish, "dish" if terms <= dish_words else "cuisine"))
    if named or (venues and best < len(terms)):
        return venues, False
    return direct, bool(direct) and best < len(terms)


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
    query = (query or "").strip()
    terms, modifiers, omitted = _parse(query)
    # Numbered venues are literal lookups. Never substitute a similar name.
    named = bool(re.search(r"\b[a-z]+\s+(?:house|express|hub|junction|corner|co|darbar|"
                           r"kitchen|point|cafe)\s+\d+\b", query, re.I))
    restaurants = select(Restaurant).where(func.lower(Restaurant.city) == user.city.lower())
    if min_rating is not None:
        restaurants = restaurants.where(Restaurant.rating >= min_rating)
    candidates = {r.id: r for r in db.scalars(restaurants)}
    cuisines = set(db.scalars(select(Restaurant.cuisine).distinct()))
    cuisine_words = {w for name in cuisines for w in words(name)}
    if cuisine:
        requested = _correct(set(words(cuisine)) - FILLERS, cuisine_words)
        candidates = {
            rid: r for rid, r in candidates.items()
            if requested and requested <= set(words(r.cuisine))
        }
    if named:
        candidates = {rid: r for rid, r in candidates.items() if set(words(query)) <= set(words(r.name))}
    dishes = select(Dish).where(Dish.restaurant_id.in_(candidates.keys()))
    if "mild" in modifiers:
        max_spice = min(2, max_spice if max_spice is not None else 2)
    elif "spicy" in modifiers:
        min_spice = max(3, min_spice or 0)
    if "jain" in modifiers:
        dishes = dishes.where(Dish.jain_friendly.is_(True))
    if "nonveg" in modifiers:
        dishes = dishes.where(Dish.veg_type == "nonveg")
    if veg_only or modifiers.intersection({"veg", "vegetarian"}):
        dishes = dishes.where(Dish.veg_type == "veg")
    if max_dish_price is not None:
        dishes = dishes.where(Dish.price <= max_dish_price)
    if min_spice is not None:
        dishes = dishes.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        dishes = dishes.where(Dish.spice_level <= max_spice)

    rows = list(db.scalars(dishes.order_by(Dish.prep_minutes, Dish.price, Dish.id)))
    vocabulary = cuisine_words | {w for dish in rows for w in words(dish.name)}
    terms = _correct(terms, vocabulary)
    matches, partial = _matches(rows, candidates, terms, omitted, named)
    # Do not substitute a namesake restaurant for a food absent in this city.
    if matches and not named and matches[0][1] == "restaurant_name":
        if terms <= cuisine_words or any(
            terms <= set(words(name)) for name in db.scalars(select(Dish.name).distinct())
        ):
            matches = []

    journeys = {rid: common.journey(user, r) for rid, r in candidates.items()}
    results = {}
    shown = set()
    excluded = {"ALLERGEN_CONFLICT": 0, "DIET_CONFLICT": 0, "RESTAURANT_CLOSED": 0}
    closed = {rid for rid, r in candidates.items() if common.serviceability(user, r, at)}
    for dish, matched_on in matches:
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
        choice = (r.id, dish.name.partition(" (")[0].casefold())
        if choice in shown:
            continue
        if r.id not in results:
            results[r.id] = {
                **restaurant_info(r, distance, at),
                "eta_minutes": info["eta_minutes"],
                "matched_on": "cuisine" if cuisine and not terms else matched_on,
                "matching_dishes": [],
            }
        suggestions = results[r.id]["matching_dishes"]
        if len(suggestions) < 3:
            suggestions.append(info)
            shown.add(choice)
    ranked = sorted(results.values(), key=lambda r: (-r["rating"], r["eta_minutes"], r["id"]))
    note = "These are the closest matches. No dish matched every word." if partial else None
    if not ranked:
        reasons = []
        if excluded["ALLERGEN_CONFLICT"]:
            reasons.append("allergen conflicts")
        if excluded["DIET_CONFLICT"]:
            reasons.append("diet conflicts")
        if excluded["RESTAURANT_CLOSED"]:
            reasons.append("closed restaurants")
        note = f"No matching dishes in {user.city} with these filters."
        if named and not candidates:
            note = f"Restaurant {query} was not found in {user.city}."
        elif reasons:
            note = f"No available matches in {user.city} due to " + ", ".join(reasons) + "."
    return {"restaurants": ranked[:max(0, limit)], "excluded": excluded, "note": note}
