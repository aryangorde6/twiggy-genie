"""What Genie does without asking the model: plain picks, edits, refusals and questions about the cart.

Each method either answers the whole message and returns True, or changes nothing and returns False.
"""

import re

from app.agent import policy
from app.guardrails import normalize_allergens, only_allergens, words
from app.services.phrases import DISH_NAMES
from app.services.search import kinds

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ek": 1, "do": 2, "teen": 3}
_HOW_MANY = r"(\d{1,3}|" + "|".join(NUMBERS) + ")"
_NAME = r"([\w ()'-]+?)"
# The whole message, with at most a small word in front. "Swap the noodles for rice and make it two" is for the model.
_QUANTITY = re.compile(r"(?:(?:ok|okay|yes|yeah|yep|haan|no|but|actually|please|hmm|oh|wait|sorry|and|then|now|can you|"
                       rf"could you|just)[ ,.!]+)*make (?:it|that) {_HOW_MANY}(?: please)?")
# "Do kar do", make it two. Only under a bill: under a list "2 kar do" is the second dish.
_PLATES = re.compile(rf"(?:(?:ok|okay|yes|haan|ha|ji|no|nahi|nhi|arre|bhai|please|sirf|only|just)[ ,.!]+)*(?:(?:isko|isse|ise|usko) )?(?=\d|.* kar ?d){_HOW_MANY}"
                     r"(?: plates?)?(?: kar ?(?:do|dena|dijiye)|(?: hi)? chahiye)?(?: please| ji| bhai| yaar| na)*")
_THINKING = re.compile(r"\b(?:hmm+|nice|good|cool|great|perfect|done|ac+h+a+)\b")
_INSTEAD = re.compile(r"\b(?:swap|replac\w*|instead|something else|badal\w*|ki jagah)\b", re.I)
_REMOVE = (
    re.compile(rf"(?:please )?(?:remove|delete|take out|drop) (?:the |my )?{_NAME}(?: from (?:my |the )?(?:cart|order))?(?: please)?"),
    re.compile(rf"{_NAME} (?:hata (?:do|dena|dijiye)|mat (?:dalo|bhejo))"),
)
_MILDER = re.compile(rf"(?:swap|replace|change) (?:the |my )?{_NAME} (?:for|with|to) (?:something|anything) "
                     r"(?:less spicy|milder|mild|not (?:so |too |that )?spicy)")
_SWAP = re.compile(rf"(?:swap|replace) (?:the |my )?((?:(?!\b(?:for|with|by)\b)[\w ()'-])+)")
# "Remove the second one" and "the spicy one" need someone who knows the list, so the model takes them.
_MENU = {word for name in DISH_NAMES for word in name}
_AROUND = re.compile(r"\b(?:cart (?:se|mein|me)|ko|bhi|wal[aei]|haan|ok|arre|bhai|yaar|bro|please|pls|plz|ji|now|thanks)\b")
_EMPTY = re.compile(
    r"(?:please |ok(?:ay)? |yes |haan )*(?:(?:empty|clear|reset) (?:it|(?:my |the )?(?:whole )?cart)(?: out)?|"
    r"(?:remove|delete|clear) (?:everything|all(?: of (?:it|them))?)(?: from (?:my |the )?cart)?|"
    r"(?:cart )?(?:khaali|khali|saaf) kar(?: ?do| ?dijiye|o)(?: cart)?|"
    r"(?:sab(?: kuch)?|sabhi|(?:poo?ra )?cart) hata (?:do|dena|dijiye))(?: please| ji| bhai| yaar)*")
_TOGETHER = re.compile(r"\bgroup order|\border(?:ing)? (?:together|with (?:my |some |the )?(?:friends|colleagues|"
                       r"family|team|roommates|flatmates))\b|\b(?:doston?|friends) ke sa{1,2}th order\b")
_USUAL = re.compile(r"\b(?:my|the) usual\b|^usual\b|\bsame (?:as last time|order again)\b|"
                    r"\b(?:repeat|reorder)\b.*\b(?:order|last|usual)\b|\b(?:wahi|hamesha) wala\b")
# "Not my usual today" and "what's my usual?" don't ask for it.
_NOT_THE_USUAL = re.compile(r"\b(?:not|no|don't|dont|never|nahin?|nhi|but|than|except|instead|what|what's|which|kya)\b")
_LAST_ORDER = re.compile(r"\b(?:last|again|repeat|reorder)\b")


def listed(items: list[dict]) -> str:
    return ", ".join(f"{item['quantity']} × {item['name']}" for item in items)


