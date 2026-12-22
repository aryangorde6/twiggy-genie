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
    r"mungfali|moongphali|doodh|kaju|bhai|yaar|hai|mein|aur|do na)\b|[\u0900-\u097f]", re.I,
)
_SECRET = re.compile(r"(?<![\w-])[\w-]{43}(?![\w-])", re.ASCII)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[.,!।🙏😊🙂😋]+", " ", text.casefold()).split())


def is_yes(text: str) -> bool:
    """Only yes and place-the-order words. An edit, a condition or a question is a no."""
    return bool(_PLAIN_YES.fullmatch(re.sub(r"[👍👌]", "", _plain(text)).strip()))


def is_weak_yes(text: str) -> bool:
    return bool(_WEAK_YES.fullmatch(_plain(text)))


def hinglish(text: str) -> bool:
    return bool(_HINGLISH.search(text))


def clean(value):
    """Remove server capabilities and any flagged restaurant prose at every depth."""
    if isinstance(value, dict):
        private = {"confirmation_id", "second_confirmation_id"}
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
