"""Language checks applied independently of model output."""

import re

_YES = (r"yes|yep|yup|yeah|ya|y|confirm(?:ed)?|haa?n?|haanji|hanji|ha ji|place (?:it|(?:the |my )?order)|"
        r"order (?:it|kar ?do|karo|place kar ?do|now)|go ahead|proceed|do it|kar ?do|place kar ?do|"
        r"theek hai|thik hai|हाँ|हां|ठीक है|कर दो|yes order")
_POLITE = r"please|pls|plz|ji|bhai|yaar|thanks|thank you|now|the|order|it|जी"
_PLAIN_YES = re.compile(rf"(?:(?:{_POLITE}) )*(?:{_YES})(?: (?:{_YES}|{_POLITE}))*")
# Friendly noises that are not worth spending money on. Genie shows the preview again.
_WEAK_YES = re.compile(
    r"(?:ok(?:ay)?|k|sure|fine|cool|great|perfect|nice|good|alright|hmm+|accha|acha|done|"
    r"sounds good|looks good|👍|👌|please)(?: (?:ok(?:ay)?|sure|thanks|please|👍|👌))*"
)
_HINGLISH = re.compile(
    r"\b(?:haan|han|ji|kuch|mujhe|chahiye|nahi|nhi|bina|karo|batao|kar do|theek|kya|"
    r"mungfali|moongphali|doodh|kaju|bhai|yaar|hai|mein|aur|do na|mera|meri|wal[aei]|dikhao|"
    r"pehl[aei]|bagair|teekh[aei]|meetha)\b|[\u0900-\u097f]", re.I,
)
_SECRET = re.compile(r"(?<![\w-])[\w-]{43}(?![\w-])", re.ASCII)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[.,!।🙏😊🙂😋]+", " ", text.casefold()).split())


def is_yes(text: str) -> bool:
    """Only yes and place-the-order words. An edit, a condition or a question is a no."""
    return bool(_PLAIN_YES.fullmatch(re.sub(r"[👍👌]", "", _plain(text)).strip()))


def is_weak_yes(text: str) -> bool:
    return bool(_WEAK_YES.fullmatch(_plain(text)))


_ASKS_BILL = re.compile(
    r"(?:(?:please|pls|ok|okay|now|so|just|can i|can you|could you|let me|let s|lets|i want to|i d like to) )*"
    r"(?:check ?out|(?:review|preview|finish|complete|place|finali[sz]e)(?: (?:my|the|this))? (?:order|cart)|"
    r"(?:show|see|view|open|give|get)(?: me)?(?: my| the)? (?:bill|total|cart|order summary)|"
    r"(?:my |the )?(?:bill|total)|what (?:s|is) (?:my|the) (?:bill|total)|"
    r"how much is (?:it|this|that|my order|the order)(?: in total| altogether)?|"
    r"(?:bill|total|cart) (?:dikhao|dikha do|batao|bata do|kitna hai|kitna hua))"
    r"(?: (?:please|pls|now|ji|bhai|yaar))*"
)


