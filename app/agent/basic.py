"""Genie without the language model.

Used when the model is down or a daily cap is reached. It reads the user's own words with the same
search, guardrails and preview flow, so ordering still works from start to finish.
"""

import re

from app.agent import policy, prompts
from app.guardrails import words
from app.services import common
from app.services.phrases import parse
from app.services.search import undecided

_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ek": 1, "do": 2, "teen": 3}
_ORDINALS = {"first": 1, "1st": 1, "pehla": 1, "second": 2, "2nd": 2, "dusra": 2, "third": 3,
             "3rd": 3, "teesra": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}


def _amount(message: str) -> int:
    """The 10 in "order 10 paneer biryanis under 300", after the price is read out of it."""
    count = re.search(r"\b(\d{1,2}|" + "|".join(_NUMBERS) + r")\b", parse(message).rest)
    return 1 if not count else max(1, min(_NUMBERS.get(count[1]) or int(count[1]), 20))


def _picked(message: str, options: list[dict]) -> tuple[dict, int] | None:
    """"add 2", "the second one" or the name of a dish that was just listed."""
    text = " ".join(re.sub(r"[.,!]", " ", message.casefold()).split())
    position = next((n for word, n in _ORDINALS.items() if re.search(rf"\b{word}\b", text)), None)
    if position is None:
        match = re.fullmatch(r"(?:please )?(?:add|order|get|take|pick|option|number|no)?\s*"
                             r"(?:option |number |no )?(\d)(?: please| dedo| chahiye)?", text)
        match = match or re.search(r"\b(?:option|number) (\d)\b", text)
        position = int(match[1]) if match else None
    if position is not None:
        if not 1 <= position <= len(options):
            return None
        return options[position - 1], options[position - 1].get("quantity", 1)
    if not re.match(r"(?:please |i'll |i will |ok )?(?:add|order|get|take|have|dedo)\b", text):
        return None
    listed = [(option, set(words(option["name"]))) for option in options]
    said = set(words(text)) & set().union(*(names for _, names in listed))
    match = next((option for option, names in listed if said and said <= names), None)
    return (match, _amount(message)) if match else None


def _listing(options: list[dict]) -> str:
    return "\n".join(
        f"{n}. {o['name']}, ₹{o['price']}, {o['restaurant_name']}, {o['eta_minutes']} min."
        for n, o in enumerate(options, 1)
    )


def reply(genie, profile: dict):
    message, hindi = genie.turn.message, genie.hindi
    text = message.casefold()
    orders = profile["recent_orders"]
    if policy.wants_cancel(message) or policy.asks_status(message):
        if not orders:
            yield from genie.say("Koi order nahi mila." if hindi else "You have no orders yet.")
            return
        tool = "cancel_order" if policy.wants_cancel(message) else "track_order"
        result = yield from genie.tool(tool, order_id=orders[0]["order_id"])
        yield from genie.say(result["error"]["message"] if "error" in result
                             else policy.status_sentence(result, hindi))
        return
    options = next((m["details"]["options"] for m in reversed(genie.turn.history)
                    if m["details"].get("options")), [])
    if picked := _picked(message, options):
        dish, amount = picked
        added = yield from genie.tool("add_to_cart", dish_id=dish["id"], quantity=amount)
        if "error" in added:
            yield from genie.say(added["error"]["message"])
        else:
            yield from genie.show_preview((yield from genie.tool("preview_order")))
        return
    if (re.search(r"\b(?:empty|clear|khaali)\b.*\bcart\b|\bcart\b.*\b(?:khaali|clear)\b", text)
            and not re.search(r"\b(?:not|don't|don’t|dont|mat|is|why)\b", text)):
        yield from genie.tool("clear_cart")
        yield from genie.say("Cart ab khaali hai." if hindi else "Your cart is now empty.")
        return
    if policy.wants_bill(message) or re.search(r"\b(?:preview|check ?out|cart|place (?:the |my |an )?order|order (?:it|this|now))\b", text):
        yield from genie.show_preview((yield from genie.tool("preview_order")))
        return
    if undecided(message) and not genie.turn.asked:
        genie.asked = True
        yield from genie.say("Kya khana hai — kuch spicy, mild ya meetha?" if hindi else
                             "What are you in the mood for: something spicy, mild or sweet?")
        return
    result = yield from genie.tool("search_restaurants", query=message[:500], limit=5)
    if "error" in result:
        yield from genie.say(result["error"]["message"])
        return
    amount = _amount(message)
    found = [{**dish, "restaurant_name": venue["name"], "quantity": amount}
             for venue in result["restaurants"] for dish in venue["matching_dishes"][:1]][:3]
    if not found:
        yield from genie.no_match(result)
        return
    yield from genie.offer(found)
    meal = prompts.meal_at(common.now())
    lead = result["note"] or ("Yeh safe hain." if hindi else "These are safe for you.")
    if undecided(message):
        lead = f"{meal.capitalize()} ke liye yeh safe hain." if hindi else f"Safe picks for {meal}."
    ask = "Number bolein, jaise \"add 1\"." if hindi else 'Say a number, such as "add 1".'
    yield from genie.say(f"{lead}\n{_listing(found)}\n{ask}")
