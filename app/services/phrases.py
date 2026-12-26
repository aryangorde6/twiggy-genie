"""Read limits and unwanted foods out of a sentence.

Search queries and chat messages share this, so "no peanuts" means the same in both.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from app.guardrails import KNOWN_ALLERGENS, SYNONYMS, normalize_allergens, only_allergens, words

# The menu's own words, from the file that fills the database, so the two can't drift apart.
_DATA = Path(__file__).resolve().parents[2] / "data"
DISH_NAMES = frozenset(tuple(words(dish["name"].partition(" (")[0]))
                       for dish in json.loads((_DATA / "dishes.json").read_text(encoding="utf-8")))
# "No paneer" is about the dish. Paneer always shows in a dish name, so it does not rule out dairy.
DISH_FOODS = frozenset({"paneer"})
_MEAT = frozenset({"meat", "nonveg", "non veg", "nonvegetarian", "non vegetarian", "maans", "gosht"})

_LEAVE_OUT = re.compile(
    r"\b(?:without|bina|avoid(?:ing)?|skip|excluding|except|minus|hold the|leave out|"
    r"nothing with|anything but|other than|(?:allergic|intolerant|sensitive|allergic reactions?) (?:to|from)|"
    r"(?:allerg(?:y|ies)|intolerance) (?:to|of)|"
    r"(?:don't|dont|do not) (?:want|add|include|put|like|eat|give me)|"
    r"(?:can't|cant|cannot|can not) (?:eat|have|take))\b"
)
_FOODS = "|".join(re.escape(food) for food in sorted(
    {*SYNONYMS, *(word for name in DISH_NAMES for word in name), "chinese", "dessert", "seafood", "meat"},
    key=len, reverse=True))
# "But not peanut" rules it out. "Not sure" and "not that one" say nothing about food, so a food has to follow.
_NOT_FOOD = re.compile(rf"(?<!why )\bnot(?: any| with| containing| having?)?(?: an?| the)? (?=(?:{_FOODS})(?:e?s)?\b)")
# Hindi names the food first: "mungfali ke bina", "doodh se allergy hai". Both mean "mungfali nahi", and
# so does "a peanut allergy" in English.
_NOT_THAT = re.compile(
    r"\bke (?:bina|bagair|bagher|alava|alawa|siva|sivay)\b|"
    r"\bse (?:\w+ )?(?:allergy|allergic|allergies|problem|dikkat)(?: hai| hun| hoon)?\b(?! (?:nahi|nhi)\b)|"
    r"\b(?:allerg(?:y|ies|ic)|intoleran(?:t|ces?))\b(?! ?(?:to|of|nahi|nhi|free|friendly|safe|reactions?)\b)")
_NO_ALLERGY = re.compile(
    r"\b(?:koi |[\w-]+ se )?(?:allergy|allergic) (?:nahi|nhi)(?: hai| hun| hoon)?(?: [\w-]+ se)?\b|"
    r"\b(?:no|not|never|without|don't|dont|do not)(?: (?:have|any|known|food|other|got|an?))*(?: [\w-]+)? "
    r"(?:allerg(?:y|ies|ic|ens?)|intoleran(?:t|ces?))\b(?! (?:to|of)\b)|"
    r"\bnot (?:\w+ )?(?:allergic|intolerant|sensitive) to (?!any|no)[\w-]+")
# "Allergy hai mungfali se", as people say it aloud, "allergies: peanuts" and "an allergy, peanuts". After
# "a nut allergy," comes what they want instead.
ALLERGY_FIRST = re.compile(r"\ballerg(?:y|ic) (?!nahi|nhi)(?:hai |hun |hoon |hu )?(?:mujhe |mujhko )?((?:[\w-]+ ){0,2}[\w-]+) se\b")
_ALLERGY_LIST = re.compile(rf"\b(?:an allergy,|allerg(?:y|ies|ens?) ?(?::|are|is|-)) ?(?=(?:{_FOODS})(?:e?s)?\b)")
MISSPELT = re.compile(r"\ball?[ea]?r?[gj]{1,2}r?(?=[iy])")
# "Paneer pasand nahi", I don't like paneer.
_DISLIKED = re.compile(r"\b(?:pasand|suit) (?=(?:nahi|nhi|nahin)\b)")
# "Doodh wali cheez" is anything with milk in it.
_THING_WITH = re.compile(r"\bwa*l[aei] (?:cheez\w*|chiz\w*|dish|khana|item)\b")
# "No wait, paneer" and "no thanks" say no to the conversation, not to a food.
_JUST_NO = re.compile(r"\bno,? (?:no|wait|actually|sorry|thanks?|thank you|problem|worries|idea|need|let's|make it)\b,?")
# These words start a new thought, so whatever follows them is wanted again.
_RESUME = frozenset("""
    but with please want order under below above for suggest find give show get make today tonight
    i im i'm my me we that which who in within if so because instead a an one some then just only
    chahiye karo hai ke ka ki wala wali wale
