"""Kill the server while people are ordering. Does every yes still buy exactly one dinner?

    uv run python -m proof.crash                    120 shoppers, killed three times
    uv run python -m proof.crash --save

Everyone has a bill and says yes. A third of them lose their signal while they wait for the answer.
Meanwhile the server is killed without warning and started again. Anyone who hears nothing sends
the same yes again, as an assistant would. Then the orders table is counted.
"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from random import Random
from threading import Lock
from time import perf_counter, sleep

from proof.live import LOST, Lines, Server, Shopper, ledger, orders_of, save, server

DISH = "D0005"
PROFILE = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}
RETRY_SECONDS = 0.1
GIVE_UP_SECONDS = 60


class Evening:
    def __init__(self, running: Server, kills: int, shoppers: int):
        self.running, self.said_yes, self.killed = running, 0, 0
        # Spread over the evening, so that each time people are in the middle of ordering.
        self.kill_at = {shoppers * n // (kills + 1) for n in range(1, kills + 1)}
        self.lock = Lock()

    def count_a_yes(self) -> bool:
        with self.lock:
            self.said_yes += 1
            return self.said_yes in self.kill_at

    def cut_the_power(self) -> None:
        self.running.kill()
        self.killed += 1
        self.running.start()

    def order(self, shopper: Shopper, key: str, signal_lasts: float | None) -> dict:
        """Say yes until an answer arrives. Always the same yes."""
        started, silences = perf_counter(), 0
        power_cut = self.count_a_yes()
        with ThreadPoolExecutor(1) as elsewhere:
            if power_cut:
                elsewhere.submit(self.cut_the_power)
            while perf_counter() - started < GIVE_UP_SECONDS:
                try:
                    answer = shopper.call("place_order", confirmation_id=key,
                                          signal_lasts=None if silences else signal_lasts)
                except LOST:
                    silences += 1
                    sleep(RETRY_SECONDS)
                    continue
                error = answer.get("error", {})
                return {"order": answer.get("order_id") or error.get("order_id"), "silences": silences,
                        "told_later": "order_id" in error, "seconds": perf_counter() - started}
        return {"order": None, "silences": silences, "told_later": False, "seconds": GIVE_UP_SECONDS}


def run(running: Server, shoppers: int, kills: int, orders_in: str | None = None) -> dict:
    chance = Random(1)

    def sit_down(number: int) -> tuple[Shopper, str]:
        shopper = Shopper(lines, running.port, number, PROFILE)
        shopper.call("add_to_cart", dish_id=DISH)
        return shopper, shopper.call("preview_order")["confirmation_id"]

    with Lines() as lines, ThreadPoolExecutor(8) as people:
        bills = list(people.map(sit_down, range(shoppers)))
        evening = Evening(running, kills, shoppers)
        jobs = [(shopper, key, chance.uniform(0, 0.2) if chance.random() < 1 / 3 else None)
                for shopper, key in bills]
        answers = list(people.map(lambda job: evening.order(*job), jobs))

    book = ledger(orders_in or running.env["DATABASE_URL"])
    orders = [orders_of(shopper, book) for shopper, _ in bills]
    return {
        "shoppers": shoppers, "kills": evening.killed,
        "one_order": sum(len(found) == 1 for found in orders),
        "no_order": sum(not found for found in orders),
        "two_orders": sum(len(found) > 1 for found in orders),
        "heard_nothing_at_first": sum(answer["silences"] > 0 for answer in answers),
        # Their order was already saved when the answer got lost. The retry told them so.
        "told_by_the_retry": sum(answer["told_later"] for answer in answers),
        "left_guessing": sum(answer["order"] not in {order["id"] for order in found}
                             for answer, found in zip(answers, orders)),
        "longest_wait_seconds": round(max(answer["seconds"] for answer in answers), 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--shoppers", type=int, default=120)
    parser.add_argument("--kills", type=int, default=3)
    parser.add_argument("--database", help="an empty Postgres database; SQLite when left out")
    parser.add_argument("--ledger", help="the same database for someone who sees every order, when the app's own role may not")
    parser.add_argument("--save", action="store_true", help="write the numbers that the site shows")
    options = parser.parse_args()
    with server(options.database) as running:
        result = run(running, options.shoppers, options.kills, options.ledger)
    print(json.dumps(result, indent=2))
    if options.save:
        save("crash", result)
    raise SystemExit(result["one_order"] != options.shoppers or result["left_guessing"] > 0)


if __name__ == "__main__":
    main()