class Shortcuts:
    """Mixed into Genie, which provides `tool`, `say`, `show_preview`, `offer` and the turn."""

    def _decline(self):
        """A plain no to the bill. The cart stays, because they may only want to change it."""
        self.details["declined"] = True
        cart = yield from self.tool("view_cart")
        held = listed(cart.get("items", []))
        if self.hindi:
            text = "Theek hai, yeh order nahi kiya." + (f" Cart mein abhi {held} hai." if held else "")
            yield from self.say(f"{text} Jo badalna ho, bata dijiye.")
        else:
            text = "Okay, I won’t order this." + (f" Your cart still has {held}." if held else "")
            yield from self.say(f"{text} Tell me what to change, or say \"empty my cart\".")
        return True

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
        if options and (most := policy.pick_most(self.turn.message)):
            best = options[-1] if most == "last" else min(options, key=lambda option: option.get(most, 0))
            chosen = options.index(best) + 1, None
        if not chosen:
            return False
        before = self.turn.history[-1] if self.turn.history else {"text": "", "details": None}
        shown = before["details"] or {}
        if options and not shown.get("options") and ("?" in before["text"] or shown.keys() & {"declined", "order_status"}):
            return False  # "3" answers "how many people?". It is not the third dish of an older list.
        if options and self._cart()["items"] and _INSTEAD.search(" ".join(m["text"] for m in self.turn.history[-4:])):
            return False  # They choose what comes instead of a dish in the cart, so that one has to go.
        if not options:
            last = self.turn.history[-1] if self.turn.history else {"text": "?", "details": None}
            if "?" in last["text"] or (last["details"] or {}).get("matches"):
                return False
            # Nothing fitted "a dessert under 150". The model still found a first one, for ₹270.
            yield from self.say("Abhi koi list nahi hai. Kya khana hai, ya kitne tak?" if self.hindi else
                                "There is no list to pick from right now. Name a dish, or change the limit.")
            return True
        if chosen[0] > len(options):
            # A model asked for "the second" of one dish went and added something nobody had seen.
            names = ", ".join(f"{n}. {option['name']}" for n, option in enumerate(options, 1))
            yield from self.say(f"List mein sirf yeh hai: {names}. Kaunsi chahiye, ya kuch aur?" if self.hindi else
                                f"My last list had only {names}. Is it one of these, or something else?")
            return True
        dish = options[chosen[0] - 1]
        if self.turn.previous_preview and chosen[1] is None and any(
                line["dish_id"] == dish["id"] and not line["person"] for line in self._cart()["items"]):
            return (yield from self._bill())  # "Yes, the first one", and it is on the bill already.
        return (yield from self.fill_cart([{**dish, "quantity": chosen[1] or dish.get("quantity", 1)}]))

    def fill_cart(self, dishes: list[dict]):
        """Add these to the cart and show the bill. A cart from another kitchen is a question first."""
        missing = []
        for n, dish in enumerate(dishes):
            added = yield from self.tool("add_to_cart", dish_id=dish["id"], quantity=dish["quantity"])
            if "error" in added:
                if n == 0 and added["error"]["code"] == "DIFFERENT_RESTAURANT":
                    yield from self._ask_to_replace(dishes)
                    return True
                missing.append(added["error"]["message"])
        if len(missing) == len(dishes):
            yield from self.say(missing[0])
        else:
            yield from self.show_preview((yield from self.tool("preview_order")), lead="".join(f"{why} " for why in missing))
        return True

    def _ask_to_replace(self, dishes: list[dict]):
        """One order comes from one kitchen. Only the shopper may throw away what is in the cart."""
        dishes = [dish for dish in dishes if dish.get("restaurant_name") == dishes[0].get("restaurant_name")]
        cart = yield from self.tool("view_cart")
        old, new = listed([item for item in cart["items"] if not item["person"]]), listed(dishes)
        place = dishes[0].get("restaurant_name")
        friends = any(item["person"] for item in cart["items"])
        self.details["replace"] = [{key: dish[key] for key in ("id", "name", "quantity")} for dish in dishes]
        if self.hindi:
            text = (f"Cart mein {cart['restaurant_name']} se {old or 'doston ki dishes'} hai, aur ek order ek hi restaurant se "
                    f"aata hai. Cart khaali karke {new}{f' ({place})' if place else ''} daal doon?")
            if friends:
                text += " Isse doston ki dishes bhi hat jayengi aur aapka group order khatam ho jayega."
        else:
            text = (f"Your cart has {old or 'your friends’ dishes'} from {cart['restaurant_name']}, and one order comes from "
                    f"one restaurant. Shall I empty it and take {new}{f' from {place}' if place else ''} instead?")
            if friends:
                text += " That also ends your group order."
        yield from self.say(text)

    def _replace(self):
        """The yes to the question above."""
        last = self.turn.history[-1] if self.turn.history else {}
        dishes = (last.get("details") or {}).get("replace")
        message = self.turn.message
        # "Ok" agrees. "Hmm" and "nice" may only be thinking aloud, and an emptied cart can't be brought back.
        agrees = (policy.is_yes(message) or policy.is_weak_yes(message) and not _THINKING.search(message.casefold())
                  or _EMPTY.fullmatch(message.casefold().strip(" .!")))
        if agrees and not dishes and (asked := next((m["details"]["replace"] for m in self.turn.history[-3:-2]
                                                     if (m["details"] or {}).get("replace")), None)):
            yield from self._ask_to_replace(asked)
            return True
        if not dishes or not agrees:
            return False
        cleared = yield from self.tool("clear_cart")
        if "error" in cleared:
            yield from self.say(cleared["error"]["message"])
            return True
        return (yield from self.fill_cart(dishes))

    def _edit(self):
        """Unambiguous edits can use the current cart without inferring dish ids."""
        message = self.turn.message.casefold().strip(" .!?")
        before = (self.turn.history[-1]["details"] or {}) if self.turn.history else {}
        quantity = _QUANTITY.fullmatch(message) or ((self.turn.previous_preview or "declined" in before) and _PLATES.fullmatch(message))
        if quantity and "replace" in before:
            return False  # Two of the dish in the question, not of the one that would go.
        remove = next(filter(None, (pattern.fullmatch(message) for pattern in _REMOVE)), None)
        milder, swap = _MILDER.fullmatch(message), _SWAP.fullmatch(message)
        target = "" if quantity else next((" ".join(_AROUND.sub(" ", match[1]).split()) for match in (remove, milder, swap) if match), "")
        if not (quantity or target) or "allerg" in message:
            return False
        cart = yield from self.tool("view_cart")
        if "error" in cart:
            yield from self.say(cart["error"]["message"])
            return True
        # In a group order the cart also holds friends' dishes. Only they can change those.
        own = [item for item in cart["items"] if not item["person"]]
        if not cart["items"]:
            if quantity and self.turn.history and (self.turn.history[-1]["details"] or {}).keys() & {"options", "order_status"}:
                return False  # Two of the dish they just ordered, or were just shown.
            self.asked = True
            question = "Your cart is empty. Which dish did you mean?"
            if quantity:
                question = f"{quantity[1].capitalize()} of what?"
            yield from self.say(question)
            return True
        if target in ("it", "this", "that", "isko", "ise", "isse", "usko", "yeh", "ye", "woh", "wo") and len(own) == 1:
            target = own[0]["name"].casefold()
        called = set(words(target))
        items = own if quantity else [item for item in own if called and called <= set(words(item["name"]))]
        theirs = next((item["person"] for item in cart["items"] if item["person"] and target
                       and target in item["name"].casefold()), None)
        if not items and theirs:
            yield from self.say(f"{theirs} picked that one, so only {theirs} can change it. "
                                f"In your cart you can take {theirs} off the order.")
            return True
        if not items and only_allergens(target) and (yield from self._made_with(target, own)):
            return True
        if not items and not called <= _MENU:
            return False
        if swap and not milder and len(items) == 1:
            self.asked = True
            yield from self.say(f"What would you like instead of the {items[0]['name']}?")
            return True
        if not items:
            yield from self.say(
                f"{target.capitalize()} cart mein nahi hai. Cart mein {listed(own)} hai." if self.hindi else
                f"There is no {target} in your cart. It has {listed(own)}.")
            return True
        if len(items) > 1:
            self.asked = True
            yield from self.say(f"Kaunsi dish badalun: {listed(items)}?" if self.hindi else
                                f"Which dish should I change: {listed(items)}?")
            return True
        item, lead = items[0], ""
        amount = 0
        if quantity:
            amount = int(quantity[1]) if quantity[1].isdigit() else NUMBERS[quantity[1]]
        if milder:
            lead = yield from self._put_in_place_of(item, target, cart)
            if lead is None:
                return True
        updated = yield from self.tool("update_cart_item", dish_id=item["dish_id"], quantity=amount)
        if "error" in updated:
            yield from self.say(updated["error"]["message"])
        elif updated["items"]:
            yield from self.show_preview((yield from self.tool("preview_order")), lead=lead)
        else:
            yield from self.say("Cart ab khaali hai." if self.hindi else "Your cart is now empty.")
        return True

    def _made_with(self, target: str, own: list[dict]):
        """"Remove the peanuts" from a dish that has them. "There is no peanut in your cart" would be a dangerous lie."""
        self._recall({item["dish_id"] for item in own})
        named = set(normalize_allergens([target]))
        dish = next((item for item in own if named & set(self.known.get(item["dish_id"], {}).get("allergens", ()))), None)
        if dish is None:
            return False
        self.asked = True
        yield from self.say(f"{dish['name']} mein {target} hai, aur kitchen use nikaal nahi sakti. Dish hata doon?" if self.hindi else
                            f"The {dish['name']} is made with {target}, and the kitchen can't leave it out. "
                            "Shall I take the dish out of your cart?")
        return True

    def _put_in_place_of(self, item: dict, target: str, cart: dict):
        """Add the closest milder dish from the same kitchen. Returns what to say, or None when it already did."""
        menu = yield from self.tool("get_menu", restaurant_id=cart["restaurant_id"])
        if "error" in menu:
            yield from self.say(menu["error"]["message"])
            return None
        original = next(d for d in menu["dishes"] if d["id"] == item["dish_id"])
        in_cart = {base(line["name"]) for line in cart["items"]}
        choices = [
            d for d in menu["dishes"] if d["safe_for_you"]
            and d["spice_level"] < original["spice_level"] and base(d["name"]) not in in_cart
            and target not in d["name"].casefold() and d["veg_type"] == original["veg_type"]
        ]
        if not choices:
            yield from self.say(f"{item['name']} ki jagah koi kam teekhi dish yahan nahi hai. Cart waise hi hai." if self.hindi else
                                f"{cart['restaurant_name']} has nothing milder to swap it for. Your cart is unchanged.")
            return None
        kind = kinds(words(original["name"]))
        # A curry for a curry, at about the same price. The cheapest dish of all is usually plain rice.
        new = min(choices, key=lambda d: (not kind & kinds(words(d["name"])), abs(d["price"] - original["price"]),
                                          d["spice_level"], d["id"]))
        added = yield from self.tool("add_to_cart", dish_id=new["id"], quantity=item["quantity"])
        if "error" in added:
            yield from self.say(added["error"]["message"])
            return None
        levels = f"spice {new['spice_level']} of 5 instead of {original['spice_level']}"
        return (f"{original['name']} ki jagah {new['name']}, {original['spice_level']} ke badle spice {new['spice_level']}. "
                if self.hindi else f"Swapped the {original['name']} for {new['name']}, {levels}. ")

    def _empty(self):
        if not _EMPTY.fullmatch(self.turn.message.casefold().strip(" .!")):
            return False
        yield from self.tool("clear_cart")
        yield from self.say("Cart ab khaali hai." if self.hindi else "Your cart is now empty.")
        return True

    def _with_friends(self):
        """The link is made in the cart by the shopper, so tell them where. No tool can do it for them."""
        if not _TOGETHER.search(self.turn.message.casefold()) or re.search(r"\d", self.turn.message):
            return False  # "Ordering with my family, get us 4 dosas" wants the dosas.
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

    def _usual(self, profile: dict):
        said, usual = self.turn.message.casefold().replace("’", "'"), profile["usual"]
        if not usual or not _USUAL.search(said) or _NOT_THE_USUAL.search(said):
            return False
        if _LAST_ORDER.search(said) and "usual" not in said:
            last = next((order for order in profile["recent_orders"] if order["status"] != "CANCELLED"), None)
            order = last and self._read("track_order", order_id=last["order_id"])
            if own := [{**item, "id": item["dish_id"], "restaurant_name": order["restaurant_name"]}
                       for item in (order or {}).get("items", []) if not item["person"]]:
                return (yield from self.fill_cart(own))
        if not usual["available"]:
            yield from self.say(f"Your usual is {usual['name']} from {usual['restaurant_name']}. "
                                f"{usual['reason']}")
            return True
        return (yield from self.fill_cart([{**usual, "id": usual["dish_id"],
                                            "quantity": policy.portions(said) or usual["quantity"]}]))


def base(name: str) -> str:
    """"Jeera Rice" for "Jeera Rice (Large)"."""
    return name.partition(" (")[0].casefold()
