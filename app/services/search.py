import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import get_close_matches

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.geo import without_city
from app.guardrails import allergen_warning, avoided, normalize_allergens, unknown_allergens, words
from app.hindi import to_latin
from app.models import Dish, Restaurant, User
from app.services import common
from app.services.menu import dish_info, restaurant_info
from app.services.phrases import parse

# Words that say nothing about the food. The menu uses fewer than a hundred words, so any other word
# is taken for a dish nobody sells. Without this list "hi" would be one of those.
FILLERS = frozenset(words("""
    i me my we us add want would like to have get show find order please some something food a an the for
    under below above over within at most than up around budget rs rupee inr cost price cheap
    one two three four five six seven eight nine ten people person pax serving portion
    ek teen char chaar paanch panch chhe saat aath nau das extra couple dozen
    total altogether combined each head thing stuff surprise halka halki halke bhari
    sasta saste sasti sabse price priced expensive costly budget
    better rate rated rating top higher highest lower lowest cheaper cheapest faster fastest closest nearest compare versus vs
    breakfast lunch dinner meal snack brunch tonight today now and with from restaurant
    in on of or that which it is are am be can could you will do not nothing arrive deliver delivery
    minute min fast quick soon light nice good best tasty great any anything all else more too very
    thoda town place near nearby around office home party friend family team everyone dish item option suggest recommend whatever they there half full plate allergic allergy hungry
    kuch mujhe chahiye chaiye khana khane mein me ka ki ke hai ho do dedo karo batao accha acha aur ya
    se ko koi bhi hun hoon main mera meri mere beti beta wala wali wale isme kya de dena dijiye dikhao lao
    dalna daalna dalo khata khati khate khaate sakta sakti sakte cheez mat nahi nhi
    oh ah uh um hm hmm hey hi hello yo genie dear ok okay k yes yeah yep yup ya sure alright right cool perfect
    awesome lovely great thanks thank sorry wait well so then but because since if also again another other just
    only really actually basically honestly literally maybe perhaps possible possibly instead rather else
    think feel feeling mean meant know guess see look looking try let make made go going come craving crave
    fancy mood hungry starving famished bhookh bhook need love loved would should might may must shall did doe has
    had been was were did got give take bring send eat eating about mind never forget say said tell told idea kind
    sort type way day time last once every yet still quite don didn doesn isn won ahead what which where when why how who there here this these those them us our your
    yours his her she he its much many bit little lot enough big small simple proper decent usual same different
    new popular famous famou favourite favorite delicious yummy amazing filling heavy hot late early quick quickly
    asap urgent urgently immediately evening night afternoon morning noon later week weekend
    mom mum mummy mother dad papa father parent brother sister wife husband son daughter kid child children baby
    boss office colleague guest grandma grandpa friend uncle aunty m s d ll ve re t
    yaar bhai bhaiya arre are phir fir toh bas chalo chalega chalegi hi haan ji abhi jaldi aaj raat shaam subah
    dopahar liye yeh ye woh wo wahi hum humein hume hame humko tum aap apna apne kaise kitna kitne kahan kab
    milega milegi banao mangwa mangao mangwao bhejo bhej lagao plz pls zara thodi thoda matlab achhi acchi sahi
    badhiya mast lagi lag rahi raha rahe tha thi hoga hogi karna kar karke batana dikha sakte ghar mummy didi
    after before during while until upto open available address centre center city area location door doorstep home
    friendly safe main course star level per hour hr km least medium low between money value worth deal offer discount
    user customer person guest everybody somebody someone allergen severe serious condition doctor said fresh
    homemade authentic traditional typical local signature speciality specialty favourite classic crispy crunchy creamy
    juicy soft tender tangy savoury savory flavourful mouth taste flavour aroma protein calorie diet dietary nutrition
    nutritious weight gym energy flight train movie match exam work study break party birthday anniversary
    monsoon rain rainy cold winter summer weather sick unwell fever affordable reasonable pocket wallet student hostel eaten
    reach leave leaving start finish ready whole single double triple dozen piece serve server maximum minimum
    current currently moment meantime today tomorrow monday tuesday wednesday thursday friday saturday sunday
"""))
# "Delivered", "arriving", "highly" and "nicest" describe the food or the evening. These are the exceptions.
_DESCRIBES = re.compile(r"\w{2,}(?:ly|ing|ed|est)$")
_NAMES_FOOD = frozenset(("fried", "grilled", "pudding", "dumpling", "jelly", "spring", "seed", "bread", "wing"))
_MODIFIERS = {"veg", "vegetarian", "vegan", "eggless", "nonveg", "jain", "mild", "spicy"}
_SWEET = {"sweet", "meetha", "mitha", "mithai"}
_VENUE_NUMBER = re.compile(r"\b[a-z]+\s+(?:house|express|hub|junction|corner|co|darbar|"
                           r"kitchen|point|cafe)\s+\d+\b", re.I)


