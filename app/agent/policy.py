"""Language checks applied independently of model output."""

import re
from collections.abc import Iterable

_YES = (r"yes+|yeah|yea|yep|yup|yess?ir|yse|ya|y|confirm(?:ed)?|haa*n?|haanji|hanji|ha ji|"
        r"place (?:it|(?:the |my )?order)|order (?:it|kar ?do|karo|place kar ?do|now)|go ahead|proceed|do it|"
        r"let ?s do it|go for it|book it|send it|kar ?do|kar dijiye|(?:confirm|place|book) (?:karo|kar ?do)|"
        r"mang(?:a|wa) (?:do|lo)|bhej do|theek hai|thik hai|हाँ|हां|ठीक है|कर दो|yes order|"
        r"(?:confirm|place|book) (?:my|this) order|please order|kar de|kr ?do|i confirm|"
        r"(?:haan|han|ha) (?:(?:mujhe|yeh?|yah|yahi|ab bhi|abhi bhi|order) )*(?:chahiye|karna hai)|"
        r"(?:yes|haan) (?:again|dobara|(?:ph|f)ir se)|(?:again|dobara|(?:ph|f)ir se) (?:yes|haan)")
# "Kar do na" asks nicely. "Confirm na karo" means don't.
# These may stand beside a yes. Alone they are not one: "I want it" may still be about the list above.
_POLITE = (r"i do|i want (?:it|this)|boss|madam|genie|bhaiya|arre|jaldi(?: se)?|definitely|of course|"
           r"please|pls|plz|oh|sir|ji|bhai|yaar|bro|thanks|thank you|thx|now|the|order|it|na(?! kar)|karo|pakka|bilkul|जी|"
           r"ok(?:ay)?|sure|great|perfect|cool|fine|alright|accha|acha|chalo|correct|absolutely|"
           r"that ?s (?:it|all|right|correct|fine)|that works|works for me|(?:all|looks|sounds) (?:good|right|fine)")
_PLAIN_YES = re.compile(rf"(?:(?:{_POLITE}) )*(?:{_YES})(?: (?:{_YES}|{_POLITE}))*")
# Made of yes words, and still not a yes. "Na" is friendly only at the end ("kar do na"). Anywhere else it means
# don't ("na confirm karo"). "Haan ya na" asks yes or no, "ha ha" laughs, and "y now" and "bro y" want to know why.
# "Theek hai na" and "confirm na" ask whether it is all right.
_NOT_A_YES = re.compile(r"\bna\b(?!(?: (?:please|pls|plz|ji|bhai|yaar|bro|sir))*$)|\S ya\b|^ya (?:na|ha)|\bhaa? haa?\b|^y .|\S y\b|"
                        r"\b(?:(?:theek|thik) hai|confirm(?:ed)?) na\b")
# Friendly noises that are not worth spending money on. Genie shows the preview again.
_WEAK_YES = re.compile(
    r"(?:ok(?:ay)?|k|sure|fine|cool|great|perfect|nice|good|alright|hmm+|accha|acha|done|"
    r"sounds good|looks good|👍|👌|please)(?: (?:ok(?:ay)?|sure|thanks|please|👍|👌))*"
)
_HINGLISH = re.compile(
    r"\b(?:haan|han|ji|kuch|mujhe|chahiye|nahi|nhi|bina|karo|batao|kar do|theek|kya|"
    r"mungfali|moongphali|doodh|kaju|bhai|yaar|hai|mein|aur|do na|mera|meri|wal[aei]|dikhao|"
    r"pehl[aei]|dusr[aei]|teesr[aei]|bagair|teekh[aei]|meetha|kitn[aei]|hua|hoga|khila(?:o|do)|"
    r"khana|khaana|hata|rakh|manga(?:o|do)|nahin|thoda|zyada|yeh|woh|wahi)\b|[\u0900-\u097f]", re.I,
)
_ENGLISH = re.compile(r"\b(?:the|please|is|are|what|which|how|i|my|want|show|add|remove|with|can|for|and|to|of|"
                      r"something|order|give|make|it|not|any)\b", re.I)
_SECRET = re.compile(r"(?<![\w-])(?:[\w-]{43}|bill_[a-z2-9]{16})(?![\w-])", re.ASCII)  # Tokens and bill ids.


def _plain(text: str) -> str:
    said = " ".join(re.sub(r"[.,!।🙏😊🙂😋]+", " ", text.casefold().replace("’", "'").replace("'", " ")).split())
    return re.sub(r"([a-z])\1{2,}", r"\1", said)  # "Yesss" and "haaaan" are only louder.


