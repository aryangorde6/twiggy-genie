"""Hindi script in, the Latin spellings that every rule already knows out.

Phones that listen in Hindi write Devanagari. The rules for allergies, prices and yes would
otherwise need a second copy, and a second copy can disagree. Known words come from the table.
Any other word is spelled out by sound, and the search corrects small differences.
"""

import re
import unicodedata

_WORDS = """
haan: हाँ
haanji: हाँजी
yes: यस
ok: ओके
book: बुक
yaar: यार
accha: अच्छा
ji: जी
theek: ठीक
hai: है हैं
kar: कर
kardo: करदो
karo: करो करिए कीजिए
do: दो
de: दे
dedo: देदो
dijiye: दीजिए दीजिये
nahi: नहीं नही
mat: मत
na: ना न
bina: बिना
bagair: बगैर बग़ैर
alava: अलावा
order: ऑर्डर आर्डर
place: प्लेस
confirm: कन्फर्म कन्फ़र्म
cancel: कैंसल कैंसिल कैन्सल केंसल रद्द
cart: कार्ट
bill: बिल
total: टोटल कुल
dikhao: दिखाओ दिखाइए
batao: बताओ बताइए
hata: हटा
hatao: हटाओ
khaali: खाली
please: प्लीज प्लीज़
kuch: कुछ
mujhe: मुझे मुझको
mera: मेरा मेरे
meri: मेरी
mein: में
main: मैं
chahiye: चाहिए चाहिये
kya: क्या
kahan: कहाँ
aur: और
ya: या
lekin: लेकिन
ke: के
ka: का
ki: की कि
ko: को
se: से
tak: तक
kam: कम
andar: अंदर
neeche: नीचे
under: अंडर
rupaye: रुपये रुपए रुपया रूपये रूपए
minute: मिनट मिनिट मिनटों
ghante: घंटे घंटा
aadhe: आधे आधा
ek: एक
teen: तीन
char: चार
paanch: पाँच
dedh: डेढ़
dhai: ढाई
saadhe: साढ़े
sau: सौ
hazaar: हजार हज़ार
pachaas: पचास
pehla: पहला पहली
pehle: पहले
dusra: दूसरा दूसरी
teesra: तीसरा तीसरी
wala: वाला वाली वाले
cheez: चीज़ चीज चीज़ें
khana: खाना खाने
khata: खाता खाती खाते
sakta: सकता सकती सकते
dalna: डालना डालो
usual: यूजुअल
hamesha: हमेशा
wahi: वही
allergy: एलर्जी ऐलर्जी अलर्जी ऍलर्जी
allergic: एलर्जिक
problem: प्रॉब्लम प्रोब्लम
dikkat: दिक्कत
veg: वेज
vegetarian: वेजिटेरियन शाकाहारी
nonveg: नॉनवेज मांसाहारी
jain: जैन
vegan: वीगन
spicy: स्पाइसी स्पाईसी तीखा तीखी तीखे मसालेदार चटपटा चटपटी
mild: माइल्ड
sweet: मीठा मीठी मीठे मिठाई स्वीट
dessert: डेजर्ट डेज़र्ट
mungfali: मूंगफली मूंगफलियाँ मूंगफलियों सिंगदाना शेंगदाना शेंगदाणे
peanut: पीनट पीनट्स
nuts: नट्स नट मेवे मेवा
kaju: काजू
badam: बादाम
pista: पिस्ता
akhrot: अखरोट
doodh: दूध
dahi: दही
ghee: घी
makhan: मक्खन
butter: बटर
cream: क्रीम
malai: मलाई
dairy: डेयरी डेरी
lactose: लैक्टोज लैक्टोज़
gluten: ग्लूटेन ग्लूटन
gehun: गेहूं गेहूँ
maida: मैदा
atta: आटा
suji: सूजी
soya: सोया सोय
soyabean: सोयाबीन
tofu: टोफू
anda: अंडा अंडे अंडों
egg: एग
jhinga: झींगा झींगे
prawn: प्रॉन प्रॉन्स
crab: क्रैब केकड़ा
seafood: सीफूड
fish: फिश मछली
chicken: चिकन
mutton: मटन
paneer: पनीर
biryani: बिरयानी बिरियानी
rice: राइस चावल
masala: मसाला
dosa: डोसा दोसा
idli: इडली
vada: वड़ा वडा
pav: पाव
puri: पूरी पुरी
bhaji: भाजी
curry: करी
thali: थाली
tikka: टिक्का
chaat: चाट
dum: दम
jeera: जीरा
khichdi: खिचड़ी
hyderabadi: हैदराबादी
gulab: गुलाब
jamun: जामुन
rasmalai: रसमलाई
mysore: मैसूर
manchurian: मंचूरियन
chilli: चिली
hakka: हक्का
noodles: नूडल्स नूडल
schezwan: शेजवान शेज़वान
brownie: ब्राउनी
chocolate: चॉकलेट
sambar: सांभर सांबर
chettinad: चेट्टिनाड
kathi: काठी
makhani: मखनी
kadai: कड़ाही कढ़ाई कड़ाई
chole: छोले
bhature: भटूरे भटूरा
aloo: आलू
paratha: पराठा परांठा
rogan: रोगन
josh: जोश
salad: सलाद
fruit: फ्रूट
fried: फ्राइड
fry: फ्राई
grilled: ग्रिल्ड
chinese: चाइनीज चाइनीज़
mughlai: मुगलई मुग़लई
indian: इंडियन
south: साउथ
north: नॉर्थ
mumbai: मुंबई मुम्बई
delhi: दिल्ली
pune: पुणे
chennai: चेन्नई
hyderabad: हैदराबाद
bengaluru: बेंगलुरु बेंगलूरु बैंगलोर
chaas: छाछ
pasand: पसंद पसन्द
"""
_CONSONANTS = dict(zip("कखगघचछजझटठडढणतथदधनपफबभमयरलळवशषसहङञ", (
    "k kh g gh ch chh j jh t th d dh n t th d dh n p f b bh m y r l l v sh sh s h n n").split()))