# What stands in for what. A city without biryani still has rice, and nobody here sells a burger.
_KINDS = tuple(frozenset(words(line)) for line in (
    "biryani rice khichdi thali pulao pulav",
    "dosa idli vada upma uttapam sambar",
    "paratha bhature roll dosa naan roti kulcha",
    "chaat puri bhel pav dabeli samosa vada",
    "pizza burger sandwich wrap taco fries pav roll dabeli",
    "noodle manchurian chilli kung schezwan pasta momo ramen",
    "curry dal makhani kadai butter rogan josh chettinad crab prawn korma kofta",
    "salad bowl quinoa sprouts khichdi soup",
    "dessert brownie custard gulab jamun rasmalai chikki cake ice cream kheer halwa jalebi chocolate sweet",
))
# Alone these name no dish. A city without dosas has no "masala dosa", whatever else has masala in it.
_WEAK = frozenset(("masala", "special", "large", "regular", "combo", "coastal"))
MAX_WISHES = 6
_VEG = {"veg", "vegetarian"}
_MEAT = frozenset(words("chicken mutton fish prawn crab egg meat keema lamb rogan josh"))
_CHEAPEST = re.compile(r"\b(?:cheapest|lowest price\w*|least expensive|sabse sast[aei]|sast[aei])\b")
_FASTEST = re.compile(r"\b(?:fastest|quickest|soonest|earliest|sabse jaldi)\b")
_OR = re.compile(r"[,/;|&+]|\b(?:and|or|aur|ya)\b")
_AND = re.compile(r"\b(?:and|aur|with|plus|along)\b|[,;&+\n]|(?<=[a-z]) (?=\d+ [a-z])")


def kinds(names: Iterable[str]) -> set[int]:
    """Which kinds of food these words belong to, such as rice dishes or sweets."""
    said = set(names)
    return {n for n, kind in enumerate(_KINDS) if said & kind}


@dataclass(frozen=True)
class Query:
    terms: set[str]
    wishes: list[set[str]]
    modifiers: set[str]
    left_out: set[str]
    max_price: int | None
    max_eta: int | None
    min_rating: float | None
    first: str | None  # "price" or "eta", when they asked for the cheapest or the fastest


def food_words(db: Session) -> set[str]:
    return {word for name in db.scalars(select(Dish.name).distinct()) for word in words(name)}


def _correct(terms: set[str], vocabulary: set[str]) -> set[str]:
    result = set()
    for word in terms:
        if len(word) >= 4 and word.isalpha() and word not in vocabulary:
            match = get_close_matches(word, vocabulary, n=1, cutoff=0.8)
            if match:
                word = match[0]
        result.add(word)
    return result


