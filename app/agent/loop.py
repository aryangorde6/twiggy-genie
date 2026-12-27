"""Server-owned chat turns. Only the shared registry can change commerce state."""

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import replace
from time import monotonic, perf_counter

from sqlalchemy import select

from app.agent import basic, policy, preferences, prompts, store
from app.agent.llm import APP_STEP, Model, ModelUnavailable, Reply
from app.agent.shortcuts import Shortcuts, base
from app.config import Settings
from app.guardrails import normalize_allergens
from app.models import Dish, Restaurant
from app.rows import act_for
from app.services import common
from app.services.phrases import parse
from app.services.search import dishes_by_id, names_food
from app.tools import TOOLS, call_tool

MAX_CALLS = 12
# Stop asking the model well before the 90-second chat lease runs out.
TURN_SECONDS = 55
# After this long the model is told to answer with what it has.
PATIENCE_SECONDS = 15
# Enough for "is it spicy?" and "which is fastest?" on the next turn.
_REMEMBERED = ("id", "name", "price", "spice_level", "eta_minutes", "allergens")
_CART_TOOLS = {"view_cart", "add_to_cart", "update_cart_item", "clear_cart"}


class CallLimit(Exception):
    pass


def event(kind: str, **data) -> dict:
    return {"event": kind, "data": data}


def _on_its_way(profile: dict) -> list[dict]:
    return [order for order in profile["recent_orders"] if order["status"] not in ("DELIVERED", "CANCELLED")]


def _tool_in_text(reply: Reply, attempt: int) -> Reply:
    """A model sometimes writes the call for a list or a cart as its answer. Read it as the call it is."""
    text = reply.text.strip()
    if reply.tool or not text.startswith("{"):
        return reply
    try:
        arguments = json.loads(text)
    except ValueError:
        arguments = {}
    name = "show_dishes" if "dish_ids" in arguments else "change_cart" if "dishes" in arguments else ""
    # Nobody should be shown braces. Without a readable call this counts as no answer at all.
    return replace(reply, text="", tool=name, arguments=arguments if name else {}, call_id=f"{APP_STEP}-{attempt}")


# A line that starts like "1. Rava Upma", "2) Idli Sambar" or "- Jeera Rice". "2 × Jeera Rice" is a cart.
_LISTED = re.compile(r"^[ \t*]*(?:\d{1,2}[.)]|[-•])[ \t*]+(?!\d+ ?[×x] )(\S.*)$", re.M)


def _dish_on(line: str, dishes: Iterable[dict]) -> dict | None:
    """The dish a typed line is about. Many share a name, so its price, its size and its place decide."""
    said = line.casefold()

    def fits(dish: dict) -> tuple:
        name, _, size = dish["name"].casefold().partition(" (")
        return (len(name), bool(re.search(rf"(?<!\d){dish['price']}(?!\d)", said)),
                f"({size}" in said if size else "(" not in said, (dish["restaurant_name"] or "").casefold() in said)

    return max((dish for dish in dishes if base(dish["name"]) in said), default=None, key=fits)


