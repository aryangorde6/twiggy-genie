"""Read allergies and dislikes out of a chat message.

A stated allergy is saved to the profile. "No paneer" lasts for this chat only. Questions and
negations save nothing.
"""

import re

from app.guardrails import KNOWN_ALLERGENS, normalize_allergens, only_allergens, words
from app.services.phrases import ALLERGY_FIRST, DISH_NAMES, MISSPELT, foods, parse
from app.services.search import FILLERS

# Where somebody starts to say what they can't eat. Voice and phone typing leave the comma out: "no thanks i'm
# allergic to egg", "remove the chikki i'm allergic to peanuts".
_STATES = (r"(?:(?:i'm|im|i m|iam|i am|we are|we're|they are|they're|(?:she|he|mom|dad|someone(?: here)?)(?:'s| is)|"
           r"(?:my|our|the) (?:[\w'-]+ ){0,3}(?:\w+'s|is|are)) (?:\w+ ){0,2}(?:allergic|intolerant)|"
           r"(?:(?:i|we|they)(?: do)?(?: have| got|'ve(?: got)?)|(?:she|he|mom|dad) has|there(?:'s| is)|(?:my|our|the) (?:[\w'-]+ ){1,4}(?:has|have))"
           r" (?:an? )?(?:[\w'-]+ ){0,3}allerg|"
           r"(?:mujhe|mujhko|hume|humko|mer[aei] \w+ ko) (?:[\w'-]+ ){0,4}allerg)")