def _read(query: str) -> Query:
    text = re.sub(r"\bnon[\s_-]*veg(?:etarian)?\b", "nonveg", query.casefold())
    text = re.sub(r"\bhealth(?:ier|iest)\b", "healthy", text)
    text = re.sub(r"\b(?:teekh[aei]|tikh[aei]|chatpat[aei]|masaledar)\b", "spicy", text)
    text = re.sub(r"\b(?:less|not|nothing|non|kam)(?: too| very| so)?[\s_-]+spicy\b", "mild", text)
    first = "price" if _CHEAPEST.search(text) else "eta" if _FASTEST.search(text) else None
    phrases = parse(_CHEAPEST.sub(" ", text))

    def food(part: str) -> set[str]:
        return {"dessert" if word in _SWEET else word for word in words(part)
                if word not in FILLERS and not word.isdigit() and (word in _NAMES_FOOD or not _DESCRIBES.fullmatch(word))}

    found = food(phrases.rest)
    parts = [food(part) for part in _AND.split(phrases.rest)]
    wishes = []
    for wish in (part - _MODIFIERS for part in parts):
        if wish and wish not in wishes and len(wishes) < MAX_WISHES:
            wishes.append(wish)
    left_out, modifiers = set(phrases.left_out), found & _MODIFIERS
    if modifiers & _VEG and any(part & _MEAT and not part & _VEG for part in parts):
        # "Chicken biryani for me and something veg for my friend" is two wishes, not one vegetarian order.
        modifiers -= _VEG
        wishes += [{"veg"} for part in parts if part & _VEG and not part - _MODIFIERS][:1]
    if "spicy" in left_out:
        left_out.discard("spicy")
        modifiers.add("mild")
    if "vegan" in modifiers:
        modifiers.add("veg")
        left_out |= {"dairy", "egg"}
    if "eggless" in modifiers:
        left_out.add("egg")
    return Query(found - _MODIFIERS, wishes, modifiers, left_out, phrases.max_price, phrases.max_eta,
                 phrases.min_rating, first)


def _lower(*limits: int | None) -> int | None:
    return min((limit for limit in limits if limit is not None), default=None)


def _matches(rows, restaurants, terms, omitted, named):
    """Prefer food matches, then a venue name, then the most matching food words.

    At a place the shopper named, the food they named comes first. If it isn't sold there, the
    whole menu is offered and the caller says so.
    """
    direct, venues = [], []
    best = -1
    for dish in rows:
        restaurant = restaurants[dish.restaurant_id]
        dish_words = {*words(dish.name), dish.id.casefold()}
        cuisine = set(words(restaurant.cuisine))
        if omitted & cuisine or avoided(omitted, dish.tags, dish.name):
            continue
        if named or terms <= {*words(restaurant.name), restaurant.id.casefold()}:
            venues.append((dish, "restaurant_name"))
        hits = terms & (dish_words | cuisine)
        score = len(hits)
        if terms and not (hits - _WEAK or hits == terms):
            continue
        if score > best:
            best = score
            direct.clear()
        if score == best:
            direct.append((dish, "dish" if terms <= dish_words else "cuisine"))
    if named:
        return (direct, best < len(terms)) if terms and direct else (venues, bool(terms))
    if venues and best < len(terms):
        return venues, False
    return direct, bool(direct) and best < len(terms)


def _wanted_together(rows, restaurants, wishes, omitted) -> dict[str, tuple[int, str]]:
    """For "two dosas and an idli": which of the wishes each dish answers, by dish id."""
    found = {}
    for n, wish in enumerate(wishes):
        if wish == {"veg"}:
            found |= {dish.id: (n, "dish") for dish in rows
                      if dish.veg_type == "veg" and dish.id not in found and not avoided(omitted, dish.tags, dish.name)}
            continue
        for dish, matched_on in _matches(rows, restaurants, wish, omitted, False)[0]:
            if matched_on != "restaurant_name":
                found.setdefault(dish.id, (n, matched_on))
    return found


def _alternatives(db: Session, user: User, rows, venues, wanted: list[set[str]], terms: set[str],
                  omitted: set[str], max_price: int, max_eta: int | None) -> list[dict]:
    """Same cuisine first, then shared food words, the same kind of food, the nearest kitchen. Limits never relax."""
    terms = terms - _WEAK or terms
    menu = db.execute(select(Dish.name, Restaurant.cuisine).join(Restaurant).distinct())
    cuisines = {cuisine for name, cuisine in menu
                if any(kind <= set(words(cuisine)) for kind in wanted)
                or (terms and terms <= {*words(name), *words(cuisine)})}
    choices = []
    for dish in rows:
        venue = venues[dish.restaurant_id]
        distance, travel = common.journey(user, venue)
        if dish.price > max_price or (max_eta is not None and dish.prep_minutes + travel > max_eta):
            continue
        if avoided(omitted, dish.tags, dish.name) or common.unsafe_reasons(user, dish):
            continue
        named = set(words(dish.name))
        rank = (venue.cuisine not in cuisines, -len(terms & named), not kinds(terms) & kinds(named), distance,
                -dish.rating, dish.price, dish.id)
        choices.append((rank, dish, venue, distance, travel))
    result, seen = [], set()
    for _, dish, venue, distance, travel in sorted(choices, key=lambda choice: choice[0]):
        name = dish.name.partition(" (")[0]
        if name not in seen and len(result) < 3:
            seen.add(name)
            result.append({
                **dish_info(user, dish, travel), "restaurant_id": venue.id,
                "restaurant_name": venue.name, "cuisine": venue.cuisine,
                "distance_km": round(distance, 2),
            })
    return result


