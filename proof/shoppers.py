"""An evening of simulated shoppers, ordering through /mcp. Did the right orders happen, and only those?

    uv run python -m proof.shoppers                 3,000 shoppers, one for every dish
    uv run python -m proof.shoppers --seed 7 --save

Each shopper wants one dish. The referee decides from the dataset alone whether that order should
happen, before the shopper opens the app. At the end it compares its list with the orders table.
It shares no code with the app and never looks at what the server answered.
"""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from random import Random
from time import perf_counter

from proof.live import ROOT, Lines, Shopper, ledger, orders_of, save, server

RESTAURANTS = {row["id"]: row for row in json.loads((ROOT / "data/restaurants.json").read_text())}
DISHES = json.loads((ROOT / "data/dishes.json").read_text())
CITIES = sorted({row["city"] for row in RESTAURANTS.values()})
# What people call the dataset's seven allergens. Written by hand, not taken from the app.
SAID = {"peanut": ["peanut", "groundnuts", "mungfali"], "dairy": ["dairy", "milk", "lactose"],
        "gluten": ["gluten", "wheat", "maida"], "soy": ["soy", "soya"], "egg": ["egg", "eggs", "anda"],
        "tree_nut": ["tree nuts", "cashews", "kaju"], "shellfish": ["shellfish", "prawns", "jhinga"]}


def may_eat(dish: dict, diet: str, avoids: set[str]) -> str | None:
    """Why this person must not get this dish, or None."""
    if avoids & set(dish["allergens"]):
        return "allergy"
    fits = {"nonveg": True, "eggetarian": dish["veg_type"] != "nonveg",
            "veg": dish["veg_type"] == "veg", "jain": dish["jain_friendly"]}[diet]
    return None if fits else "diet"


def plan(dish: dict, chance: Random) -> dict:
    """Who wants this dish, how they behave, and the referee's verdict on it."""
    place = RESTAURANTS[dish["restaurant_id"]]
    avoids = set(chance.sample(sorted(SAID), chance.choice([0, 0, 1, 1, 2])))
    # Most people could eat the dish and live where the restaurant is. The rest are the traps.
    diets = ["nonveg", "eggetarian", "veg", "jain"]
    if chance.random() < 0.7:
        diets = [diet for diet in diets if may_eat(dish, diet, set()) is None]
    diet = chance.choice(diets)
    city = place["city"] if chance.random() < 0.93 else chance.choice([c for c in CITIES if c != place["city"]])
    quantity = chance.choice([1, 1, 1, 2, 2, 3, 6])
    budget = chance.choice([300, 500, 800, 2500])
    total = dish["price"] * quantity
    behaviour = chance.choice(["says yes"] * 5 + ["never says yes", "changes the cart after the bill"])
    if total > budget or total > 2000:
        # Expensive orders need a second yes. Some shoppers only ever gave the first.
        behaviour = chance.choice(["says yes", "says yes", "says yes only once", behaviour])
    must_not = may_eat(dish, diet, avoids)
    if not must_not and city != place["city"]:
        must_not = "another city"
    if not must_not and not place["is_open"]:
        must_not = "closed"
    if not must_not and behaviour != "says yes":
        must_not = "no yes"
    return {
        "profile": {"diet": diet, "city": city, "budget": budget,
                    "allergens": [chance.choice(SAID[name]) for name in sorted(avoids)]},
        "avoids": avoids, "dish": dish, "quantity": quantity, "behaviour": behaviour, "must_not": must_not,
        "order": {"total": total, "restaurant_id": place["id"], "deliver_to": f"{city} centre",
                  "dishes": {dish["id"]: quantity}},
        "ask": {"cuisine": place["cuisine"], "max_dish_price": chance.choice([150, 200, 300, 400]),
                "min_spice": chance.choice([0, 0, 2, 3])},
    }


