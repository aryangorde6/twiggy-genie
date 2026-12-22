"""Read allergies and dislikes out of a chat message.

A stated allergy is saved to the profile. "No paneer" lasts for this chat only. Questions and
negations save nothing.
"""

import re

from app.guardrails import KNOWN_ALLERGENS
from app.services.phrases import foods, parse

_CLAUSE = re.compile(
    r"[.;!\n]|(?<=\?)|\b(?:but|lekin|magar|however|though)\b|"
    r",\s*(?=(?:i|i'm|im|my|we|what|what's|which|can|could|please|show|find|order|get|suggest|so|"
    r"mujhe|mera|meri|kya|no other)\b)"
)
_REQUEST = re.compile(r"^(?:can|could|would|will) you\b|^(?:can|could|may) i (?:get|have|order)\b")
_QUESTION = re.compile(
    r"^(?:is|are|am|does|do(?! not)|did|can(?!'t)|could|would|will|should|what|what's|which|why|"
    r"how|who|when|where|kya)\b(?!'t)|\?$"
)
_FIRST_PERSON = re.compile(
    r"\b(?:i'm|im|i am) (?:\w+ ){0,2}(?:allergic|intolerant)\b|"
    r"\b(?:i have|i've got|my|mujhe|mera|meri)\b.*\b(?:allerg|intoleran)"
)
_ALLERGIC_TO = re.compile(r"\b(?:allergic|allerg(?:y|ies)|intoleran(?:t|ce)|sensitive) (?:to|of) (.+)")
_LISTED = re.compile(r"\ballerg(?:y|ies|ens?) ?(?::|are|is|-) ?(.+)")
_CONDITION = re.compile(
    r"((?:[\w'-]+ ){0,2}[\w'-]+?) (?:se )?(?:ki )?"
    r"(?:allergy|allergic|allergies|intoleran(?:t|ce)|problem hai|dikkat hai|"
    r"(?:makes?|gives?) me (?:sick|ill|itch|hives|unwell|a rash))\b(?! (?:to|nahi|nhi)\b)"
)
_CANNOT_EAT = re.compile(
    r"\b(?:can't|cant|cannot|can not|unable to|not able to|not allowed to|shouldn't) "
    r"(?:eat|have|take|tolerate|digest) (.+)"
)
_NOT_EATEN = re.compile(r"^(.+?) nahi (?:kha|khaa|pi|pee) (?:sak|pa|paa)(?:ta|ti|te)\b")
_NEGATED = re.compile(
    r"\b(?:no|not|never|without|dont|[a-z]+n't)\b(?: (?!and\b|so\b|as\b|because\b|since\b|aur\b)"
    r"[\w'-]+){0,6} ?$"
)
_NOT_A_FOOD = frozenset("""
    a an any anything the i i'm im am is are my me have has no none nothing not of to food foods some
    severe serious mild bad known other much too very really also nut-free certain nahi koi se ko hai
    main mein mujhe mera meri mere
""".split())
_FOR_NOW = re.compile(r"\b(?:today|tonight|aaj|right now|this time|for now)\b")
_FACT = re.compile(r"\b(?:there(?:'s| is| are| was)|it has|has|have|had|got) no\b")
_FINE_NOW = re.compile(
    r"^(?:actually |now |ok |okay )*(.+?) (?:is|are) (?:fine|ok|okay|allowed|alright)\b|"
    r"^(.+?) (?:chalega|chalegi|chalenge)\b|^(?:allow|include) (.+)"
)


def _clauses(text: str) -> list[str]:
    text = text.casefold().replace("’", "'")
    # "No allergies except peanuts" and "not allergic to anything but peanuts" both name one.
    text = re.sub(r"\b(?:to )?(?:anything |nothing )?(?:except|other than|apart from|anything but)"
                  r"(?: for)? ", ". allergic to ", text) if "allerg" in text else text
    return [" ".join(part.split()).strip(" ,") for part in _CLAUSE.split(text) if part.strip(" ,?")]


def _listed(phrase: str, *, known_only: bool = False) -> set[str]:
    phrase = re.split(r"\b(?:please|want|order|under|for|suggest|find|give|show|because|which|that|"
                      r"what|can|i|today|tonight)\b", phrase.rstrip("?"), maxsplit=1)[0]
    result = set()
    for part in re.split(r",|/|&|\b(?:and|or|aur|ya|plus)\b", phrase):
        words = [word for word in part.split() if word not in _NOT_A_FOOD]
        names = foods(" ".join(words))
        # "Paneer" is the dish when someone dislikes it and dairy when they are allergic.
        names = {"dairy" if name == "paneer" else name for name in names}
        known = names & (KNOWN_ALLERGENS | {"fish"})
        result |= known or (set() if known_only or len(words) > 3 else names)
    return {name for name in result if len(name) <= 40}


def _is_question(clause: str) -> bool:
    return bool(_QUESTION.search(clause)) and not _REQUEST.match(clause)


def _allergies(clause: str) -> set[str]:
    result = set()
    if re.search(r"\b(?:remove|delete|forget|clear)\b", clause):
        return result  # Only the profile page can take an allergy away.
    for pattern in (_ALLERGIC_TO, _LISTED):
        if (match := pattern.search(clause)) and not _NEGATED.search(clause[:match.start()]):
            result |= _listed(match[1])
    for match in _CONDITION.finditer(clause):
        before = clause[:match.end(1)]
        if not _NEGATED.search(before[:before.rfind(" ") + 1]):
            words = [word for word in match[1].split() if word not in ("se", "ki")]
            # "Til aur rai se allergy" names two. In front of them can be anything.
            named = {word for n, word in enumerate(words, 1) if n == len(words) or words[n] in ("aur", "and")}
            known = _listed(match[1], known_only=True)
            result |= known | (set() if known and len(named) < 2 else set().union(*map(_listed, named)))
    if match := _CANNOT_EAT.search(clause) or _NOT_EATEN.search(clause):
        result |= _listed(match[1], known_only=True)
    if re.search(r"\bco?eliac\b", clause) and not _NEGATED.search(clause[:clause.find("eliac")]):
        result.add("gluten")
    return result


def mentions_allergies(text: str) -> list[str]:
    """Allergies the person states as theirs. Only these change the saved profile."""
    result = set()
    for clause in _clauses(text):
        temporary = _FOR_NOW.search(clause) and "allerg" not in clause
        if not temporary and (_FIRST_PERSON.search(clause) or not _is_question(clause)):
            result |= _allergies(clause)
    return sorted(result)


def exclusions(text: str) -> set[str]:
    """Foods to leave out of this chat. Anything unsure lands here and never on the profile.

    A stated allergy is not repeated here, because the profile already blocks it everywhere.
    """
    result = set()
    for clause in _clauses(text):
        if _is_question(clause):
            result |= _allergies(clause)
        elif not _FACT.search(clause) and not re.search(r"\b(?:no|not|n't|nahi)\b.*\ballerg", clause):
            result |= parse(clause).left_out
    return result - set(mentions_allergies(text))


def fine_again(text: str) -> set[str]:
    """Lift an earlier "no paneer". This can never remove an allergy from the profile."""
    result = set()
    for clause in _clauses(text):
        match = _FINE_NOW.search(clause)
        if match and "?" not in clause and not re.search(r"\b(?:no|not|nahi|nhi)\b", clause):
            for part in re.split(r",|\b(?:and|or|aur|ya)\b", next(filter(None, match.groups()))):
                result |= foods(" ".join(w for w in part.split() if w not in _NOT_A_FOOD))
    return result
