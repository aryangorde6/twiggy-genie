"""Hindi and Hinglish, in either script. A phone that listens in Hindi writes मूंगफली, not mungfali."""

import pytest

from app.agent import policy
from app.agent.llm import Reply, ScriptedModel
from app.agent.preferences import exclusions, mentions_allergies
from app.guardrails import KNOWN_ALLERGENS, normalize_allergens
from app.hindi import to_latin
from app.services.phrases import parse
from app.services.search import search_restaurants
from tests.test_genie import count_orders, data, prepare, run
from tests.test_transactions import sessions as sessions

# What was said in Latin letters, and the same words as a phone writes them.
ALLERGIES = [
    ("mujhe mungfali se allergy hai", "मुझे मूंगफली से एलर्जी है", ["peanut"]),
    ("mujhe mungfali aur doodh se allergy hai", "मुझे मूँगफली और दूध से एलर्जी है।", ["dairy", "peanut"]),
    ("mujhe ande se allergy hai", "मुझे अंडे से एलर्जी है", ["egg"]),
    ("mujhe gehun se allergy hai", "मुझे गेहूं से एलर्जी है", ["gluten"]),
    ("mujhe soyabean se allergy hai", "मुझे सोयाबीन से एलर्जी है", ["soy"]),
    ("meri beti ko kaju se allergy hai", "मेरी बेटी को काजू से एलर्जी है", ["tree_nut"]),
    ("doodh se problem hai", "दूध से प्रॉब्लम है", ["dairy"]),
    ("mujhe til se allergy hai", "मुझे तिल से एलर्जी है", ["til"]),
    ("mujhe til aur mungfali se allergy hai", "मुझे तिल और मूंगफली से एलर्जी है", ["peanut", "til"]),
    ("main jhinga nahi kha sakta", "मैं झींगा नहीं खा सकता", ["shellfish"]),
]
NOTHING_SAVED = [
    ("mujhe koi allergy nahi hai", "मुझे कोई एलर्जी नहीं है"),
    ("mujhe mungfali se allergy nahi hai", "मुझे मूंगफली से एलर्जी नहीं है"),
    ("kya isme mungfali hai?", "क्या इसमें मूंगफली है?"),
    ("mungfali nahi chahiye", "मूंगफली नहीं चाहिए"),
    ("main teekha nahi kha sakta", "मैं तीखा नहीं खा सकता"),
]
# Said, written, foods left out, words left to search for, top price, minutes.
ORDERS = [
    ("mungfali ke bina biryani", "मूंगफली के बिना बिरयानी", {"peanut"}, {"biryani"}, None, None),
    ("bina mungfali ke biryani", "बिना मूंगफली के बिरयानी", {"peanut"}, {"biryani"}, None, None),
    ("biryani mungfali ke bagair", "बिरयानी मूंगफली के बगैर", {"peanut"}, {"biryani"}, None, None),
    ("kuch spicy under 300, mungfali nahi", "कुछ स्पाइसी अंडर 300, मूंगफली नहीं", {"peanut"}, {"spicy"}, 300, None),
    ("paneer mat dalna, dosa chahiye", "पनीर मत डालना, डोसा चाहिए", {"paneer"}, {"dosa"}, None, None),
    ("doodh wali cheez mat do", "दूध वाली चीज़ मत दो", {"dairy"}, set(), None, None),
    ("paneer ke alava kuch veg", "पनीर के अलावा कुछ वेज", {"paneer"}, {"veg"}, None, None),
    ("teen sau ke andar biryani", "तीन सौ के अंदर बिरयानी", set(), {"biryani"}, 300, None),
    ("do sau rupaye tak idli", "दो सौ रुपये तक इडली", set(), {"idli"}, 200, None),
    ("dedh sau se kam mein dosa", "डेढ़ सौ से कम में डोसा", set(), {"dosa"}, 150, None),
    ("biryani teen sau pachaas ke andar", "बिरयानी तीन सौ पचास के अंदर", set(), {"biryani"}, 350, None),
    ("dosa aadhe ghante mein", "डोसा आधे घंटे में", set(), {"dosa"}, None, 30),
    ("chaat 40 minute mein", "चाट ४० मिनट में", set(), {"chaat"}, None, 40),
]


def food(text):
    from app.services.search import FILLERS
    from app.guardrails import words
    return {word for word in words(parse(text).rest) if word not in FILLERS}