class Genie(Shortcuts):
    """One instance per turn. No mutable conversation state shared between requests."""

    def __init__(self, sessions, model: Model, settings: Settings, turn: store.Turn, rules: str):
        self.sessions, self.model, self.settings = sessions, model, settings
        self.turn, self.rules = turn, rules
        self.calls = self.attempts = self.input_tokens = self.output_tokens = 0
        self.deadline = monotonic() + TURN_SECONDS
        self.finished = False
        self.pending = None
        self.asked = False
        self.changed = False
        self.text = ""
        self.details = {}
        self.known = {}
        self.notice = ""
        self.declared = preferences.mentions_allergies(turn.message)
        self.left_out = set(turn.exclusions)
        self.hindi = policy.hinglish(
            turn.typed, (message["text"] for message in reversed(turn.history) if message["role"] == "user"))

    def say(self, text: str):
        # The page shows text as it is, so bold marks would show as stars.
        self.text = self.notice + policy.clean(text).replace("**", "")
        yield event("text", text=self.text)

    def offer(self, dishes: list[dict]):
        """Show a list and remember it, so "the second one" still works on the next turn."""
        self.details["options"] = [
            {key: dish[key] for key in (*_REMEMBERED, "restaurant_name", "quantity") if key in dish}
            for dish in dishes
        ]
        yield event("dishes", dishes=policy.clean(dishes))

    def _show(self, args: dict, profile: dict):
        """The model chooses which dishes. Their order, names, prices and minutes come from here."""
        ids = args.get("dish_ids")
        wanted = dict.fromkeys(str(key) for key in ids) if isinstance(ids, list) else {}
        self._recall(wanted.keys() & self._mentioned())
        dishes = [self.known[key] for key in wanted if key in self.known][:3]
        if not dishes:
            return False
        limit = parse(self.turn.message).max_price
        dearer = bool(limit) and all(dish["price"] > limit for dish in dishes)
        if limit and not dearer:
            dishes = [dish for dish in dishes if dish["price"] <= limit]
        amount = args.get("quantity")
        amount = max(1, min(amount, 20)) if isinstance(amount, int) else 1
        if amount == 1:  # The model leaves it out at times.
            amount = self._portions()
        message = self._honest(str(args.get("message", ""))[:600].strip(), profile)
        if message is None:
            yield from self._correct_status(profile)
            return True
        if dearer:
            # A model listed ₹270 dishes for "under 100" and praised them for being cheap.
            over = f"Yeh ₹{limit} se zyada ke hain." if self.hindi else f"These cost more than ₹{limit}."
            message = f"{over} {message}"
        yield from self.offer([{**dish, "quantity": amount} for dish in dishes])
        yield from self.say(f"{message}\n{basic._listing(dishes)}".strip())
        return True

    def _mentioned(self) -> set[str]:
        """Dishes this chat has already found, so "the last two again" needs no new search."""
        found = set()
        for message in self.turn.history:
            details = message["details"] or {}
            found |= {dish["id"] for dish in details.get("options", [])}
            found |= {dish["id"] for venue in details.get("matches", []) for dish in venue["dishes"]}
        return found

    def _recall(self, ids: set[str]) -> None:
        """Bring dishes from earlier in the chat back, checked again."""
        if earlier := ids - self.known.keys():
            with self.sessions() as db:
                act_for(db, self.turn.user_id)
                db.info["exclusions"] = frozenset(self.left_out)
                self.known |= {dish["id"]: dish for dish in dishes_by_id(db, self.turn.user_id, earlier)}

    def _typed_list(self, reply: Reply) -> Reply:
        """A model sometimes types the numbered list itself. Read it as the show_dishes call it should have been.

        As plain text nobody remembered it, and "the second one" took a dish from the list before.
        """
        lines = [] if reply.tool or self.changed else _LISTED.findall(reply.text)
        if lines:
            self._recall(self._mentioned())
        found = [dish["id"] for line in lines if (dish := _dish_on(line, self.known.values()))]
        if not found:
            return reply
        return replace(reply, text="", tool="show_dishes", arguments={
            "dish_ids": found, "message": " ".join(_LISTED.sub("", reply.text).split())}, call_id=f"{APP_STEP}-{self.attempts}")

    def _portions(self) -> int:
        """How many they asked for, also while Genie still had nothing to show for "biryani for two"."""
        if said := policy.portions(self.turn.message):
            return said
        for message in reversed(self.turn.history):
            if (message["details"] or {}).keys() & {"options", "preview", "order_status"}:
                break  # That request got its answer. A new one starts from one portion.
            if message["role"] == "user" and (said := policy.portions(message["text"])):
                return said
        return 1

    def _names(self) -> set[str]:
        """What the dishes found so far are called, without their size."""
        found = {dish["name"] for dish in self.known.values()}
        for message in self.turn.history:
            details = message["details"] or {}
            found |= {dish["name"] for dish in details.get("options", [])}
            found |= {dish["name"] for venue in details.get("matches", []) for dish in venue["dishes"]}
        return {name.partition(" (")[0] for name in found | {item["name"] for item in self._cart()["items"]}}

    def _change_cart(self, args: dict):
        """The model says how many of each dish the cart should hold. The server gets it there, step by step.

        Returns None when the shopper has an answer, or what went wrong for the model to explain.
        """
        rows = args.get("dishes")
        wanted = {str(row["dish_id"]).strip().upper(): row["quantity"]
                  for row in (rows if isinstance(rows, list) else [])
                  if isinstance(row, dict) and "dish_id" in row and type(row.get("quantity")) is int}
        if not wanted:
            return common.error("INVALID_INPUT", "dishes: expected a list of dish_id and quantity.")
        cart = self._cart()
        if list(wanted.values()) == [1] and not cart["items"]:
            wanted = dict.fromkeys(wanted, self._portions())
        have = {item["dish_id"]: item["quantity"] for item in cart["items"] if not item["person"]}
        leaving = [key for key, quantity in wanted.items() if quantity == 0 and key in have]
        coming = [key for key, quantity in wanted.items() if quantity and quantity != have.get(key)]
        # Taking everything out first makes room for another kitchen. Otherwise a failed swap must not lose a dish.
        order = leaving + coming if len(leaving) == len(cart["items"]) else coming + leaving
        failed = {}
        for key in order:
            name = "update_cart_item" if key in have else "add_to_cart"
            result = yield from self.tool(name, dish_id=key, quantity=wanted[key])
            if "error" not in result:
                self.changed = bool(result["items"])
            elif result["error"]["code"] == "DIFFERENT_RESTAURANT" and not self.changed:
                yield from self._ask_to_replace(self._dishes({key: wanted[key] for key in coming}))
                return None
            else:
                failed[key] = result["error"]
                if key in coming and leaving:
                    break
        if failed:
            return {"not_done": failed, "cart": self._cart()}
        if not self._cart()["items"]:
            yield from self.say("Cart ab khaali hai." if self.hindi else "Your cart is now empty.")
            return None
        lead = policy.beside_the_bill(str(args.get("message", ""))[:300])
        yield from self.show_preview((yield from self.tool("preview_order")), lead=f"{lead} " if lead else "")
        return None

    def _read(self, name: str, **args) -> dict:
        """Look something up for the rules and the prompt. Not a step the model took."""
        return call_tool(self.sessions, self.turn.user_id, name, args)

    def _cart(self) -> dict:
        return self._read("view_cart")

    def _dishes(self, wanted: dict[str, int]) -> list[dict]:
        with self.sessions() as db:
            found = db.execute(select(Dish, Restaurant.name).join(Restaurant).where(Dish.id.in_(list(wanted)))).all()
        return [{"id": dish.id, "name": dish.name, "restaurant_name": venue, "quantity": wanted[dish.id]}
                for dish, venue in found]

    def _found(self, venue: dict, dishes: list[dict]) -> None:
        for dish in dishes:
            if dish["safe_for_you"]:
                self.known[dish["id"]] = {"restaurant_name": venue.get("name"), **dish}

    def _reserve(self):
        if monotonic() > self.deadline:
            raise ModelUnavailable("This turn ran out of time.")
        personal = [(f"user:{self.turn.user_id}", self.settings.daily_model_calls_per_user)]
        if self.turn.visitor:
            # Making more accounts does not make more calls.
            personal.append((f"address:{self.turn.visitor}", self.settings.daily_model_calls_per_address))
        store.reserve_call(self.sessions, self.settings.daily_model_call_limit, *personal)
        self.attempts += 1

    def _run(self, name: str, args: dict) -> dict:
        """Three requests need more than the model's word. Everything else goes to the registry."""
        if name == "place_order":
            # A model tool request can never satisfy this gate. On an affirmative
            # turn the server handles placement as its first and only decision.
            if not (self.calls == 1 and self.turn.previous_preview
                    and policy.is_yes(self.turn.message)):
                return common.error("CONFIRMATION_REQUIRED")
            args = {"confirmation_id": self.turn.previous_preview}
        if name == "cancel_order" and not policy.wants_cancel(self.turn.message):
            return common.error("CANCELLATION_REQUIRED", 'To cancel your order, say "cancel my order".')
        if name == "add_allergy":
            names = set(normalize_allergens([str(args.get("allergen", ""))[:40]]))
            if not names or not names <= set(self.declared):
                # The model may make this chat stricter. Only the user's words change the profile.
                self.left_out |= names
                return {"left_out_of_this_chat": sorted(self.left_out), "saved_to_profile": False}
        return call_tool(self.sessions, self.turn.user_id, name, args,
                         exclusions=frozenset(self.left_out))

    def tool(self, name: str, /, **args):
        if self.calls >= MAX_CALLS:
            raise CallLimit
        self.calls += 1
        label = TOOLS[name].title if name in TOOLS else "Unknown tool"
        yield event("tool_call", name=name, label=label, arguments=policy.clean(args))
        start = perf_counter()
        result = self._run(name, args)
        ms = round((perf_counter() - start) * 1000, 2)
        public = policy.clean(result)
        if name == "place_order" and result.get("status") == "PLACED":
            # Kept before anything is sent, so a dropped connection can't hide that dinner is on its way.
            self.details["order_status"] = public
        yield event("tool_result", name=name, result=public, milliseconds=ms)
        if "error" in result:
            yield event("guardrail", **public["error"])
        if policy.flagged(result):
            yield event("guardrail", code="UNTRUSTED_DESCRIPTION",
                        message="Instructions in restaurant text were withheld.")
        if name == "search_restaurants" and "error" not in result:
            for venue in result["restaurants"]:
                self._found(venue, venue["matching_dishes"] if venue["is_open"] else [])
            self._found({}, result["alternatives"])
        if name == "get_menu" and result.get("delivers_to_you") and result["restaurant"]["is_open"]:
            self._found(result["restaurant"], result["dishes"])
        if name == "search_restaurants" and result.get("restaurants"):
            # Keep references for "the first one" across turns and instances.
            # Avoid replaying whole menus or restaurant descriptions.
            self.details["matches"] = [
                {"restaurant_id": r["id"], "name": r["name"], "dishes": [
                    {key: dish[key] for key in _REMEMBERED} for dish in r["matching_dishes"]
                ]}
                for r in result["restaurants"]
            ]
        if name in _CART_TOOLS and "error" not in result:
            yield event("cart", **public)
        if name in {"track_order", "cancel_order"} and "order_id" in result:
            self.details["order_status"] = public
            yield event("order_status", **public)
        return result

    def show_preview(self, result: dict, lead: str = ""):
        if "error" in result:
            yield from self.say(result["error"]["message"])
            return
        second = "second_confirmation_id" in result
        data = policy.clean(result)
        if second:
            reason = result["reason"]
            data["message_for_user"] = (
                f"₹{result['total']} ka order hai ({reason}). Dobara haan bolkar confirm karein."
                if self.hindi else
                f"The ₹{result['total']} order is {reason}. Say yes again to confirm."
            )
            yield event("guardrail", code="SECOND_CONFIRMATION_REQUIRED", message=reason)
        else:
            yield event("cart", **data["cart"])
            if self.hindi:
                items = ", ".join(f"{i['quantity']} × {i['name']}" + (f" ({i['person']})" if i["person"] else "")
                                  for i in data["cart"]["items"])
                data["message_for_user"] = (
                    f"{items} ka total ₹{data['total']} hai. {data['deliver_to']} par delivery "
                    f"lagbhag {data['eta_minutes']} minute mein hogi."
                )
                if data["cart"]["warnings"]:
                    data["message_for_user"] += " Dhyaan dein: " + ", ".join(data["cart"]["warnings"]) + "."
        yield event("preview", **data)
        message = lead + data["message_for_user"]
        if not second:
            message += " Confirm karne ke liye haan bolein." if self.hindi else " Say yes to confirm."
        yield from self.say(message)
        self.details["preview"] = data
        self.pending = result["second_confirmation_id" if second else "confirmation_id"]

    def _approve(self):
        result = yield from self.tool("place_order")
        if result.get("status") == "PLACED":
            self.details["order_status"] = policy.clean(result)
            yield event("order_status", **self.details["order_status"])
            yield from self.tool("view_cart")
        elif result.get("error", {}).get("code") in {"CONFIRMATION_EXPIRED", "CART_CHANGED"}:
            # Nothing was ordered. Show what a yes would buy now and ask again.
            yield from self.show_preview((yield from self.tool("preview_order")),
                                         lead=result["error"]["message"] + " ")
        else:
            yield from self.show_preview(result)

    def no_match(self, result: dict, profile: dict):
        """Say why nothing fits and offer the closest safe dishes. The facts come from the search."""
        excluded, reason = result["excluded"], result["note"]
        diet, allergens = profile["diet"], ", ".join(profile["allergens"]).replace("_", " ")
        if self.hindi:
            labels = {"ALLERGEN_CONFLICT": "mein aapka allergen hai", "DIET_CONFLICT": "aapki diet ke bahar",
                      "RESTAURANT_CLOSED": "band restaurant ki"}
            left_out = ", ".join(f"{count} {labels[code]}" for code, count in excluded.items() if count)
            reason = "Yeh abhi nahi mila." + (f" Dishes jo hata di: {left_out}." if left_out else "")
        elif excluded["ALLERGEN_CONFLICT"] or excluded["DIET_CONFLICT"]:
            labels = {"ALLERGEN_CONFLICT": f"with your allergens ({allergens})",
                      "DIET_CONFLICT": f"outside your {diet} diet",
                      "RESTAURANT_CLOSED": "at closed restaurants"}
            left_out = ", ".join(f"{count} {labels[code]}" for code, count in excluded.items() if count)
            reason = f"I can't offer you that one. Dishes left out: {left_out}."
        dishes = result["alternatives"]
        if not dishes:
            none = "Koi safe option nahi mila." if self.hindi else "No safe alternative fits these limits."
            yield from self.say(f"{reason} {none}")
            return
        yield from self.offer([{**dish, "quantity": self._portions()} for dish in dishes])
        label = "Paas ke safe option" if self.hindi else "Closest safe options"
        yield from self.say(f"{reason} {label}:\n{basic._listing(dishes)}")

    def _suggest_meal(self, profile: dict):
        """A second question in a row becomes a suggestion for this time of day."""
        meal = prompts.meal_at(common.now())
        favourite = {"breakfast": "dosa", "lunch": "rice", "evening snack": "chaat",
                     "dinner": "dal", "late-night snack": "soup"}[meal]
        result = {"restaurants": []}
        for query in (favourite, None):
            if not result.get("restaurants") and self.calls < MAX_CALLS:
                result = yield from self.tool("search_restaurants", query=query, limit=20,
                                              max_dish_price=profile["budget"])
        lead = f"{meal.capitalize()} ke liye" if self.hindi else f"For {meal} in India."
        if not result.get("restaurants"):
            yield from self.say(f"{lead} " + ("Koi safe option nahi mila." if self.hindi else
                                              "No safe dish fits your budget right now."))
            return
        venue = min(result["restaurants"], key=lambda r: r["distance_km"])
        dish = venue["matching_dishes"][0]
        yield from self.offer([{**dish, "restaurant_name": venue["name"]}])
        label = "Paas ka safe option" if self.hindi else "Closest safe option"
        yield from self.say(f"{lead} {label}: {dish['name']} ({venue['name']}, ₹{dish['price']}).")

    def _wants_bill(self) -> bool:
        """Asked for by name, or with a yes that answers no question and no list from Genie."""
        if policy.wants_bill(self.turn.message):
            return True
        last = self.turn.history[-1] if self.turn.history else {"text": "", "details": None}
        return (policy.is_yes(self.turn.message) and "?" not in last["text"]
                and not (last["details"] or {}).get("options"))

    def _just_ordered(self) -> bool:
        """One more yes after the order went in. It buys nothing, so say how the order is doing."""
        last = self.turn.history[-1] if self.turn.history else {}
        return bool((last.get("details") or {}).get("order_status")
                    and (policy.is_yes(self.turn.message) or policy.is_weak_yes(self.turn.message)))

    def _bill(self, lead: str = ""):
        """Show what a yes would buy, if there is anything in the cart."""
        cart = yield from self.tool("view_cart")
        if not cart.get("items"):
            return False
        yield from self.show_preview((yield from self.tool("preview_order")), lead=f"{lead} " if lead else "")
        return True

    def _honest(self, text: str, profile: dict) -> str | None:
        """The text without any claim that an order was placed. None when only the database can answer.

        Someone with dinner on its way may hear about it beside the next answer, so the rest is kept.
        """
        if not policy.claims_placement(text):
            return text
        return (policy.without_claims(text) or None) if _on_its_way(profile) else None

    def _correct_status(self, profile: dict):
        """The model claimed an order without one. Answer from the database instead."""
        yield event("guardrail", code="UNVERIFIED_STATUS",
                    message="Only the ordering service can confirm an order.")
        on_its_way = _on_its_way(profile)
        if policy.asks_status(self.turn.message) and profile["recent_orders"]:
            if (yield from self._status_of(profile["recent_orders"][0])):
                return
        if (yield from self._bill()):
            return
        # "Your order is already placed" may well be true. Saying "nothing is ordered" could cost a second dinner.
        if on_its_way and (yield from self._status_of(on_its_way[0])):
            return
        yield from self.say("Abhi koi order nahi hua hai. Dish batao, pehle preview dikhaunga."
                            if self.hindi else
                            "Nothing has been ordered. Name a dish and I'll show you a preview first.")

    def _status_of(self, order: dict):
        tracked = yield from self.tool("track_order", order_id=order["order_id"])
        if "status" not in tracked:
            return False
        yield from self.say(policy.status_sentence(tracked, self.hindi))
        return True

    def _speak(self, text: str, profile: dict):
        text = self._honest(text, profile)
        if text is None:
            yield from self._correct_status(profile)
            return
        # The model asked for a yes in its own words, or misled them about ordering. Show a bill instead.
        about_ordering = policy.asks_for_yes(text) or policy.misleads_about_ordering(text)
        lead = policy.beside_the_bill(text) if about_ordering else None
        if lead is not None and self.calls + 2 <= MAX_CALLS and (yield from self._bill(lead)):
            return
        if "?" in text:
            text, question = policy.one_question(text)
            offer = bool(self.details.get("matches")) and re.search(
                r"\b(shall i|should i|would you like|add|order it|kar du|karun)\b", question, re.I,
            )
            if self.turn.asked and not offer:
                if answer := " ".join(text.replace(question, " ").split()):
                    yield from self.say(answer)
                else:
                    yield from self._suggest_meal(profile)
                return
            self.asked = not offer
        yield from self.say(text)

    def _answer(self):
        if self.turn.previous_preview:
            if policy.is_yes(self.turn.message):
                yield from self._approve()
                return
            if policy.is_weak_yes(self.turn.message) or policy.is_unsure(self.turn.message):
                lead = "Pakka karne ke liye: " if self.hindi else "Just to be sure. "
                yield from self.show_preview((yield from self.tool("preview_order")), lead=lead)
                return
            if policy.is_no(self.turn.message) or policy.cancels_the_bill(self.turn.message):
                yield from self._decline()
                return
        elif policy.is_no(self.turn.message) and self.turn.history and "declined" in (self.turn.history[-1]["details"] or {}):
            yield from self._decline()  # The same no twice. "Cancel it" is not about an older order.
            return
        if (yield from self._replace()):
            return

        profile = yield from self.tool("get_my_profile")
        new = [a for a in self.declared if a not in profile.get("allergens", ())]
        for allergen in new:
            if "error" not in profile:
                profile = yield from self.tool("add_allergy", allergen=allergen)
        if "error" in profile:
            yield from self.say(profile["error"]["message"])
            return
        if new:
            names = " and ".join(name.replace("_", " ") for name in new)
            self.notice = (
                f"{names} allergy profile mein save kar li. Profile page se hata sakte hain. "
                if self.hindi else
                f"I saved {names} to your allergies. You can remove it on the profile page. ")
        if (yield from self._edit()):
            return
        if (yield from self._empty()):
            return
        if (yield from self._usual(profile)):
            return
        if (yield from self._with_friends()):
            return
        again = "Ek baar bill dekh lein." if self.hindi else "Here is the bill again, so your yes is for exactly this."
        if self._wants_bill() and (yield from self._bill(again if policy.is_yes(self.turn.message) else "")):
            return
        if self._just_ordered() and (yield from self._status_of(profile["recent_orders"][0])):
            return
        if (yield from self._pick()):
            return
        try:
            yield from self._converse(profile)
        except (store.DailyLimit, ModelUnavailable) as exc:
            code, why = "MODEL_UNAVAILABLE", "The chat model is not answering."
            if isinstance(exc, store.DailyLimit):
                code = "USER_DAILY_LIMIT" if exc.personal else "DAILY_LIMIT"
                why = (f"{'Your' if exc.personal else 'The shared'} chat model limit for today is "
                       "used up until midnight IST.")
            yield event("error", code=code, message=f"{why} Genie is in basic mode. You can still order.")
            if self.changed:
                yield from self.show_preview((yield from self.tool("preview_order")))
            else:
                yield from basic.reply(self, profile)

    def _first_search(self) -> Reply | None:
        """A chat that opens by naming food gets its search at once, in the shopper's own words.

        Only the opening message: later a new search could replace the list "the first one" is about.
        """
        message = self.turn.message
        if self.turn.history or policy.asks_status(message) or policy.wants_cancel(message):
            return None
        with self.sessions() as db:
            if not names_food(db, message):
                return None
        return Reply(tool="search_restaurants", arguments={"query": message[:500], "limit": 5},
                     call_id=APP_STEP)

    def _converse(self, profile: dict):
        messages = prompts.conversation(self.turn, self._cart())
        planned = self._first_search()
        found = reminded = False
        first_miss = None
        while self.calls < MAX_CALLS:
            if planned:
                reply, planned = planned, None
            else:
                system = prompts.system_prompt(
                    common.now(), profile, self.rules, self.turn.asked, self.left_out)
                if monotonic() > self.deadline - TURN_SECONDS + PATIENCE_SECONDS:
                    system += "\nYou have looked long enough. Answer now with what you have found."
                reply = self.model.generate(system, messages, prompts.declarations(), self._reserve)
                self.input_tokens += reply.input_tokens
                self.output_tokens += reply.output_tokens
            reply = self._typed_list(_tool_in_text(reply, self.attempts))
            if not reply.tool:
                if self.changed:
                    lead = policy.beside_the_bill(reply.text)
                    yield from self.show_preview((yield from self.tool("preview_order")),
                                                 lead=f"{lead} " if lead else "")
                elif not reminded and policy.shows_nothing(reply.text, self._names()):
                    reminded = True
                    messages += [{"role": "assistant", "text": reply.text}, {"role": "user", "text": (
                        "App note, not a request: no list was shown with that. Call show_dishes with the ids, "
                        "or name the dish.")}]
                    continue
                elif reply.text.strip():
                    yield from self._speak(reply.text.strip(), profile)
                else:
                    raise ModelUnavailable("Empty reply.")
                return
            name, args = reply.tool, policy.clean(reply.arguments)
            if name in TOOLS:
                # A model kept adding the city, was told that no tool takes one, and tried again four times.
                args = {key: value for key, value in args.items() if key in TOOLS[name].inputs.model_fields}
            if name == "show_dishes":
                self.calls += 1
                if (yield from self._show(args, profile)):
                    return
                result = common.error("NOT_FOUND", "Use ids of dishes found in this chat.")
            elif name == "change_cart":
                result = yield from self._change_cart(args)
                if result is None:
                    return
            else:
                result = yield from self.tool(name, **args)
            if name == "cancel_order" and "error" in result:
                yield from self.say(result["error"]["message"])
                return
            if name in {"track_order", "cancel_order"} and "order_id" in result:
                said = policy.status_sentence(result, self.hindi)
                if name == "track_order" and "cancel" in self.turn.message.casefold():
                    said += f" {policy.may_cancel_sentence(result, self.hindi)}"
                yield from self.say(said)
                return
            if name == "place_order":
                yield from self.say("Pehle preview dekh kar haan bolein." if self.hindi else
                                    "Please review a cart preview and say yes before placing an order.")
                return
            if name == "preview_order" and "error" not in result:
                yield from self.show_preview(result)
                return
            found = found or bool(result.get("restaurants"))
            if name == "search_restaurants" and result.get("restaurants") == []:
                yield event("guardrail", code="NO_SAFE_MATCH", message=result["note"])
                # "The first one and a coke": the drink isn't sold, but the dish still goes into the cart.
                picks_too = self.options() and policy.points_at_the_list(self.turn.message)
                if first_miss and not found and not picks_too:
                    # The first search used the shopper's own words, so its reason answers them.
                    yield from self.no_match(
                        {**first_miss, "alternatives": first_miss["alternatives"] or result["alternatives"]}, profile)
                    return
                first_miss = first_miss or result
            if name in _CART_TOOLS - {"view_cart"} and "items" in result:
                self.changed = bool(result["items"])
            messages.append({
                "role": "tool", "name": name, "arguments": args, "result": policy.clean(result),
                "signature": reply.signature, "call_id": reply.call_id,
            })
        raise CallLimit

    def _usage(self):
        inp, out = self.settings.input_usd_per_million, self.settings.output_usd_per_million
        cost = None
        if inp is not None and out is not None:
            cost = (self.input_tokens * inp + self.output_tokens * out) / 1_000_000
        return dict(
            chat_id=self.turn.chat_id, tool_calls=self.calls, model_calls=self.attempts,
            input_tokens=self.input_tokens, output_tokens=self.output_tokens, cost_usd=cost,
        )

    def stream(self):
        try:
            yield from self._answer()
        except CallLimit:
            self.text = self.notice + (
                "That took more steps than I may use for one message. Please check your cart before continuing.")
            yield event("guardrail", code="TOOL_LIMIT", message=self.text)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "Chat failure type=%s at=%s request_id=%s", type(exc).__name__, common.place_of(exc), self.turn.turn_id,
            )
            self.text = self.notice + (
                "I couldn't complete this request. Please check your cart and orders.")
            yield event("error", code="CHAT_ERROR", message=self.text)
        self.finish()
        yield event("done", **self._usage())

    def finish(self):
        if not self.finished:
            store.finish_turn(self.sessions, self.turn, self.text, self.details, self.pending,
                              self.asked, frozenset(self.left_out))
            self.finished = True