_CLAUSE = re.compile(
    r"[.;!\n]|(?<=\?)|\b(?:but|lekin|magar|however|though)\b|"
    r"\b(?:because(?! of)|(?:since|as)(?= (?:i|we|my|he|she)\b))\b |\b(?:don't|dont|do not|never) forget\b(?: that| about)?|"
    rf"(?<!think)(?<!believe)(?<!said)(?<!sure)(?<!that)(?<!if)(?<!whether)(?<!like)(?<!saying)(?<!doubt)(?<!of) (?={_STATES})|"
    r",? \b(?=(?:remove|delete|clear) )|"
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
_TO_THEM = re.compile(r"\ballergic to (?:it|them|those|these|this|that)\b|"
                      rf"^(?:{_STATES})(?:ic|y|ant)?\b(?! (?:to|of|from|with|nahin?|nhi)\b)")
_SAID_OTHERWISE = re.compile(
    r"\ballerg(?:ic|y|ies)(?: reactions?)?(?: (?:reactions? to|to:|from|with|like|such as|includ(?:e|es|ing))|:) ?(.+)|"
    r"\ballergic reactions? to (.+)|(?:^|\b(?:my|many|multiple|several|two|three|few|some|\d) )allerg(?:y|ies) (?!to|of|is|are)(.+)")
_LISTED = re.compile(r"\ballerg(?:y|ies|ens?) ?(?::|are|is|-) ?(.+)")
_AFTER_A_COMMA = re.compile(r"\ban allergy, ([^,]+)")
_CONDITION = re.compile(
    r"((?:[\w'-]+ ){0,2}[\w'-]+?) (?:se )?(?:ki )?"
    r"(?:allergy|allergic|allergies|intoleran(?:t|ce)|problem hai|dikkat hai|"
    r"(?:makes?|gives?) me (?:sick|ill|itch|hives|unwell|a rash))\b(?! (?:to|nahin?|nhi|info\w*|details?|list|page|reactions?)\b)"
)
_CANNOT_EAT = re.compile(
    r"\b(?:can't|cant|cannot|can not|unable to|not able to|not allowed to|shouldn't) "
    r"(?:eat|have|take|tolerate|digest) (.+)"
)
_NOT_EATEN = re.compile(r"^(.+?) nahi (?:kha|khaa|pi|pee) (?:sak|pa|paa)(?:ta|ti|te)\b")
_NEGATED = re.compile(
    r"\b(?:no|not|never|without|dont|none|nobody|neither|[a-z]+n't)\b(?: (?!and\b|so\b|as\b|because\b|since\b|aur\b)"
    r"[\w'-]+){0,6} ?$"
)
_NOT_A_FOOD = frozenset("""
    a an any anything the i i'm im am is are my me have has no none nothing not of to food foods some
    severe serious mild bad known other much too very really also nut-free certain nahi koi se ko hai
    main mein mujhe mera meri mere gone over cured better fine more longer now anymore
    it them those these this that
    all every each most kind kinds type types sort form forms thing things stuff product products dish dishes like with
    even little bit lot lots just only both many several multiple few two three maybe possibly fresh etc another
    son daughter wife husband mother father mom dad kid kids child baby brother sister friend
    many multiple several two three few get
    add update edit change check view show see save saved new already profile there in on
""".split())
# Words in dish names that a person can also be allergic to. The others, such as dosa, are always a dish.
_INGREDIENTS = frozenset("chicken mutton fish prawn crab egg rice quinoa millet lemon chocolate fruit sprout".split())
_OFTEN_MISSING = frozenset({"fish", "sesame", "mustard", "coconut"})  # No menu lists these allergens.
_DISH_WORDS = {word for name in DISH_NAMES for word in name} - _INGREDIENTS
_NOT_AN_ALLERGY = FILLERS | {"vegetarian", "vegan", "nonveg", "jain", "spicy", "mild", "sweet", "dessert", "chinese", "healthy"}
# "I'm vegetarian" holds for the whole chat, whatever the profile says. Friends and questions don't count.
_I_AM = re.compile(r"\b(?:i'm|im|i am|we are|we're|main|mai|mein|hum)\b (?:(?:an?|pure|strict(?:ly)?|completely|fully|shudh|both|all|also) )*"
                   r"(vegetarians?|veg|vegan|jains?|eggetarian|shakahari)\b")
_LEAVES_OUT = {"vegan": {"meat", "egg", "dairy"}, "eggetarian": {"meat"}, "jain": {"meat", "egg", "non-Jain food"}}
_MEATS = frozenset({"chicken", "mutton", "prawn", "crab", "fish", "shellfish"})
_FOR_NOW = re.compile(r"\b(?:today|tonight|aaj|right now|this time|for now)\b")
_FACT = re.compile(r"\b(?:there(?:'s| is| are| was)|it has|has|have|had|got) no\b")
_FINE_NOW = re.compile(
    r"^(?:actually |now |ok |okay )*(.+?) (?:is|are) (?:fine|ok|okay|allowed|alright)\b|"
    r"^(.+?) (?:chalega|chalegi|chalenge)\b|^(?:allow|include) (.+)"
)


def _clauses(text: str) -> list[str]:
    text = re.sub(r"\bintol+er[ae]n", "intoleran", MISSPELT.sub("allerg", text.casefold().replace("’", "'")))
    text = re.sub(r"\bse (?:mujhe|mujhko|hume|humko|mer[aei] \w+ ko) (?=(?:bahut |bhi )?allerg)", "se ", text)
    # "No allergies except peanuts" and "not allergic to anything but peanuts" both name one.
    text = re.sub(r"\b(?:to )?(?:anything |nothing )?(?:except|other than|apart from|anything but)"
                  r"(?: for)? ", ". allergic to ", text) if "allerg" in text else text
    return [" ".join(part.split()).strip(" ,") for part in _CLAUSE.split(text) if part.strip(" ,?")]


def _before_the_dish(part: str, first: bool) -> tuple[str, bool]:
    """Where the allergy ends and dinner begins: "peanuts, paneer butter masala please" is one allergy.

    Returns the part up to the dish they want, and whether there was one.
    """
    said = part.split()
    for at in range(len(said)):
        rest = words(" ".join(said[at:]))
        alone = len(rest) > 1 and only_allergens(rest[0]) and rest[1] not in _DISH_WORDS
        dish = any(rest[:len(name)] == list(name) for name in DISH_NAMES) or bool(rest) and (
            rest[0] in _DISH_WORDS and not alone or rest[0] in _NOT_AN_ALLERGY or rest[0] in _INGREDIENTS and not _DISH_WORDS.isdisjoint(rest[1:2]))
        if dish and not only_allergens(" ".join(said[at:])) and not (first and not at):
            return " ".join(said[:at]), True
    return part, False


def _listed(phrase: str, *, known_only: bool = False) -> set[str]:
    phrase = re.split(r"\b(?:please|want|order|under|for|suggest|find|give|show|because|which|that|"
                      r"what|can|i|today|tonight)\b", phrase.rstrip("?").replace("sea food", "seafood"), maxsplit=1)[0]
    result, wish = set(), False
    for n, part in enumerate(re.split(r",|/|&|\b(?:and|or|aur|ya|plus|as well as)\b", phrase)):
        if wish:
            break
        part = " ".join(word for word in part.split() if word not in _NOT_A_FOOD)
        part, wish = _before_the_dish(part, first=n == 0)
        words = part.split()
        names = foods(part)
        # "Paneer" is the dish when someone dislikes it and dairy when they are allergic.
        names = {"dairy" if name == "paneer" else name for name in names}
        known = names & (KNOWN_ALLERGENS | {"fish"})
        if known and "shell" not in words:
            known |= {word for word in words if word in _OFTEN_MISSING}  # "Fish prawns and eggs", said without commas.
        result |= known or (set() if known_only or len(words) > 3 else names)
    return {name for name in result if len(name) <= 40}


def _is_question(clause: str) -> bool:
    return bool(_QUESTION.search(clause)) and not _REQUEST.match(clause)


def _allergies(clause: str) -> set[str]:
    result = set()
    if re.search(r"\b(?:remove|delete|forget|clear)\b|\bused to be\b|\b(?:was|were) allergic\b", clause):
        return result  # Only the profile page can take an allergy away.
    for pattern in (_ALLERGIC_TO, _LISTED, ALLERGY_FIRST, _AFTER_A_COMMA, _SAID_OTHERWISE):
        if (match := pattern.search(clause)) and not _NEGATED.search(clause[:match.start()]):
            result |= _listed(match[match.lastindex], known_only=pattern in (ALLERGY_FIRST, _AFTER_A_COMMA, _SAID_OTHERWISE))
    for match in _CONDITION.finditer(clause):
        before = clause[:match.end(1)]
        if not _NEGATED.search(before[:before.rfind(" ") + 1]):
            words = [word for word in match[1].split() if word not in ("se", "ki")]
            # "Til aur rai se allergy" names two. In front of them can be anything.
            named = {word for n, word in enumerate(words, 1) if n == len(words) or words[n] in ("aur", "and")}
            known = _listed(match[1], known_only=True)
            if not known and not re.search(r"\bse\b", match[0]) and re.search(r"(?:problem|dikkat) hai$", match[0]):
                continue  # "Ek problem hai" is about the order.
            result |= known | (set() if known and len(named) < 2 else set().union(*map(_listed, named)))
            # "Egg, milk and nut allergies": the list goes on in front, as long as each word is an allergen.
            front, more = clause[:match.start()], set()
            while (last := re.search(r"([\w-]+)(?:,|/| &| and| aur| or| ya)?\s*$", front)) and (
                    named := foods(last[1]) & (KNOWN_ALLERGENS | _OFTEN_MISSING)):
                more, front = more | named, front[:last.start()]
            # The list starts with the person. "Rice with egg, peanut allergy" wants the egg.
            if re.search(r"(?:^|\b(?:have|has|got|an?|my|is|are|bad|severe|mujhe|mujhko|hume|humko|ko))\s*$", front):
                result |= more
    if match := _CANNOT_EAT.search(clause) or _NOT_EATEN.search(clause):
        result |= _listed(match[1], known_only=True)
    if re.search(r"\bco?eliac\b", clause) and not _NEGATED.search(clause[:clause.find("eliac")]):
        result.add("gluten")
    return result


def mentions_allergies(text: str) -> list[str]:
    """Allergies the person states as theirs. Only these change the saved profile."""
    result, before = set(), ""
    for clause in _clauses(text):
        temporary = _FOR_NOW.search(clause) and "allerg" not in clause
        if not temporary and (_FIRST_PERSON.search(clause) or not _is_question(clause)):
            result |= _allergies(clause)
        if (them := _TO_THEM.search(clause)) and not _NEGATED.search(clause[:them.end()]) and not _allergies(clause):
            # "Does it have peanuts? I'm allergic to them."
            known = KNOWN_ALLERGENS | _OFTEN_MISSING
            result |= ({*normalize_allergens([before]), *before.rstrip("?").split()} & known or parse(text).left_out & known)
        before = clause
    return sorted(result)


def exclusions(text: str) -> set[str]:
    """Foods to leave out of this chat. Anything unsure lands here and never on the profile.

    A stated allergy is not repeated here, because the profile already blocks it everywhere.
    """
    result = set()
    for clause in _clauses(text):
        if _is_question(clause):
            result |= _allergies(clause)
        elif not _FACT.search(clause) and not re.search(r"\b(?:no|not|n't|nahi|remove|delete|forget|clear)\b.*\ballerg", clause):
            result |= parse(clause).left_out
            # "I'm vegetarian, but my friend wants chicken" asks for chicken all the same.
            if (diet := _I_AM.search(clause)) and not _MEATS & set(words(parse(text).rest)):
                result |= _LEAVES_OUT.get(diet[1].rstrip("s"), {"meat", "egg"})
    return result - set(mentions_allergies(text))


def fine_again(text: str) -> set[str]:
    """Lift an earlier "no paneer". This can never remove an allergy from the profile."""
    result = set()
    for clause in _clauses(text):
        match = _FINE_NOW.search(clause)
        if match and "?" not in clause and not re.search(r"\b(?:no|not|nahi|nhi)\b", clause):
            for part in re.split(r",|\b(?:and|or|aur|ya)\b", next(filter(None, match.groups()))):
                result |= foods(" ".join(w for w in part.split() if w not in _NOT_A_FOOD))
        if re.search(r"\b(?:not|nahi) (?:an? )?(?:vegetarian|veg|vegan|jain|shakahari)\b", clause) and "?" not in clause:
            result |= {"meat", "egg", "non-Jain food"}
    return result | ({"meat"} if result & _MEATS else set())