def wants_bill(text: str) -> bool:
    """The whole message asks for the bill. Anything more specific is left to the model."""
    return bool(_ASKS_BILL.fullmatch(" ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())))


_PLACES = {"first": 1, "1st": 1, "pehla": 1, "pehle": 1, "pehli": 1, "1": 1, "second": 2, "2nd": 2,
           "dusra": 2, "dusri": 2, "doosra": 2, "doosri": 2, "2": 2, "third": 3, "3rd": 3, "teesra": 3,
           "teesri": 3, "3": 3}
_AMOUNTS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ek": 1, "do": 2, "teen": 3}
_PICK = re.compile(
    r"(?:(?:please|ok|okay|yes|haan|great|cool|i ll|i will|i want|i d like|let s|can i|can you|could you) )*"
    r"(?:(?:add|order|get|take|have|pick|choose|go with|give me) )?"
    r"(?:(?P<amount>\d{1,2}|" + "|".join(_AMOUNTS) + r") (?:of|x) )?(?:the )?"
    r"(?P<place>[1-3]|(?:option|number|no|dish) [1-3]|(?:first|second|third|1st|2nd|3rd|pehl[aei]|(?:du|doo)sr[ai]|teesr[ai])"
    r"(?: (?:one|option|dish|wa{1,2}l[aei]))?)"
    r"(?: to (?:my |the )?cart)?(?: (?:please|pls|ji|bhai|yaar|dedo|de do|add karo|add kar ?do|kar ?do|chahiye))*"
    r"(?: and (?:show|give)(?: me)? (?:my |the )?(?:preview|bill|total)| and check ?out)?"
)


def pick(text: str) -> tuple[int, int | None] | None:
    """The place in the list and the amount, when the whole message only picks from the list.

    "Add 2" is not a pick. It can mean the second dish or two of something.
    """
    said = " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())
    match = _PICK.fullmatch(said)
    if not match or re.search(r"\b(?:add|order|get|take|have|give me) [1-3]$", said):
        return None
    amount = match["amount"]
    place = next(_PLACES[word] for word in match["place"].split() if word in _PLACES)
    return place, (int(amount) if amount.isdigit() else _AMOUNTS[amount]) if amount else None


_ASKS_YES = re.compile(
    r"\b(?:say|reply|type|send|answer|bol\w*|likh\w*)\b.{0,12}\b(?:yes|haa?n)\b|"
    r"\b(?:yes|haa?n)\b.{0,8}\b(?:bol\w*|likh\w*|to (?:confirm|order|place))\b"
)
_TO_ORDER = re.compile(r"\b(?:confirm\w*|order|place|check ?out)\b")
_OFFERS_TO_PLACE = re.compile(
    r"\b(?:shall i|should i|can i|want me to|like me to|ready to)\b.{0,8}\b(?:place|confirm|check ?out)\b")
_ANOTHER_CHANGE = re.compile(r"\b(?:add|swap|remov|replac|chang|cancel|clear|empty|instead)\w*")
_DEVANAGARI_YES = re.compile(r"हा[ँं].{0,8}(?:बोल|कह|लिख)")
_ON_THE_BILL = re.compile(r"₹|\b(?:cart|total|order|bill|fees?|deliver\w*)\b|कुल", re.I)


def _asks_for_yes(sentence: str) -> bool:
    said = " ".join(re.sub(r"[\W_]+", " ", sentence.casefold()).split())
    if _ANOTHER_CHANGE.search(said):
        return False
    return bool(_ASKS_YES.search(said) and _TO_ORDER.search(said)
                or _OFFERS_TO_PLACE.search(said) or _DEVANAGARI_YES.search(sentence))


def beside_the_bill(text: str) -> str | None:
    """None unless the text asks for a yes to an order. Then, what it says that a bill does not."""
    sentences = [part for part in re.split(r"(?<=[.!?।])\s+|\n+", text) if part.strip()]
    if not any(map(_asks_for_yes, sentences)):
        return None
    return " ".join(part.strip() for part in sentences if not (_asks_for_yes(part) or _ON_THE_BILL.search(part)))


def hinglish(text: str) -> bool:
    return bool(_HINGLISH.search(text))


def clean(value):
    """Remove server capabilities and any flagged restaurant prose at every depth."""
    if isinstance(value, dict):
        private = {"confirmation_id", "second_confirmation_id", "next_step"}
        if value.get("description_flagged"):
            private.update({"description_untrusted", "description", "description_note"})
        return {k: clean(v) for k, v in value.items() if k not in private}
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, str):
        return _SECRET.sub("[redacted]", value)
    return value


def flagged(value) -> bool:
    if isinstance(value, list):
        return any(flagged(item) for item in value)
    if isinstance(value, dict):
        return bool(value.get("description_flagged")) or any(flagged(v) for v in value.values())
    return False


_STATUS = (r"placed|confirmed|booked|accepted|sent|submitted|successful|gone through|"
           r"on (?:the|its) way|out for delivery|delivered|prepared|cooked|ho gaya|lag gaya|"
           r"kar diya|ho chuka|place ho")
_CLAIM = re.compile(
    r"\b(?:i|we)(?: ?ve| have|m| am)?(?: just| now| already| successfully| gone ahead and)* "
    r"(?:ordered|placed|booked|confirmed|submitted)\b|"
    r"^(?:ordered|placed|booked|order (?:placed|confirmed|done)|ho gaya)\b|"
    rf"\border\b.{{0,40}}\b(?:{_STATUS})\b|"
    r"\b(?:being (?:prepared|cooked|made)|out for delivery|(?:is|are) on (?:the|its|their) way|"
    r"(?:food|order|meal|biryani) (?:is|s) coming)\b"
)
_NOT_YET = re.compile(r"\b(?:not|never|nothing|isn t|wasn t|hasn t|haven t|didn t|if|would|can|could|"
                      r"shall|should|want|like|before|to be|nahi|nhi|agar)\b")
_UNTIL = re.compile(r"\b(?:until|once|when|after you|before|tab|jab)\b")


def claims_placement(text: str) -> bool:
    """A sentence that says an order exists now. Negated, conditional and past ones are fine."""
    for sentence in re.split(r"(?<=[.!?\n])\s*|,\s+", text.casefold()):
        said = " ".join(re.sub(r"[\W_]+", " ", sentence).split())
        match = _CLAIM.search(said)
        if (match and not sentence.rstrip().endswith("?") and not _UNTIL.search(said)
                and not _NOT_YET.search(said[:match.end()])):
            return True
    return bool(re.search(r"^\s*(?:all )?(?:done|set|sorted)\b[^.!,]*[.!,].{0,60}\b(?:reach|arriv|coming|"
                          r"deliver|on the way)", text.casefold()))


def status_sentence(order: dict, hindi: bool) -> str:
    status = order["status"].replace("_", " ").lower()
    venue = order["restaurant_name"]
    text = f"{venue} ka order {status} hai." if hindi else f"Your order from {venue} is {status}."
    if order["minutes_left"]:
        left = order["minutes_left"]
        text += f" Lagbhag {left} minute baaki hain." if hindi else f" About {left} minutes left."
    return text


def asks_status(message: str) -> bool:
    text = message.casefold()
    return bool(re.search(r"\b(?:where|track|status|kahan|kaha|kab|how long|how much longer|reached|late)\b",
                          text) and re.search(r"\b(?:order|food|delivery|khana|it|status|track)\b", text))


def wants_cancel(message: str) -> bool:
    """An instruction to cancel. Negations and questions about cancelling do not count."""
    text = message.casefold().replace("’", "'")
    return bool(re.search(r"\b(?:cancel|radd)\b", text)) and not re.search(
        r"\b(?:not|never|don't|dont|mat|nahi|nhi|can i|could i|may i|should i|what|how|if|when|why|"
        r"am i|is it|possible|policy|fee|charges?|allowed)\b", text)