def _is_only(pattern: re.Pattern, said: str) -> bool:
    """The whole message, and a short one. These patterns try every way to cut a sentence into phrases, so a long
    "ok ok ok ... hello" would keep the server busy for hours."""
    return said.count(" ") < 12 and bool(pattern.fullmatch(said))


def is_yes(text: str) -> bool:
    """Only yes and place-the-order words. An edit, a condition or a question is a no."""
    said = " ".join(re.sub(r"[👍👌❤️😀😄😁😂🤣😅😍🥰🤤🔥✅💯🎉🏻-🏿]|:-?\)", " ", _plain(text)).split())
    return _is_only(_PLAIN_YES, said) and not _NOT_A_YES.search(said) and not is_no(text)


def is_unsure(text: str) -> bool:
    """Yes words that don't add up to a yes, such as "haan ya na" or "ha ha". The bill is shown again."""
    said = _plain(text)
    return _is_only(_PLAIN_YES, said) and bool(_NOT_A_YES.search(said)) and not is_no(text)


_NOT_NOW = (r"no+|nope|nah|(?<!karo )(?<!order it )na|nahi+|nhi|nahin|cancel|cancel (?:it|this|that)|stop|wait|hold on|hang on|ruko?|ruk ja(?:o)?|"
            r"not (?:now|yet|this|that|today)|never ?mind|leave it|forget it|rehne do|mat (?:karo|karna|bhejo)|"
            r"(?:do not|don ?t|dont) (?:order|place|confirm|do|send)(?: (?:it|this|that|anything|the order|yet|now))*|"
            r"(?:order )?mat karo|(?:(?:order|confirm|place|book) ){1,2}(?:na|mat|nahi) kar(?:o|na|iye|en)|"
            r"(?:order )?cancel (?:kar ?do|kar dijiye|kar dena)|नहीं|रुको|मत करो|"
            r"(?:order )?(?:na|mat|nahi) (?:order|confirm|place|book|bhej|manga)(?: (?:karo|karna|kar|do|dena|o))*|"
            r"(?:mujhe )?nahi chahiye|abhi (?:nahi|mat karo|mat bhejo|rehne do)|mat mangao|baad mein|"
            r"(?:not right|maybe) (?:now|later)|later|i changed my mind|i don ?t want (?:it|this)")
_PLAIN_NO = re.compile(rf"(?:(?:oh|ok(?:ay)?|sorry|actually|please|{_POLITE}) )*(?:{_NOT_NOW})"
                       rf"(?: (?:{_NOT_NOW}|{_POLITE}|sorry|actually|a (?:sec|second|minute|moment)))*")


def is_no(text: str) -> bool:
    """The whole message turns the bill down. "No, I want Chinese" goes on, so it is not one of these."""
    said = _plain(text)
    return _is_only(_PLAIN_NO, said) or bool(re.fullmatch(r"(?:please )?(?:don t|dont)(?: please)?", said))


def is_weak_yes(text: str) -> bool:
    return _is_only(_WEAK_YES, _plain(text))