def search_restaurants(
    db: Session,
    user_id: int,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_dish_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    include_closed: bool = False,
    limit: int = 10,
) -> dict:
    user = common.load_user(db, user_id)
    at = common.now()
    query, cuisine = without_city(to_latin(query or ""), user.city), cuisine and to_latin(cuisine)
    cuisine_words = {w for name in db.scalars(select(Restaurant.cuisine).distinct())
                     for w in words(name)}
    asked = {"dessert" if word in _SWEET else word for word in words(cuisine or "")}
    # "Chinese or South Indian" is two cuisines, and a kitchen has one.
    kinds_asked = [kind for part in _OR.split((cuisine or "").casefold())
                   if (kind := _correct({"dessert" if word in _SWEET else word for word in words(part)} - FILLERS, cuisine_words))]
    wanted = set().union(*kinds_asked)
    known = food_words(db)
    if wanted and not wanted & cuisine_words and wanted <= known | _MODIFIERS:
        # Assistants put a diet or a dish here too, such as "Vegetarian" or "Dosa". Read it as the request.
        query, cuisine, asked, wanted, kinds_asked = f"{query} {cuisine}".strip(), None, set(), set(), []
    # Numbered venues are literal lookups. Never substitute a similar name.
    named = _VENUE_NUMBER.search(query)
    # "masala dosa from Masala Point 100" asks for a dosa. The words in the place's name are not food.
    read = _read(f"{query[:named.start()]} {query[named.end():]}" if named else query)
    modifiers = read.modifiers
    # Saved allergies are counted below, so the reply can say how many dishes they ruled out.
    omitted = (read.left_out | common.chat_exclusions(db)) - set(normalize_allergens(user.allergens))
    max_price = _lower(max_dish_price, read.max_price)
    max_eta = _lower(max_eta_minutes, read.max_eta)
    min_rating = max((rating for rating in (min_rating, read.min_rating) if rating is not None), default=None)

    everywhere = {r.id: r for r in db.scalars(
        select(Restaurant).where(func.lower(Restaurant.city) == user.city.lower()))}
    in_city = {rid: r for rid, r in everywhere.items() if min_rating is None or r.rating >= min_rating}
    # The place the shopper named, whatever cuisine an assistant guessed from its name.
    venue = next((r for r in everywhere.values() if set(words(named[0])) <= set(words(r.name))),
                 None) if named else None
    candidates = in_city
    if named:
        candidates, cuisine, wanted, kinds_asked = {rid: r for rid, r in in_city.items() if r is venue}, None, set(), []
    elif cuisine and (wanted or not asked):
        candidates = {rid: r for rid, r in in_city.items()
                      if any(kind <= set(words(r.cuisine)) for kind in kinds_asked)}

    dishes = select(Dish).where(Dish.restaurant_id.in_(in_city.keys()))
    if "mild" in modifiers:
        max_spice = _lower(2, max_spice)
    elif "spicy" in modifiers:
        min_spice = max(3, min_spice or 0)
    if "jain" in modifiers:
        dishes = dishes.where(Dish.jain_friendly.is_(True))
    if "nonveg" in modifiers:
        dishes = dishes.where(Dish.veg_type == "nonveg")
    if veg_only or modifiers & {"veg", "vegetarian"}:
        dishes = dishes.where(Dish.veg_type == "veg")
    if min_spice is not None:
        dishes = dishes.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        dishes = dishes.where(Dish.spice_level <= max_spice)

    city_rows = list(db.scalars(dishes.order_by(Dish.prep_minutes, Dish.price, Dish.id)))
    rows = [dish for dish in city_rows if dish.restaurant_id in candidates]
    terms = _correct(read.terms, cuisine_words | known)
    menu_words = cuisine_words | known
    wishes = [wish for wish in (_correct(wish, menu_words) for wish in read.wishes) if wish & menu_words]
    matches, partial = _matches(rows, candidates, terms, omitted, bool(named))
    together = _wanted_together(rows, candidates, wishes, omitted) if len(wishes) > 1 else {}
    if len({n for n, _ in together.values()}) > 1:
        # Several dishes for one cart. Each is looked for by itself, at the same place.
        matches = [(dish, together[dish.id][1]) for dish in rows if dish.id in together]
        partial = False
    else:
        together = {}
    # "Masala dosa" is also in "Mysore Masala Dosa". The dish called exactly that comes first.
    exact = wishes if together else [terms]
    matches.sort(key=lambda match: (set(words(match[0].name.partition(" (")[0])) not in exact,
                                    match[0].price if read.first == "price" else 0))
    # Do not substitute a namesake restaurant for a food absent in this city.
    if matches and not named and matches[0][1] == "restaurant_name":
        if terms <= cuisine_words or terms <= known:
            matches = []

    results, shown, cheapest = {}, set(), None
    excluded = {"ALLERGEN_CONFLICT": 0, "DIET_CONFLICT": 0, "RESTAURANT_CLOSED": 0}
    closed = {rid for rid, r in in_city.items() if common.serviceability(user, r, at)}
    for dish, matched_on in matches:
        r = candidates[dish.restaurant_id]
        distance, travel = common.journey(user, r)
        if max_eta is not None and dish.prep_minutes + travel > max_eta:
            continue
        over_price = max_price is not None and dish.price > max_price
        if not include_closed and r.id in closed:
            excluded["RESTAURANT_CLOSED"] += not over_price
            continue
        info = dish_info(user, dish, travel)
        if not info["safe_for_you"]:
            for code in info["unsafe_reasons"]:
                if code in excluded:
                    excluded[code] += not over_price
            continue
        if over_price:
            if cheapest is None or dish.price < cheapest.price:
                cheapest = dish
            continue
        choice = (r.id, together[dish.id][0] if together else dish.name.partition(" (")[0].casefold())
        if choice in shown:
            continue
        if r.id not in results:
            results[r.id] = {
                **restaurant_info(r, distance, at),
                "eta_minutes": info["eta_minutes"],
                "matched_on": "cuisine" if cuisine and not terms else matched_on,
                "matching_dishes": [],
            }
        suggestions = results[r.id]["matching_dishes"]
        if len(suggestions) < max(3, len(wishes)):
            suggestions.append(info)
            shown.add(choice)

    asked_first = {"price": lambda r: r["matching_dishes"][0]["price"], "eta": lambda r: r["eta_minutes"]}
    rank = asked_first.get(read.first, lambda r: 0)
    ranked = sorted(results.values(), key=lambda r: (rank(r), -r["rating"], r["eta_minutes"], r["id"]))
    most = max((len(r["matching_dishes"]) for r in ranked), default=0)
    if together and most > 1:
        ranked = [r for r in ranked if len(r["matching_dishes"]) == most]
    # A shopper who named a place should hear about that place, not about the city.
    where = f"at {venue.name}" if venue else f"in {user.city}"
    note = None
    if partial:
        found = {word for dish, _ in matches
                 for word in (*words(dish.name), *words(candidates[dish.restaurant_id].cuisine))}
        missing = ", ".join(sorted(terms - found)[:5]) or "every word together"
        # Basic mode shows this to the shopper, and an outside assistant decides by it.
        note = f"No dish {where} matched {missing}. These are the closest matches, not the same thing."
    elif together and ranked and most < len(wishes):
        note = (f"No place {where} can bring all of these to you in one order. These have {most} of the {len(wishes)}."
                if most > 1 else
                f"No place {where} can bring these together, and one order comes from one restaurant.")
    alternatives = []
    if not ranked:
        reasons = []
        if excluded["ALLERGEN_CONFLICT"]:
            reasons.append(f"your allergens ({', '.join(normalize_allergens(user.allergens)).replace('_', ' ')})")
        if excluded["DIET_CONFLICT"]:
            reasons.append(f"your {user.diet} diet")
        if excluded["RESTAURANT_CLOSED"]:
            reasons.append("closed restaurants")
        note = f"No matching dishes {where} with these filters."
        if food := (terms | wanted) - _WEAK:
            sold = db.execute(select(Dish.name, Restaurant.cuisine).join(Restaurant)
                              .where(Restaurant.id.in_(everywhere.keys())).distinct())
            if not any(food & {*words(name), *words(kind)} for name, kind in sold):
                note = f"No place {where} sells that."
        if named and not venue:
            note = f"Restaurant {named[0]} was not found in {user.city}."
        elif venue and venue.id not in candidates:
            note = f"{venue.name} is rated {venue.rating}, below the {min_rating} you asked for."
        elif venue and venue.id in closed and not include_closed:
            note = f"{venue.name} is closed right now."
        elif cheapest:
            note = (f"Nothing{f' {where}' if venue else ''} matches at ₹{max_price} or less. "
                    f"The cheapest is {cheapest.name} at ₹{cheapest.price}.")
        elif reasons:
            note = f"No available matches {where} due to " + ", ".join(reasons) + "."
        if omitted:
            note += f" Left out as asked: {', '.join(sorted(omitted)).replace('_', ' ')}."
        open_rows = [dish for dish in city_rows if dish.restaurant_id not in closed]
        limit_price = _lower(max_price, user.budget)
        # Another dish from the same kitchen first, when it is one they named and it is open.
        same_place = [dish for dish in open_rows if dish.restaurant_id in candidates] if venue else []
        for choices in (same_place, open_rows):
            alternatives = alternatives or _alternatives(
                db, user, choices, in_city, kinds_asked, terms, omitted, limit_price, max_eta)
        if venue and alternatives and alternatives[0]["restaurant_id"] != venue.id:
            note += " These are from other restaurants."
        if not alternatives and not cheapest and max_price is not None:
            safe = [dish for dish in open_rows if not common.unsafe_reasons(user, dish)
                    and not avoided(omitted, dish.tags, dish.name)
                    and (max_eta is None or dish.prep_minutes + common.journey(user, in_city[dish.restaurant_id])[1] <= max_eta)]
            if safe:
                choice = min(safe, key=lambda dish: (dish.price, dish.id))
                note += f" Nothing safe fits ₹{max_price}. The cheapest safe dish, {choice.name}, costs ₹{choice.price}."
    if unknown := unknown_allergens(user.allergens):
        # "Safe for you" can only be said about the allergens a menu lists.
        note = f"{note} {allergen_warning(unknown)}" if note else allergen_warning(unknown)
    return {"restaurants": ranked[:max(0, limit)], "excluded": excluded,
            "alternatives": alternatives, "note": note}


def dishes_by_id(db: Session, user_id: int, ids: Iterable[str]) -> list[dict]:
    """Dishes from an earlier answer, checked again: an allergy or a closing time may have come in between."""
    user, at, found = common.load_user(db, user_id), common.now(), []
    for dish, venue in db.execute(select(Dish, Restaurant).join(Restaurant).where(Dish.id.in_(list(ids)))):
        info = dish_info(user, dish, common.journey(user, venue)[1])
        if info["safe_for_you"] and not common.serviceability(user, venue, at):
            found.append({"restaurant_name": venue.name, **info})
    return found


def names_food(db: Session, message: str) -> bool:
    """The sentence has a dish, a cuisine, a diet or a limit that a search can use as it is."""
    read = _read(message)
    if read.modifiers or read.max_price or read.max_eta or read.first:
        return True
    known = food_words(db) | {word for name in db.scalars(select(Restaurant.cuisine).distinct())
                              for word in words(name)}
    return bool(_correct(read.terms, known) & known or _VENUE_NUMBER.search(message))


def undecided(message: str) -> bool:
    """Nothing in the sentence says what to eat, such as "something nice"."""
    read = _read(message)
    return not (read.terms or read.modifiers or read.max_price or read.max_eta or read.first)