@pytest.mark.parametrize("said, written, saved", ALLERGIES)
def test_an_allergy_is_saved_in_either_script(said, written, saved):
    assert mentions_allergies(said) == mentions_allergies(to_latin(written)) == saved


@pytest.mark.parametrize("said, written", NOTHING_SAVED)
def test_denials_questions_and_dislikes_save_nothing(said, written):
    assert mentions_allergies(said) == mentions_allergies(to_latin(written)) == []


@pytest.mark.parametrize("said, written, left_out, wanted, price, minutes", ORDERS)
def test_an_order_means_the_same_in_either_script(said, written, left_out, wanted, price, minutes):
    for text in (said, to_latin(written)):
        read = parse(text)
        assert (read.left_out, read.max_price, read.max_eta) == (left_out, price, minutes), text
        assert food(text) == wanted, text
        assert exclusions(text) == left_out, text


@pytest.mark.parametrize("text, price", [
    ("under three hundred", 300), ("within one hundred and fifty rupees", 150), ("sau ke andar", 100),
    ("two thousand se kam", 2000), ("dhai sau tak", 250), ("saadhe teen sau tak", 350), ("under 300", 300),
])
def test_prices_can_be_spoken_as_words(text, price):
    assert parse(text).max_price == price


@pytest.mark.parametrize("text", ["biryani for two", "make it two", "do biryani", "ek dosa aur do idli"])
def test_amounts_are_not_prices(text):
    assert parse(text).max_price is None


@pytest.mark.parametrize("written, latin", [
    ("हाँ", "haan"), ("हां जी ऑर्डर कर दो", "haan ji order kar do"), ("ठीक है।", "theek hai. "),
    ("नहीं", "nahi"), ("बिल दिखाओ", "bill dikhao"), ("Biryani for two", "Biryani for two"),
    ("२५० तक", "250 tak"), ("हैदराबादी बिरयानी", "hyderabadi biryani"),
])
def test_known_words_get_the_spelling_the_rules_use(written, latin):
    assert to_latin(written) == latin


def test_every_allergen_has_a_hindi_word():
    said = "दूध गेहूं सोया मूंगफली काजू अंडा झींगा"
    assert set(normalize_allergens(said.split())) == KNOWN_ALLERGENS


@pytest.mark.parametrize("yes", ["हाँ", "हां जी", "हाँ जी ऑर्डर कर दो", "ठीक है, कर दो", "कन्फर्म"])
def test_a_plain_yes_in_hindi_places_the_order(sessions, yes):
    chat = prepare(sessions)
    _, events = run(sessions, ScriptedModel([]), yes, chat)
    assert data(events, "order_status")[0]["status"] == "PLACED"


@pytest.mark.parametrize("text", [
    "हाँ लेकिन दो कर दो", "नहीं", "हाँ मत करो", "ना", "हाँ?", "अभी नहीं", "हाँ और एक डोसा", "रुको", "कैंसल कर दो",
])
def test_anything_else_in_hindi_places_nothing(sessions, text):
    chat = prepare(sessions)
    run(sessions, ScriptedModel([Reply(text="Theek hai.")] * 3), text, chat)
    assert not policy.is_yes(to_latin(text)) and count_orders(sessions) == 0


def test_a_hindi_allergy_reaches_the_profile_and_the_model_sees_the_original(sessions):
    model = ScriptedModel([Reply(text="ठीक है।")])
    text = "मुझे मूंगफली से एलर्जी है"
    chat, events = run(sessions, model, text)
    assert "peanut" in data(events, "tool_result")[1]["result"]["allergens"]
    assert model.requests[0]["messages"][-1]["text"] == text


def test_search_over_mcp_reads_hindi(sessions):
    with sessions() as db:
        hindi = search_restaurants(db, 1, query="डोसा तीन सौ के अंदर")
        latin = search_restaurants(db, 1, query="dosa under 300")
    assert hindi["restaurants"] and hindi == latin


@pytest.mark.parametrize("text", ["pehli wali", "dusri wali add karo", "तीसरा वाला", "पहली वाली दे दो"])
def test_a_pick_from_the_list_in_hindi(text):
    assert policy.pick(to_latin(text)) == ({"p": 1, "प": 1, "d": 2, "त": 3}[text[0]], None)