""".split())
_JOINERS = frozenset({"and", "or", "aur", "ya", "nor", "&"})

_MINUTES = r"[\s-]*(?:minutes?|mins?)\b"
_ETA = (
    re.compile(r"\b(?:in|within|under|below|less than|at most|max(?:imum)?|by)\s+(?:the )?(?:(?:next|about|around|under) )?"
               r"(\d{1,3})" + _MINUTES),
    re.compile(r"\b(\d{1,3})" + _MINUTES + r"\s*(?:mein|me|max(?:imum)?|tak|ke andar|or (?:less|under|faster|sooner)|delivery)\b"),
)
_MONEY = r"(?:₹|rs\.?|inr|rupees)?\s*"
_RUPEES = r"\s*(?:rs\b\.?|rupees?|rupaye|rupay|bucks)?\s*"
_PRICE = (
    re.compile(r"(?:\b(?:under|below|(?:less|lower|cheaper) than|within|up ?to|max(?:imum)?(?: of)?|at most|no more than|"
               r"budget(?: is| of|:)?(?: (?:only|just|around|about))?|"
               r"(?:not|never|don't|dont|shouldn't|can't|cant|cannot) (?:\w+ ){0,3}?(?:more than|above|over|exceed(?:ing)?)|"
               rf"between {_MONEY}\d{{2,6}}{_RUPEES}(?:and|to|-))|<=?)\s*" + _MONEY + r"(\d{2,6})(?!\d|" + _MINUTES + ")"),
    re.compile(_MONEY + r"\b(\d{2,6})" + _RUPEES +
               r"(?:se kam|ke (?:andar|neeche|niche|under)|tak|or (?:less|under|below)|max(?:imum)?|budget|limit)\b"),
    re.compile(r"\bfor (?:₹|rs\.?|inr)\s*(\d{2,6})(?!\d)"),
    re.compile(r"\bfor (\d{2,6})\s*(?:rs|rupees?|rupaye|bucks)\b"),
)
_AT_LEAST = r"(?:of |is |at |with )*(?:above |over |at least |more than |minimum |min |>=? ?)?"
_RATING = (
    re.compile(r"\brat(?:ed|ings?) " + _AT_LEAST + r"([3-5](?:\.\d)?)(?![\d.]*\d)(?: ?\+| or (?:more|above|higher|better)| and (?:above|up))?"),
    re.compile(r"\b" + _AT_LEAST + r"([3-5](?:\.\d)?) ?\+? ?(?:stars?|rat(?:ed|ings?))\b(?: (?:or|and) (?:more|above|higher|up|better))?"),
)
# Speech arrives as "three hundred" or "teen sau" as often as "300".
_ONES = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
         "nine": 9, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6,
         "saat": 7, "aath": 8, "nau": 9, "dedh": 1.5, "dhai": 2.5}
_TENS = {"fifty": 50, "pachaas": 50, "pachas": 50}
_HUNDREDS = {"hundred": 100, "sau": 100, "thousand": 1000, "hazaar": 1000, "hazar": 1000}
_SPOKEN = re.compile(rf"\b(?:(?P<half>saadhe|sadhe) )?(?:(?P<ones>{'|'.join(_ONES)}) )?"
                     rf"(?P<unit>{'|'.join(_HUNDREDS)})(?: (?:and )?(?P<tens>{'|'.join(_TENS)}))?\b")


@dataclass(frozen=True)
class Phrases:
    rest: str
    left_out: frozenset[str]
    max_price: int | None
    max_eta: int | None
    min_rating: float | None = None


def _number(spoken: re.Match) -> str:
    ones = _ONES.get(spoken["ones"], 1) + (0.5 if spoken["half"] else 0)
    return str(int(ones * _HUNDREDS[spoken["unit"]] + _TENS.get(spoken["tens"], 0)))


def _limit(patterns, text: str, kind: type = int) -> tuple[int | float | None, str]:
    found = []
    for pattern in patterns:
        found += [kind(value) for value in pattern.findall(text)]
        text = pattern.sub(" ", text)
    return min(found, default=None), text


def foods(phrase: str) -> set[str]:
    """Known allergens by their dataset name. Anything else stays as the singular word."""
    phrase = " ".join(words(phrase))
    if phrase in DISH_FOODS:
        return {phrase}
    if phrase in _MEAT:
        return {"meat"}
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
    text = _SPOKEN.sub(_number, text)
    text = re.sub(r"\b(?:in |within )?half an hour\b|\baadhe ghante (?:mein|me|tak|ke andar)\b", " in 30 minutes ", text)
    text = re.sub(r"\b(?:in|within) (?:an|one|1) hour\b|\bek ghante (?:mein|me|tak|ke andar)\b", " in 60 minutes ", text)
    text = _DISLIKED.sub("", _NO_ALLERGY.sub(" ; ", _THING_WITH.sub(" ", MISSPELT.sub("allerg", text))))
    text = _NOT_THAT.sub(" nahi ", _ALLERGY_LIST.sub(" no ", ALLERGY_FIRST.sub(r" \1 nahi ", text)))
    max_eta, text = _limit(_ETA, text)
    max_price, text = _limit(_PRICE, text)
    min_rating, text = _limit(_RATING, text, float)
    text = _NOT_FOOD.sub(" no ", _LEAVE_OUT.sub(" no ", _JUST_NO.sub(" ; ", text)))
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
    return Phrases(" ".join(kept), frozenset(left_out), max_price, max_eta, min_rating)
