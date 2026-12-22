"""Read limits and unwanted foods out of a sentence.

Search queries and chat messages share this, so "no peanuts" means the same in both.
"""

import re
from dataclasses import dataclass

from app.guardrails import KNOWN_ALLERGENS, normalize_allergens, only_allergens, words

# "No paneer" is about the dish. Paneer always shows in a dish name, so it does not rule out dairy.
DISH_FOODS = frozenset({"paneer"})

_LEAVE_OUT = re.compile(
    r"\b(?:without|bina|avoid(?:ing)?|skip|excluding|except|minus|hold the|leave out|"
    r"nothing with|anything but|other than|allergic to|allerg(?:y|ies) to|"
    r"(?:don't|dont|do not) (?:want|add|include|put|like|eat|give me)|"
    r"(?:can't|cant|cannot|can not) (?:eat|have|take))\b"
)
# These words start a new thought, so whatever follows them is wanted again.
_RESUME = frozenset("""
    but with please want order under below above for suggest find give show get make today tonight
    i im i'm my me we that which who in within if so because instead a an one some then just only
    chahiye karo hai
""".split())
_JOINERS = frozenset({"and", "or", "aur", "ya", "nor", "&"})

_MINUTES = r"\s*(?:minutes?|mins?)\b"
_ETA = (
    re.compile(r"\b(?:in|within|under|below|less than|at most|max(?:imum)?)\s+(\d{1,3})" + _MINUTES),
    re.compile(r"\b(\d{1,3})" + _MINUTES + r"\s*(?:mein|me|max|tak|ke andar|or less)\b"),
)
_MONEY = r"(?:₹|rs\.?|inr|rupees)?\s*"
_PRICE = (
    re.compile(r"\b(?:under|below|less than|within|up ?to|max(?:imum)?|at most|no more than|"
               r"not more than|budget(?: is| of)?)\s*" + _MONEY + r"(\d{2,6})(?!\d|" + _MINUTES + ")"),
    re.compile(_MONEY + r"\b(\d{2,6})\s*(?:rs|rupees|rupaye|rupay)?\s*"
               r"(?:se kam|ke andar|ke neeche|tak|or less|max)\b"),
)


@dataclass(frozen=True)
class Phrases:
    rest: str
    left_out: frozenset[str]
    max_price: int | None
    max_eta: int | None


def _limit(patterns, text: str) -> tuple[int | None, str]:
    found = []
    for pattern in patterns:
        found += [int(value) for value in pattern.findall(text)]
        text = pattern.sub(" ", text)
    return min(found, default=None), text


def foods(phrase: str) -> set[str]:
    """Known allergens by their dataset name. Anything else stays as the singular word."""
    phrase = " ".join(words(phrase))
    if phrase in DISH_FOODS:
        return {phrase}
    known = {name for name in normalize_allergens([phrase]) if name in KNOWN_ALLERGENS | {"fish"}}
    return known or ({phrase} if phrase else set())


def _before(said: list[str]) -> tuple[int, set[str]]:
    """Foods named right before "free" or "nahi", such as "nut and gluten free"."""
    start, result = len(said), set()
    while start:
        size = next((n for n in (3, 2, 1) if n <= start
                     and only_allergens(" ".join(said[start - n:start]))), 0)
        if not size:
            break
        result |= foods(" ".join(said[start - size:start]))
        start -= size
        if start < 2 or said[start - 1] not in _JOINERS | {","}:
            break
        start -= 1
    if not result and said and said[-1] not in _JOINERS | {","}:
        return len(said) - 1, foods(said[-1])
    return start, result


def parse(text: str) -> Phrases:
    # Runs of spaces would make the patterns below slow, so collapse them first.
    text = " ; ".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.casefold().replace("’", "'"))
    text = re.sub(r"\b(?:in |within )?half an hour\b", " in 30 minutes ", text)
    text = re.sub(r"\b(?:in|within) (?:an|one|1) hour\b", " in 60 minutes ", text)
    max_eta, text = _limit(_ETA, text)
    max_price, text = _limit(_PRICE, text)
    text = _LEAVE_OUT.sub(" no ", text)
    text = re.sub(r"[-\s]+free\b", " free", text)

    kept, left_out, phrase = [], set(), []
    negative = False
    tokens = re.findall(r"[\w'-]+|[,.;:!?\n&]", text)

    def close():
        if phrase:
            left_out.update(foods(" ".join(phrase)))
            phrase.clear()

    for index, token in enumerate(tokens):
        if token == "no":
            close()
            negative = True
        elif token in ("free", "nahi", "nhi", "mat") and not phrase:
            start, names = _before(kept)
            left_out |= names
            del kept[start:]
        elif not negative:
            kept.append(token)
        elif token in _JOINERS:
            close()
        elif token == ",":
            # "No peanuts, soy or milk" goes on. "No peanuts, masala dosa" does not.
            started = bool(phrase)
            close()
            upcoming = " ".join(tokens[index + 1:]).split(" , ")[0]
            upcoming = re.split(r"\s(?:and|or|aur|ya|&)\s|\s[.;:!?]", upcoming)[0]
            if not started or not only_allergens(upcoming):
                negative = False
                kept.append(token)
        elif token in _RESUME or not token[0].isalnum():
            close()
            negative = False
            kept.append(token)
        else:
            phrase.append(token)
    close()
    return Phrases(" ".join(kept), frozenset(left_out), max_price, max_eta)