_ASKS_BILL = re.compile(
    r"(?:(?:please|pls|ok|okay|now|so|just|can i|can you|could you|let me|let s|lets|i want to|i d like to) )*"
    r"(?:check ?out|(?:review|preview|finish|complete|place|finali[sz]e)(?: (?:my|the|this))? (?:order|cart)|"
    r"(?:show|see|view|open|give|get)(?: me)?(?: my| the)? (?:bill|total|cart|order summary)|"
    r"(?:my |the )?(?:bill|total)|what (?:s|is) (?:my|the) (?:bill|total)|"
    r"how much (?:is|s|will) (?:it|this|that|my order|the order|the total|my total|the bill|everything)"
    r"(?: be| come to)?(?: in total| altogether)?|"
    r"what (?:s|is|do i have|have i got) in (?:my|the) cart|whats in (?:my|the) cart|what am i ordering|"
    r"(?:cart|order) (?:mein |me )?kya (?:kya )?hai|(?:(?:total|sab) kitn[ae] (?:hai|hoga)|kitn[ae] (?:hua|hue|ho gaya))|"
    r"(?:bill|total|cart) (?:dikhao|dikha do|batao|bata do|kitna hai|kitna hua|kitna hoga|kitna ho gaya))"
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


def points_at_the_list(text: str) -> bool:
    """"The first one and a coke" picks from the list and wants something else besides."""
    return bool({word for word in _PLACES if word.isalpha()} & set(re.findall(r"[a-z]+", text.casefold())))


_SUPERLATIVES = {"price": "cheapest|sabse sast[aei]", "eta_minutes": "fastest|quickest|sabse jaldi",
                 "spice_level": "mildest|least spicy|sabse kam (?:teekh[aei]|spicy)"}
_MOST = re.compile(
    r"(?:(?:please|ok|okay|yes|haan|i ll|i will|add|order|get|take|have|pick|choose|go with|give me|just) )*(?:the )?(?:"
    + "|".join(f"(?P<{key}>{said})" for key, said in _SUPERLATIVES.items())
    + r"|(?P<last>last|aakhri))(?: (?:one|option|dish|wa{1,2}l[aei]))?(?: (?:please|pls|ji|bhai|yaar|dedo|de do|then))*")


_COUNT = r"(\d{1,2}|" + "|".join([*_AMOUNTS, "char", "six", "seven", "eight", "nine", "ten"]) + r")"
_COUNTS = _AMOUNTS | {"char": 4, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_PORTIONS = re.compile(
    rf"\bfor {_COUNT}(?: (?:people|persons|pax|of us|friends))?(?= |$)(?! (?:rs|rupees?|min\w*|hours?|days?))|"
    rf"\b{_COUNT} (?:people|persons|portions?|plates?|servings?|log|logon)\b|"
    rf"^(?:please )?(?:order|get|need|want|add)(?: me| us)? {_COUNT} (?!(?:of|or|with|under|rs|rupees?|min\w*|more)\b)")
_FOR_ONE = re.compile(r"\b(?:for me|for myself|just me|mere liye)\b")


def portions(text: str) -> int | None:
    """The 2 in "biryani for two", the 10 in "order 10 paneer biryanis". None when no number is said."""
    text = _plain(text)
    if match := _PORTIONS.search(text):
        said = next(filter(None, match.groups()))
        number = _COUNTS.get(said) or int(said)
        return number if 1 <= number <= 20 else None
    return 1 if _FOR_ONE.search(text) else None


def pick_most(text: str) -> str | None:
    """"The cheapest one" and "the last one", when that is all the message says. Names what to compare."""
    match = _MOST.fullmatch(" ".join(re.sub(r"[\W_]+", " ", text.casefold()).split()))
    return match.lastgroup if match else None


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
_ON_THE_BILL = re.compile(r"₹|\b(?:cart|total|order|bill|fees?|deliver\w*|pay\w*)\b|कुल", re.I)


def _asks_for_yes(sentence: str) -> bool:
    said = " ".join(re.sub(r"[\W_]+", " ", sentence.casefold()).split())
    if _ANOTHER_CHANGE.search(said):
        return False
    return bool(_ASKS_YES.search(said) and _TO_ORDER.search(said)
                or _OFFERS_TO_PLACE.search(said) or _DEVANAGARI_YES.search(sentence))


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?।])\s+|\n+", text) if part.strip()]


def one_question(text: str) -> tuple[str, str]:
    """The text with only its first question, and that question. Whatever is not a question stays."""
    first, kept = "", []
    for part in re.findall(r".+?(?:[.!?।](?:\s+|$)|\n+|$)", text, re.S):
        if part.rstrip().endswith("?"):
            if first:
                continue
            first = part.strip()
        kept.append(part)
    return "".join(kept).strip(), first


def asks_for_yes(text: str) -> bool:
    """The text asks the shopper to approve an order. Only a bill may do that."""
    return any(map(_asks_for_yes, _sentences(text)))


_ASKS = re.compile(r"[\s,;–—-]*\b(?:(?:so|and|but|or) )?(?:would you|shall (?:i|we)|should (?:i|we)|do you|did you|are you|is (?:that|this|it)|"
                   r"can (?:i|you)|could (?:i|you)|may i|which|what|how (?:about|many|much)|want|kya|chalega|theek hai|(?:ok(?:ay)?|right|sure)(?=\?))\b", re.I)
_ALLERGEN = re.compile(r"\b(?:allerg\w*|peanuts?|nuts?|cashews?|dairy|milk|lactose|gluten|wheat|soya?|eggs?|shellfish|prawns?|"
                       r"moongfali|mungfali|moongphali|doodh|anda|kaju)\b|एलर्जी|मूंगफली|दूध|अंडा", re.I)
_NEWS = re.compile(r"\b(?:left (?:\w+ ){0,3}out|(?:another|different) (?:restaurant|place)|doosre restaurant|could(?:n.t| not) (?:add|find|get)|schedul\w*|profile page)\b", re.I)


def _statement(part: str) -> str:
    """Under a bill there is one question, and a yes answers it. A second one would get the same yes."""
    if not part.rstrip().endswith("?") or _ALLERGEN.search(part):
        return part
    asks = _ASKS.search(part)
    head = part[:asks.start()] if asks else part.rpartition(",")[0]
    return f"{head}." if head else ""