_VOWELS = dict(zip("अआइईउऊऋएऐओऔ", "a a i i u u ri e ai o au".split()))
_SIGNS = dict(zip("ािीुूृेैोौ", "a i i u u ri e ai o au".split()))
_SAME_SOUND = str.maketrans({"ी": "ि", "ू": "ु", "ई": "इ", "ऊ": "उ", "ॉ": "ो", "ऑ": "ओ", "ॅ": "े", "ऍ": "ए",
                             "ँ": "ं", "\u093c": None, "\u200c": None, "\u200d": None, "ः": None, "ऽ": None})
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_WORD = re.compile(r"[\u0900-\u0963\u0971-\u097f\u200c\u200d]+")


def _key(word: str) -> str:
    """One spelling for words that sound the same: मूँगफली, मूंगफली and मुंगफली."""
    word = unicodedata.normalize("NFC", word).translate(_SAME_SOUND)
    return re.sub(r"[ङञणनम]्(?=[क-ह])", "ं", word)


def _spell(word: str) -> str:
    """By sound, for names that are not in the table. The silent "a" is dropped: मसाला, masala."""
    parts: list[list[str]] = []
    for letter in word:
        if letter in _CONSONANTS:
            parts.append([_CONSONANTS[letter], "?"])
        elif letter in _VOWELS:
            parts.append(["", _VOWELS[letter]])
        elif parts and letter in _SIGNS:
            parts[-1][1] = _SIGNS[letter]
        elif parts and letter == "्":
            parts[-1][1] = ""
        elif letter == "ं":
            parts.append(["n", ""])
    for at in reversed(range(len(parts))):
        if parts[at][1] == "?":
            silent = at and (at == len(parts) - 1 or (parts[at - 1][1] and parts[at + 1][1]))
            parts[at][1] = "" if silent else "a"
    return "".join(consonant + vowel for consonant, vowel in parts)


_LATIN = {_key(word): latin for line in _WORDS.strip().splitlines()
          for latin, _, written in [line.partition(": ")] for word in written.split()}


def _latin(match: re.Match) -> str:
    key = _key(match[0])
    return _LATIN.get(key) or _spell(key)


def to_latin(text: str) -> str:
    """Text without Hindi script comes back unchanged."""
    if not re.search(r"[\u0900-\u097f]", text):
        return text
    return _WORD.sub(_latin, text.translate(_DIGITS).replace("।", ". "))
