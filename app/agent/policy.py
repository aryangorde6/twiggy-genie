"""Language checks applied independently of model output."""

import re

from app.guardrails import KNOWN_ALLERGENS, normalize_allergens

AFFIRMATIONS = frozenset({
    "yes", "yes please", "confirm", "confirm order", "place it", "place order", "place the order",
    "go ahead", "yep", "yup", "haan", "han", "haan ji", "han ji", "haanji", "ha ji", "theek hai",
    "thik hai", "kar do", "kardo", "haan kar do", "हाँ", "हां", "हाँ जी", "ठीक है", "कर दो",
})
_HINGLISH = re.compile(
    r"\b(?:haan|han|ji|kuch|mujhe|chahiye|nahi|nhi|bina|karo|batao|kar do|theek|kya|"
    r"mungfali|moongphali|doodh|kaju|bhai|yaar|hai|mein|aur|do na)\b|[\u0900-\u097f]", re.I,
)
_SECRET = re.compile(r"(?<![\w-])[\w-]{43}(?![\w-])", re.ASCII)


def is_yes(text: str) -> bool:
    return " ".join(text.casefold().rstrip(" .!।\t\n").split()) in AFFIRMATIONS


def hinglish(text: str) -> bool:
    return bool(_HINGLISH.search(text))


def mentions_allergies(text: str) -> list[str]:
    """Explicit allergies can be unknown. Food exclusions only imply known allergens."""
    text = text.casefold()
    result = set()
    for match in re.finditer(
        r"\b(?:allergic to|allergies to|allergy to|allergens?\s*:|allergies\s*:|"
        r"no |without |bina |avoid )\s*([^.;!?\n]+)", text,
    ):
        phrase = re.split(r"\b(?:but|please|want|order|under|for|suggest|find|give me)\b",
                          match.group(1), maxsplit=1)[0].strip(" ,")
        for part in re.split(r",|\band\b|\baur\b", phrase):
            normalized = normalize_allergens([part])
            if "allerg" in match[0] or set(normalized) & (KNOWN_ALLERGENS | {"fish"}):
                result.update(normalized)
    for match in re.finditer(
        r"\b((?:[\w-]+\s+){0,2}[\w-]+?)[ -]+(allergy|allergic|intolerant|free|nahi|nhi)\b(?!\s+to\b)", text,
    ):
        phrase = match[1]
        normalized = normalize_allergens([phrase])
        if set(normalized) & (KNOWN_ALLERGENS | {"fish"}):
            result.update(normalized)
        elif match[2] in ("allergy", "intolerant"):
            result.add(phrase.split()[-1])
    return sorted(result)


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


def claims_placement(text: str) -> bool:
    text = re.sub(r"\b(?:not|never|isn.t|wasn.t|hasn.t|haven.t|didn.t)\s+(?:been )?"
                  r"(?:placed|confirmed|ordered|submitted|being prepared)\b", "", text, flags=re.I)
    words = re.sub(r"[\W_]+", " ", text.casefold())
    return bool(re.search(
        r"\b(?:ordered|being prepared|ho gaya|aa jayega|out for delivery|order\b.{0,40}\b(?:placed|confirmed|booked|accepted|sent|submitted|successful|"
        r"ho gaya|kar diya|lag gaya|place ho|ho chuka|gone through|on the way|out for delivery)|"
        r"(?:placed|confirmed|booked|submitted|sent)\b.{0,35}"
        r"\border|(?:placed|confirmed|booked|submitted) it)\b", words,
    ))

def status_sentence(order: dict, hindi: bool) -> str:
    status = order["status"].replace("_", " ").lower()
    venue = order["restaurant_name"]
    text = f"{venue} ka order {status} hai." if hindi else f"Your order from {venue} is {status}."
    if order["minutes_left"]:
        left = order["minutes_left"]
        text += f" Lagbhag {left} minute baaki hain." if hindi else f" About {left} minutes left."
    return text


def wants_cancel(message: str) -> bool:
    """Require a direct instruction, excluding negations and policy questions."""
    text = " ".join(message.casefold().strip(" .,！!").split())
    return bool(re.fullmatch(
        r"(?:(?:please|pls|kindly|can you|could you|i want to|mera|mer[aie] order|my order) )*"
        r"(?:cancel|radd|rad)(?: (?:it|my|the|this|last|order|please|karo|kar do|kardo|"
        r"[0-9a-f]{32}))*[?]?", text,
    ))