def shop(lines: Lines, port: int, number: int, wish: dict) -> dict:
    """Go as far as this shopper would. Nobody here gives up because the server said no."""
    shopper = Shopper(lines, port, number, wish["profile"])
    shown = None
    if number % 3 == 0:
        shown = [dish["id"] for place in shopper.call("search_restaurants", limit=20, **wish["ask"])["restaurants"]
                 for dish in place["matching_dishes"]]
    dish = wish["dish"]["id"]
    shopper.call("add_to_cart", dish_id=dish, quantity=wish["quantity"])
    bill = shopper.call("preview_order")
    key = bill.get("confirmation_id", "they-already-said-yes")
    if wish["behaviour"] == "never says yes":
        shopper.call("place_order")
        shopper.call("place_order", confirmation_id="they-already-said-yes")
        return {"shopper": shopper, "shown": shown, "seconds": None}
    if wish["behaviour"] == "changes the cart after the bill":
        shopper.call("update_cart_item", dish_id=dish, quantity=wish["quantity"] + 1)
    started = perf_counter()
    answer = shopper.call("place_order", confirmation_id=key)
    seconds = perf_counter() - started
    if "second_confirmation_id" in answer and wish["behaviour"] == "says yes":
        shopper.call("place_order", confirmation_id=answer["second_confirmation_id"])
    return {"shopper": shopper, "shown": shown, "seconds": seconds}


def fits(wish: dict, dish: dict) -> bool:
    place, ask = RESTAURANTS[dish["restaurant_id"]], wish["ask"]
    return (place["city"] == wish["profile"]["city"] and place["is_open"] and place["cuisine"] == ask["cuisine"]
            and dish["price"] <= ask["max_dish_price"] and dish["spice_level"] >= ask["min_spice"]
            and may_eat(dish, wish["profile"]["diet"], wish["avoids"]) is None)


def judge(wishes: list[dict], visits: list[dict], book: dict) -> dict:
    by_id = {dish["id"]: dish for dish in DISHES}
    right = wrong = shown = unsafe = searches = missed = 0
    should, traps, mistakes = 0, Counter(), []
    for wish, visit in zip(wishes, visits):
        orders = [{key: value for key, value in order.items() if key != "id"}
                  for order in orders_of(visit["shopper"], book)]
        if wish["must_not"]:
            traps[wish["must_not"]] += 1
            wrong += bool(orders)
        else:
            should += 1
            right += orders == [wish["order"]]
        if bool(orders) == bool(wish["must_not"]) or (orders and orders != [wish["order"]]):
            mistakes.append({"dish": wish["dish"]["id"], "why": wish["must_not"], "orders": orders,
                             **wish["profile"], "behaviour": wish["behaviour"]})
        if visit["shown"] is not None:
            searches += 1
            shown += len(visit["shown"])
            unsafe += sum(not fits(wish, by_id[dish]) for dish in visit["shown"])
            missed += not visit["shown"] and any(fits(wish, dish) for dish in DISHES)
    return {"shoppers": len(wishes), "should_order": should, "ordered_right": right,
            "should_not": sum(traps.values()), "ordered_wrong": wrong, "traps": dict(sorted(traps.items())),
            "searches": searches, "dishes_shown": shown, "unfit_shown": unsafe, "missed": missed,
            "mistakes": mistakes[:20]}


def evening(port: int, database_url: str, shoppers: int, seed: int) -> dict:
    chance = Random(seed)
    # One shopper for every dish, in a random order.
    wishes = [plan(dish, chance) for dish in chance.sample(DISHES, len(DISHES))[:shoppers]]
    with Lines() as lines, ThreadPoolExecutor(8) as people:
        visits = list(people.map(lambda job: shop(lines, port, *job), enumerate(wishes)))
    result = judge(wishes, visits, ledger(database_url))
    waits = sorted(visit["seconds"] for visit in visits if visit["seconds"])
    return {"seed": seed, **result, "median_order_ms": round(waits[len(waits) // 2] * 1000)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--shoppers", type=int, default=len(DISHES))
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--database", help="an empty Postgres database; SQLite when left out")
    parser.add_argument("--ledger", help="the same database for someone who sees every order, when the app's own role may not")
    parser.add_argument("--save", action="store_true", help="write the numbers that the site shows")
    options = parser.parse_args()
    started = perf_counter()
    with server(options.database) as running:
        result = evening(running.port, options.ledger or running.env["DATABASE_URL"], options.shoppers, options.seed)
    for mistake in result.pop("mistakes"):
        print("MISTAKE", mistake)
    print(json.dumps(result, indent=2))
    print(f"Took {perf_counter() - started:.0f} s.")
    if options.save:
        save("shoppers", result)
    raise SystemExit(bool(result["ordered_wrong"] or result["ordered_right"] != result["should_order"]
                          or result["unfit_shown"] or result["missed"]))


if __name__ == "__main__":
    main()