def beside_the_bill(text: str) -> str:
    """What the text says that the bill under it does not."""
    def news(part):
        return "₹" not in part and (_ALLERGEN.search(part) or _NEWS.search(part))

    return " ".join(said for part in _sentences(text)
                    if not (claims_placement(part) or not news(part) and (_asks_for_yes(part) or _ON_THE_BILL.search(part)))
                    and (said := _statement(part)))


def hinglish(text: str, earlier: Iterable[str] = ()) -> bool:
    """"2" and "ok" belong to no language, so they take the one the shopper used last."""
    for said in (text, *earlier):
        if _HINGLISH.search(said):
            return True
        if _ENGLISH.search(said):
            return False
    return False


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
_NOT_YET = re.compile(r"\b(?:not|never|nothing|isn t|wasn t|hasn t|haven t|didn t|won t|can t|cannot|if|would|"
                      r"no (?:new )?(?:order|orders|food|payment)|don t(?! worry)|can|could|"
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


def may_cancel_sentence(order: dict, hindi: bool) -> str:
    if order["can_cancel"]:
        return ("Haan, abhi cancel ho sakta hai. \"Cancel my order\" bolein." if hindi else
                "You can still cancel it. Say \"cancel my order\".")
    return "Ab yeh cancel nahi ho sakta." if hindi else "It can't be cancelled any more."


_SHOWS = re.compile(
    r"\b(?:here (?:are|is|s)|these are|this is|these (?:dishes|options|picks)|pick one|i found (?:these|this)|"
    # "The mildest is first, with two other choices", "I've picked milder options; the first is light"
    r"(?:is|are|comes) first|the first (?:(?:one|dish|option|pick) )?(?:is|s|has|fits|comes|looks)|"
    r"(?:picked|chose|chosen|found|listed) (?:\w+ ){0,3}(?:options|choices|dishes|picks|ones))\b")


def shows_nothing(text: str, dishes: Iterable[str]) -> bool:
    """"These are the cheapest" with no list under it and none of the dishes named."""
    said = " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())
    return bool(_SHOWS.search(said)) and not any(name.casefold() in text.casefold() for name in dishes)


def without_claims(text: str) -> str:
    """The text without the sentences that say an order exists."""
    rest = " ".join(part for part in _sentences(text) if not claims_placement(part))
    return "" if claims_placement(rest) else rest


_MISLEADS = re.compile(
    # "I can't place the order here."
    r"\b(?:can t|cannot|can not|unable to|not able to|couldn t)\b.{0,30}\b(?:place|submit|complete|finali[sz]e)\b.{0,20}\border|"
    r"\border(?:ing)? (?:placement|tool)\b.{0,20}\b(?:not|isn t|unavailable)\b|"
    # "I'll place the order now", "placing your order", "complete the payment when prompted"
    r"\b(?:i|we) (?:ll|will|am|m|are|re)(?! not)(?: now| just)? (?:plac\w+|submit\w*|process\w*|send\w*)\b.{0,20}\border|"
    r"^(?:placing|submitting|processing) (?:your|the)\b.{0,20}\border|"
    r"\b(?:complete|make|finish) (?:the |your )?payment\b|\bpayment (?:link|page|prompt)\b")


def misleads_about_ordering(text: str) -> bool:
    """The model has no way to order. At times it says that nobody can, or that it is about to."""
    return any(_MISLEADS.search(" ".join(re.sub(r"[\W_]+", " ", part.casefold()).split())) for part in _sentences(text))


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


_OLDER = re.compile(r"\b(?:my|mera|meri|last|previous|earlier|old|older|first|pehl[aei]|puran[aei])\b")


def cancels_the_bill(message: str) -> bool:
    """"Cancel it" under an open bill means the bill, not the dinner that is already on its way."""
    return wants_cancel(message) and not _OLDER.search(message.casefold())


def wants_cancel(message: str) -> bool:
    """An instruction to cancel. Negations and questions about cancelling do not count."""
    text = message.casefold().replace("’", "'")
    return bool(re.search(r"\b(?:cancel|radd)\b", text)) and not re.search(
        r"\b(?:not|never|don't|dont|mat|nahin?|nhi|nai|na (?:kar\w*|ho\w*)|can i|could i|may i|should i|what|how|if|when|why|"
        r"am i|is it|is there|where is|who can|will it|did|does|do you|kaise|agar|sakt[aei]|hoga|jayega|cancel (?:ho )?(?:gaya|hua)|"
        r"cancel (?:button|option|later)|possible|policy|fee|charges?|allowed)\b|^kya\b|\bcancel\b.*\bkya\b", text)
