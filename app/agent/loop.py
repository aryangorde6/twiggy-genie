"""Server-owned chat turns. Only the shared registry can change commerce state."""

import json
import logging
import re
from time import perf_counter

from app.agent import policy, prompts, store
from app.agent.llm import Model, ModelUnavailable
from app.config import Settings
from app.services import common
from app.tools import TOOLS, call_tool

MAX_CALLS = 8
_CART_TOOLS = {"view_cart", "add_to_cart", "update_cart_item", "clear_cart"}
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "do": 2, "teen": 3}


class CallLimit(Exception):
    pass


def event(kind: str, **data) -> dict:
    return {"event": kind, "data": data}


class Genie:
    """One instance per turn. No mutable conversation state shared between requests."""

    def __init__(self, sessions, model: Model, settings: Settings, turn: store.Turn, rules: str):
        self.sessions, self.model, self.settings = sessions, model, settings
        self.turn, self.rules = turn, rules
        self.calls = self.attempts = self.input_tokens = self.output_tokens = 0
        self.finished = False
        self.pending = None
        self.asked = False
        self.text = ""
        self.details = {}
        self.hindi = policy.hinglish(turn.message)

    def say(self, text: str):
        self.text = policy.clean(text)
        yield event("text", text=self.text)

    def _reserve(self):
        store.reserve_call(self.sessions, self.settings.daily_model_call_limit)
        self.attempts += 1

    def _tool(self, name: str, /, **args):
        if self.calls >= MAX_CALLS:
            raise CallLimit
        self.calls += 1
        label = TOOLS[name].title if name in TOOLS else "Unknown tool"
        yield event("tool_call", name=name, label=label, arguments=policy.clean(args))
        start = perf_counter()
        if name == "cancel_order" and not policy.wants_cancel(self.turn.message):
            result = common.error("CANCELLATION_REQUIRED", "Ask me to cancel an order first.")
        elif name == "place_order":
            # A model tool request can never satisfy this gate. On an affirmative
            # turn the server handles placement as its first and only decision.
            if self.calls == 1 and self.turn.previous_preview and policy.is_yes(self.turn.message):
                args = {"confirmation_id": self.turn.previous_preview}
                result = call_tool(self.sessions, self.turn.user_id, name, args)
            else:
                result = common.error("CONFIRMATION_REQUIRED")
        else:
            result = call_tool(self.sessions, self.turn.user_id, name, args)
        ms = round((perf_counter() - start) * 1000, 2)
        public = policy.clean(result)
        yield event("tool_result", name=name, result=public, milliseconds=ms)
        if "error" in result:
            yield event("guardrail", **public["error"])
        if policy.flagged(result):
            yield event("guardrail", code="UNTRUSTED_DESCRIPTION",
                        message="Instructions in restaurant text were withheld.")
        if name == "search_restaurants" and result.get("restaurants"):
            # Keep references for "the first one" across turns and instances.
            # Avoid replaying whole menus or restaurant descriptions.
            self.details["matches"] = [
                {"restaurant_id": r["id"], "name": r["name"], "dishes": [
                    {k: d[k] for k in ("id", "name", "price")} for d in r["matching_dishes"]
                ]}
                for r in result["restaurants"]
            ]
        if name in _CART_TOOLS and "error" not in result:
            yield event("cart", **public)
        if name in {"track_order", "cancel_order"} and "order_id" in result:
            self.details["order_status"] = public
            yield event("order_status", **public)
        return result

    def _show_preview(self, result: dict):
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
                items = ", ".join(f"{i['quantity']} × {i['name']}" for i in data["cart"]["items"])
                data["message_for_user"] = (
                    f"{items} ka total ₹{data['total']} hai. {data['deliver_to']} par delivery "
                    f"lagbhag {data['eta_minutes']} minute mein hogi."
                )
                if data["cart"]["warnings"]:
                    data["message_for_user"] += " Dhyaan dein — " + ", ".join(data["cart"]["warnings"])
        yield event("preview", **data)
        message = data["message_for_user"]
        if not second:
            message += " Confirm karne ke liye haan bolein." if self.hindi else " Say yes to confirm."
        yield from self.say(message)
        self.details["preview"] = data
        self.pending = result["second_confirmation_id" if second else "confirmation_id"]

    def _approve(self):
        result = yield from self._tool("place_order")
        if result.get("status") == "PLACED":
            self.details["order_status"] = policy.clean(result)
            yield event("order_status", **self.details["order_status"])
            yield from self._tool("view_cart")
        else:
            yield from self._show_preview(result)

    def _edit(self):
        """Unambiguous edits can use the current cart without inferring dish ids."""
        message = self.turn.message.casefold().strip(" .!")
        quantity = re.search(r"\bmake (?:it|that) (\d{1,3}|one|two|three|four|five|do|teen)$", message)
        remove = re.fullmatch(r"remove (?:the )?([\w ]+?)(?: from (?:my |the )?cart)?", message)
        swap = re.fullmatch(r"swap (?:the )?([\w ]+?)(?: for something (?:less spicy|mild))?", message)
        if not (quantity or remove or swap):
            return False
        cart = yield from self._tool("view_cart")
        if "error" in cart:
            yield from self.say(cart["error"]["message"])
            return True
        if not cart["items"]:
            self.asked = True
            question = "Your cart is empty. Which dish did you mean?"
            if quantity:
                question = f"{quantity[1].capitalize()} of what?"
            yield from self.say(question)
            return True
        if swap and " for " not in message:
            self.asked = True
            yield from self.say("Which dish should I swap it for?")
            return True
        target = (remove or swap)[1] if not quantity else ""
        items = [item for item in cart["items"] if target in item["name"].casefold()]
        if len(items) != 1:
            if len(items) > 1 and not self.turn.asked:
                self.asked = True
                yield from self.say("Kaunsi dish badalun?" if self.hindi else "Which dish should I change?")
            else:
                yield from self.say("Please name one item from your cart. I left the cart unchanged.")
            return True
        item = items[0]
        amount = 0
        if quantity:
            number = quantity[1]
            amount = int(number) if number.isdigit() else _NUMBERS[number]
        if swap:
            if self.calls + 4 > MAX_CALLS:
                raise CallLimit
            menu = yield from self._tool("get_menu", restaurant_id=cart["restaurant_id"])
            if "error" in menu:
                yield from self.say(menu["error"]["message"])
                return True
            original = next(d for d in menu["dishes"] if d["id"] == item["dish_id"])
            choices = [
                d for d in menu["dishes"] if d["safe_for_you"]
                and d["spice_level"] < original["spice_level"]
                and target not in d["name"].casefold() and d["veg_type"] == original["veg_type"]
            ]
            if not choices:
                yield from self.say("I couldn't find a milder safe swap. Your cart is unchanged.")
                return True
            replacement = min(choices, key=lambda d: (d["price"], d["spice_level"], d["id"]))
            added = yield from self._tool(
                "add_to_cart", dish_id=replacement["id"], quantity=item["quantity"],
            )
            if "error" in added:
                yield from self.say(added["error"]["message"])
                return True
        updated = yield from self._tool("update_cart_item", dish_id=item["dish_id"], quantity=amount)
        if "error" in updated:
            yield from self.say(updated["error"]["message"])
        elif updated["items"]:
            yield from self._show_preview((yield from self._tool("preview_order")))
        else:
            yield from self.say("Cart ab khaali hai." if self.hindi else "Your cart is now empty.")
        return True

    def _alternative(self, reason: str, filters: dict, meal: str | None = None):
        # Relax the requested cuisine, never profile safety or explicit numeric limits.
        keep = {key: filters[key] for key in (
            "veg_only", "max_dish_price", "max_eta_minutes", "min_spice", "max_spice",
        ) if key in filters}
        if self.calls >= MAX_CALLS:
            yield from self.say(reason)
            return
        preferred = {
            "breakfast": "dosa", "lunch": "rice", "evening snack": "chaat",
            "dinner": "dal", "late-night snack": "soup",
        }
        result = yield from self._tool(
            "search_restaurants", **keep, query=preferred.get(meal), limit=20,
        )
        if meal and not result.get("restaurants") and self.calls < MAX_CALLS:
            result = yield from self._tool("search_restaurants", **keep, limit=20)
        available = result.get("restaurants", [])
        if not available:
            yield from self.say(reason + " " + ("Koi safe option nahi mila." if self.hindi else
                                                "No safe alternative fits these limits."))
            return
        venue = min(available, key=lambda r: r["distance_km"])
        dish = venue["matching_dishes"][0]
        self.details["suggestion"] = {"restaurant_id": venue["id"], "dish": dish}
        choice = f"{dish['name']} ({venue['name']}, ₹{dish['price']})"
        label = "Paas ka safe option" if self.hindi else "Closest safe option"
        yield from self.say(f"{reason} {label} — {choice}.")

    def _answer(self):
        if self.turn.previous_preview and policy.is_yes(self.turn.message):
            yield from self._approve()
            return

        profile = None
        for allergen in policy.mentions_allergies(self.turn.message):
            profile = yield from self._tool("add_allergy", allergen=allergen)
            if "error" in profile:
                yield from self.say(profile["error"]["message"])
                return
        if (yield from self._edit()):
            return
        if not profile:
            profile = yield from self._tool("get_my_profile")
        if "error" in profile:
            yield from self.say(profile["error"]["message"])
            return

        now = common.now()
        system = prompts.system_prompt(now, profile, self.rules, self.turn.asked)
        messages = []
        for previous in self.turn.history:
            text = previous["text"]
            if previous["details"]:
                text += "\nSaved data: " + json.dumps(previous["details"], ensure_ascii=False)
            messages.append({"role": previous["role"], "text": policy.clean(text)})
        messages.append({"role": "user", "text": policy.clean(self.turn.message)})
        changed = False
        while self.calls < MAX_CALLS:
            reply = self.model.generate(system, messages, prompts.declarations(), self._reserve)
            self.input_tokens += reply.input_tokens
            self.output_tokens += reply.output_tokens
            if not reply.tool:
                if changed:
                    yield from self._show_preview((yield from self._tool("preview_order")))
                    return
                text = reply.text.strip()
                if policy.claims_placement(text) or not text:
                    yield event("guardrail", code="UNVERIFIED_STATUS",
                                message="Only the ordering service can confirm an order.")
                    if profile["recent_orders"]:
                        latest = profile["recent_orders"][0]
                        tracked = yield from self._tool("track_order", order_id=latest["order_id"])
                        if "status" in tracked:
                            yield from self.say(policy.status_sentence(tracked, self.hindi))
                            return
                    yield from self.say("Koi order nahi mila." if self.hindi else
                                        "I couldn't verify an order. Please review your cart.")
                    return
                if "?" in text:
                    text = text.split("?", 1)[0] + "?"
                    parts = re.split(r"(?<=[.!])\s+|\n+", text)
                    offer = bool(self.details.get("matches")) and re.search(
                        r"\b(shall i|should i|would you like|add|order it|kar du|karun)\b",
                        parts[-1], re.I,
                    )
                    if self.turn.asked and not offer:
                        answer = " ".join(parts[:-1]).strip()
                        if answer:
                            yield from self.say(answer)
                            return
                        meal = prompts.meal_at(now)
                        reason = f"{meal.capitalize()} ke liye" if self.hindi else f"For {meal} in India."
                        yield from self._alternative(reason, {"max_dish_price": profile["budget"]}, meal)
                        return
                    self.asked = not offer
                yield from self.say(text)
                return
            name = reply.tool
            args = policy.clean(reply.arguments)
            result = yield from self._tool(name, **args)
            if name == "cancel_order" and "error" in result:
                yield from self.say(result["error"]["message"])
                return
            if name in {"track_order", "cancel_order"} and "order_id" in result:
                yield from self.say(policy.status_sentence(result, self.hindi))
                return
            if name == "place_order":
                yield from self.say("Pehle preview dekh kar haan bolein." if self.hindi else
                                    "Please review a cart preview and say yes before placing an order.")
                return
            if name == "preview_order" and "error" not in result:
                yield from self._show_preview(result)
                return
            if name == "search_restaurants" and result.get("restaurants") == []:
                labels = {
                    "ALLERGEN_CONFLICT": "allergen",
                    "DIET_CONFLICT": "diet",
                    "RESTAURANT_CLOSED": "closed restaurant",
                }
                reasons = [f"{count} {labels[code]}" for code, count in result["excluded"].items() if count]
                reason = result["note"]
                if self.hindi:
                    reason = "In filters ke saath koi dish nahi mili."
                if reasons:
                    reason += " " + ("Hataaye gaye matches" if self.hindi else "Excluded matches")
                    reason += " — " + ", ".join(reasons) + "."
                    yield event("guardrail", code="NO_SAFE_MATCH", message=reason)
                yield from self._alternative(reason, args)
                return
            if name in _CART_TOOLS - {"view_cart"} and "items" in result:
                changed = bool(result["items"])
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
        except store.DailyLimit:
            self.text = "Daily model call limit reached. Try again after midnight IST."
            yield event("error", code="DAILY_LIMIT", message=self.text)
        except CallLimit:
            self.text = "I reached the eight-tool limit. Please check your cart before continuing."
            yield event("guardrail", code="TOOL_LIMIT", message=self.text)
        except ModelUnavailable:
            self.text = "The chat model is unavailable. Your cart is still accessible."
            yield event("error", code="MODEL_UNAVAILABLE", message=self.text)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "Chat failure type=%s request_id=%s", type(exc).__name__, self.turn.turn_id,
            )
            self.text = "I couldn't complete this request. Please check your cart and orders."
            yield event("error", code="CHAT_ERROR", message=self.text)
        self.finish()
        yield event("done", **self._usage())

    def finish(self):
        if not self.finished:
            store.finish_turn(self.sessions, self.turn, self.text, self.details, self.pending, self.asked)
            self.finished = True
