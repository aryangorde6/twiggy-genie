"""Server-owned chat turns. Only the shared registry can change commerce state."""

import logging
import re
from time import monotonic, perf_counter

from app.agent import basic, policy, preferences, prompts, store
from app.agent.llm import APP_STEP, Model, ModelUnavailable, Reply
from app.config import Settings
from app.guardrails import normalize_allergens
from app.services import common
from app.services.search import names_food
from app.tools import TOOLS, call_tool

MAX_CALLS = 8
# Stop asking the model well before the 90-second chat lease runs out.
TURN_SECONDS = 55
_CART_TOOLS = {"view_cart", "add_to_cart", "update_cart_item", "clear_cart"}
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "do": 2, "teen": 3}
_TOGETHER = re.compile(r"\bgroup order|\border(?:ing)? (?:together|with (?:my |some |the )?(?:friends|colleagues|"
                       r"family|team|roommates|flatmates))\b|\b(?:doston?|friends) ke sa{1,2}th order\b")
_USUAL = re.compile(r"\b(?:my|the) usual\b|^usual\b|\bsame (?:as last time|order again)\b|"
                    r"\b(?:repeat|reorder)\b.*\b(?:order|last|usual)\b|\b(?:wahi|hamesha) wala\b")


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
        self.hindi = policy.hinglish(turn.typed)

    def say(self, text: str):
        self.text = self.notice + policy.clean(text)
        yield event("text", text=self.text)

    def offer(self, dishes: list[dict]):
        """Show a list and remember it, so "the second one" still works on the next turn."""
        self.details["options"] = [
            {key: dish[key] for key in ("id", "name", "price", "restaurant_name", "quantity") if key in dish}
            for dish in dishes
        ]
        yield event("dishes", dishes=policy.clean(dishes))

    def options(self) -> list[dict]:
        """The newest list the shopper saw. A search since then that showed no list ends it."""
        for message in reversed(self.turn.history):
            details = message["details"] or {}
            if details.keys() & {"options", "matches"}:
                return details.get("options", [])
        return []

    def _pick(self):
        """"The first one" is a place in a list the server wrote, so it needs no model."""
        chosen, options = policy.pick(self.turn.message), self.options()
        if not chosen or chosen[0] > len(options):
            return False
        dish = options[chosen[0] - 1]
        added = yield from self.tool(
            "add_to_cart", dish_id=dish["id"], quantity=chosen[1] or dish.get("quantity", 1))
        if "error" in added:
            return False
        yield from self.show_preview((yield from self.tool("preview_order")))
        return True

    def _show(self, args: dict, profile: dict):
        """The model chooses which dishes. Their order, names, prices and minutes come from here."""
        ids = args.get("dish_ids")
        wanted = dict.fromkeys(str(key) for key in ids) if isinstance(ids, list) else {}
        dishes = [self.known[key] for key in wanted if key in self.known][:3]
        if not dishes:
            return False
        amount = args.get("quantity")
        amount = max(1, min(amount, 20)) if isinstance(amount, int) else 1
        message = str(args.get("message", ""))[:600].strip()
        if policy.claims_placement(message):
            yield from self._correct_status(profile)
            return True
        yield from self.offer([{**dish, "quantity": amount} for dish in dishes])
        yield from self.say(f"{message}\n{basic._listing(dishes)}".strip())
        return True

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
            return common.error("CANCELLATION_REQUIRED", "Ask me to cancel an order first.")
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
                    data["message_for_user"] += " Dhyaan dein: " + ", ".join(data["cart"]["warnings"])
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

    def _edit(self):
        """Unambiguous edits can use the current cart without inferring dish ids."""
        message = self.turn.message.casefold().strip(" .!")
        quantity = re.search(
            r"\bmake (?:it|that) (\d{1,3}|one|two|three|four|five|do|teen)(?: please)?$", message)
        remove = re.fullmatch(r"(?:remove|delete) (?:the )?([\w ]+?)(?: from (?:my |the )?cart)?", message)
        remove = remove or re.fullmatch(r"([\w ]+?) hata (?:do|dena|dijiye)", message)
        swap = re.fullmatch(r"swap (?:the )?([\w ]+?)(?: for something (?:less spicy|mild))?", message)
        if not (quantity or remove or swap) or "allerg" in message:
            return False
        cart = yield from self.tool("view_cart")
        if "error" in cart:
            yield from self.say(cart["error"]["message"])
            return True
        # In a group order the cart also holds friends' dishes. Only they can change those.
        own = [item for item in cart["items"] if not item["person"]]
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
        items = [item for item in own if target in item["name"].casefold()]
        theirs = next((item["person"] for item in cart["items"] if item["person"] and target
                       and target in item["name"].casefold()), None)
        if not items and theirs:
            yield from self.say(f"{theirs} picked that one, so only {theirs} can change it. "
                                f"In your cart you can take {theirs} off the order.")
            return True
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
            menu = yield from self.tool("get_menu", restaurant_id=cart["restaurant_id"])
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
            added = yield from self.tool(
                "add_to_cart", dish_id=replacement["id"], quantity=item["quantity"],
            )
            if "error" in added:
                yield from self.say(added["error"]["message"])
                return True
        updated = yield from self.tool("update_cart_item", dish_id=item["dish_id"], quantity=amount)
        if "error" in updated:
            yield from self.say(updated["error"]["message"])
        elif updated["items"]:
            yield from self.show_preview((yield from self.tool("preview_order")))
        else:
            yield from self.say("Cart ab khaali hai." if self.hindi else "Your cart is now empty.")
        return True

    def _with_friends(self):
        """The link is made in the cart by the shopper, so tell them where. No tool can do it for them."""
        if not _TOGETHER.search(self.turn.message.casefold()):
            return False
        cart = yield from self.tool("view_cart")
        if self.hindi:
            first = "" if cart.get("items") else "Pehle ek dish add karein, dost usi restaurant se chunenge. "
            yield from self.say(f"{first}Cart mein \"Order with friends\" dabayein aur link bhejein. Har dost apni "
                                "allergy batakar apni dish khud chunega. Bill ek hi aayega, aapke paas.")
        else:
            first = "" if cart.get("items") else "Add one dish first, because everyone picks from the same restaurant. "
            yield from self.say(f"{first}Press \"Order with friends\" in your cart and send the link. Each friend says "
                                "what they can't eat and picks their own dishes. You get one bill.")
        return True

    def _usual(self, usual: dict | None):
        if not usual or not _USUAL.search(self.turn.message.casefold()):
            return False
        if not usual["available"]:
            yield from self.say(f"Your usual is {usual['name']} from {usual['restaurant_name']}. "
                                f"{usual['reason']}")
            return True
        added = yield from self.tool("add_to_cart", dish_id=usual["dish_id"], quantity=usual["quantity"])
        if "error" in added:
            yield from self.say(added["error"]["message"])
        else:
            yield from self.show_preview((yield from self.tool("preview_order")))
        return True

    def no_match(self, result: dict):
        """Say why nothing fits and offer the closest safe dish. The words come from the search."""
        labels = {"ALLERGEN_CONFLICT": "with your allergens", "DIET_CONFLICT": "outside your diet",
                  "RESTAURANT_CLOSED": "at closed restaurants"}
        if self.hindi:
            labels = {"ALLERGEN_CONFLICT": "mein aapka allergen hai", "DIET_CONFLICT": "aapki diet ke bahar",
                      "RESTAURANT_CLOSED": "band restaurant ki"}
        left_out = ", ".join(f"{count} {labels[code]}" for code, count in result["excluded"].items() if count)
        reason = "In filters ke saath koi dish nahi mili." if self.hindi else result["note"]
        if left_out:
            reason += f" Dishes jo hata di: {left_out}." if self.hindi else f" Dishes left out: {left_out}."
        if not result["alternatives"]:
            none = "Koi safe option nahi mila." if self.hindi else "No safe alternative fits these limits."
            yield from self.say(f"{reason} {none}")
            return
        yield from self.offer(result["alternatives"])
        dish = result["alternatives"][0]
        label = "Paas ka safe option" if self.hindi else "Closest safe option"
        yield from self.say(f"{reason} {label}: {dish['name']} ({dish['restaurant_name']}, "
                            f"₹{dish['price']}, {dish['eta_minutes']} min).")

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

    def _bill(self, lead: str = ""):
        """Show what a yes would buy, if there is anything in the cart."""
        cart = yield from self.tool("view_cart")
        if not cart.get("items"):
            return False
        yield from self.show_preview((yield from self.tool("preview_order")), lead=f"{lead} " if lead else "")
        return True

    def _correct_status(self, profile: dict):
        """The model claimed an order without one. Answer from the database instead."""
        yield event("guardrail", code="UNVERIFIED_STATUS",
                    message="Only the ordering service can confirm an order.")
        if policy.asks_status(self.turn.message) and profile["recent_orders"]:
            tracked = yield from self.tool(
                "track_order", order_id=profile["recent_orders"][0]["order_id"])
            if "status" in tracked:
                yield from self.say(policy.status_sentence(tracked, self.hindi))
                return
        if (yield from self._bill()):
            return
        yield from self.say("Abhi koi order nahi hua hai. Dish batao, pehle preview dikhaunga."
                            if self.hindi else
                            "Nothing has been ordered. Name a dish and I'll show you a preview first.")

    def _speak(self, text: str, profile: dict):
        if policy.claims_placement(text):
            yield from self._correct_status(profile)
            return
        # The model asked for a yes in its own words. A yes counts only for a bill, so show one.
        lead = policy.beside_the_bill(text)
        if lead is not None and self.calls + 2 <= MAX_CALLS and (yield from self._bill(lead)):
            return
        if "?" in text:
            text = text.split("?", 1)[0] + "?"
            parts = re.split(r"(?<=[.!])\s+|\n+", text)
            offer = bool(self.details.get("matches")) and re.search(
                r"\b(shall i|should i|would you like|add|order it|kar du|karun)\b", parts[-1], re.I,
            )
            if self.turn.asked and not offer:
                if answer := " ".join(parts[:-1]).strip():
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
            if policy.is_weak_yes(self.turn.message):
                lead = "Pakka karne ke liye: " if self.hindi else "Just to be sure. "
                yield from self.show_preview((yield from self.tool("preview_order")), lead=lead)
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
        if (yield from self._usual(profile["usual"])):
            return
        if (yield from self._with_friends()):
            return
        if self._wants_bill() and (yield from self._bill()):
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
        messages = prompts.conversation(self.turn)
        planned = self._first_search()
        searched_in_vain = False
        while self.calls < MAX_CALLS:
            if planned:
                reply, planned = planned, None
            else:
                system = prompts.system_prompt(
                    common.now(), profile, self.rules, self.turn.asked, self.left_out)
                reply = self.model.generate(system, messages, prompts.declarations(), self._reserve)
                self.input_tokens += reply.input_tokens
                self.output_tokens += reply.output_tokens
            if not reply.tool:
                if self.changed:
                    yield from self.show_preview((yield from self.tool("preview_order")))
                elif reply.text.strip():
                    yield from self._speak(reply.text.strip(), profile)
                else:
                    raise ModelUnavailable("Empty reply.")
                return
            name, args = reply.tool, policy.clean(reply.arguments)
            if name == "show_dishes":
                self.calls += 1
                if (yield from self._show(args, profile)):
                    return
                result = common.error("NOT_FOUND", "Use dish ids from a search or menu in this turn.")
            else:
                result = yield from self.tool(name, **args)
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
                yield from self.show_preview(result)
                return
            if name == "search_restaurants" and result.get("restaurants") == []:
                yield event("guardrail", code="NO_SAFE_MATCH", message=result["note"])
                if searched_in_vain:
                    yield from self.no_match(result)
                    return
                searched_in_vain = True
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
                "I reached the eight-tool limit. Please check your cart before continuing.")
            yield event("guardrail", code="TOOL_LIMIT", message=self.text)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "Chat failure type=%s request_id=%s", type(exc).__name__, self.turn.turn_id,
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
