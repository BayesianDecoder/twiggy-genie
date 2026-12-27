"""Reads a plain request, such as "2 spicy veg noodles under 300, no peanuts".

No model is involved. The search tool runs every query through this, so a limit that a model
leaves inside the text still gets applied. The rules baseline in genie/rules.py uses it too.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from . import policy

SAME_AS = {
    "sweet": "dessert", "meetha": "dessert", "starter": "snack", "lunch": "main", "dinner": "main", "meal": "main",
    "khana": "main", "nashta": "breakfast", "meat": "nonveg", "murgh": "chicken", "chawal": "rice", "machli": "fish",
    "halka": "light", "halki": "light",
}  # fmt: skip

# Words that say nothing about food, in English and Hinglish.
NOISE = frozenset(
    """a am an and any anything arrive arrives at be best bhai bring but can chahiye come comes could deliver delivered
    delivery dish dishes do dont eat fast feel find food for friend from get give go good got great hai have hey hi
    hungry i id im in indian is it item ive ka kar ke ki ko kuch kya leave lets like liye long looking make me mera mere
    mujhe my na nice of office ok on one or order our people person place plate plates please plz portion quick quickly
    recommend recommended restaurant send serving should show so some something suggest swap that the them then there they
    thing this to today tonight us want wants whatever which will with would yaar you your""".split()
)

NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "ek": 1, "do": 2, "teen": 3, "chaar": 4, "paanch": 5, "double": 2, "couple": 2,
}  # fmt: skip

_NUMBER = r"(\d{1,2}|" + "|".join(NUMBERS) + ")"
_RUPEES = r"(?:rs\.?|inr|₹)?\s*"
_FOOD = "(?:" + "|".join(sorted((name.replace("_", " ") for name in policy.SYNONYMS), key=len, reverse=True)) + ")s?"

# How every restaurant in the dataset is named: two words and a number.
PLACE = (r"\b([a-z]+ (?:cafe|co|corner|darbar|express|house|hub|junction|kitchen|point) \d{1,3})\b",)
PRICE = (
    r"\b(?:under|below|within|less than|cheaper than|not more than|up ?to|max(?:imum)?|budget(?: of| is)?)\s*"
    + _RUPEES + r"(\d{2,5})\b(?!\s*(?:min|km))",
    _RUPEES + r"\b(\d{2,5})\s*(?:rs|rupees|rupaye|/-)?\s*(?:ke andar|se kam|tak|max|maximum|or less)\b",
)  # fmt: skip
TIME = (r"\b(?:in|within|under|less than)?\s*(\d{1,3})\s*(?:mins?|minutes?)\b(?:\s*(?:mein|me|ke andar))?",)
RATING = (r"\b(?:rated|rating)\s*(?:above|over|of|at least)?\s*(\d(?:\.\d)?)\b", r"\b(\d(?:\.\d)?)\s*\+?\s*stars?\b")
QUANTITY = (
    rf"\bfor {_NUMBER}\b(?: people| persons| of us)?",
    rf"\b{_NUMBER}(?: plates?| portions?| servings?| x)?(?: of)? (?=[a-z])",
)
SORTS = {
    "price": (r"\b(cheapest|lowest price|sabse sasta|sasta)\b",),
    "time": (r"\b(fastest|quickest|soonest|jaldi)\b",),
    "spice": (r"\b(least spicy|mildest|sabse kam teekha)\b",),
}
MILD = (r"\b((?:not|no|without)(?: too| very)? (?:spicy|spice|chilli|chili)|mild|teekha nahi)\b",)
MILDER = (r"\b((?:less|low|kam) (?:spicy|spice|chilli|chili|teekha))\b",)
SPICY = (r"\b(spicy|teekha|tikha|fiery)\b",)
NOT_ALLERGIC = (r"\b((?:not|no longer|never) allergic to [a-z]+(?: nuts?)?(?: any ?more)?)\b",)
AVOID = (
    # After "no" or "allergic to": a list of foods we know, or else just the next word.
    r"\b(?:allergic to|allergy to|allergies to|without|avoid|free of|no|minus)\s+(?:any |the )?"
    rf"({_FOOD}(?:\s*(?:,|/|&|and|or)\s*{_FOOD})*|[a-z]+)\b",
    rf"\b({_FOOD})[\s-]*(?:free|allergy|allergic|less)\b",
    r"\b([a-z]+) se (?:mujhe )?allergy\b",
    r"\b([a-z]+) (?:ke )?bina\b",
    r"\b([a-z]+) nahi\b",  # Hindi says it the other way round: "moongphali nahi"
)
# "no rush" is not an allergy.
_NOT_FOOD = frozenset(
    "problem worries idea rush hurry thanks need more one issue preference limit budget way them".split()
)


@dataclass
class Request:
    words: list[str] = field(default_factory=list)
    diet: str | None = None
    avoid: list[str] = field(default_factory=list)
    max_price: int | None = None
    max_eta: int | None = None
    min_rating: float | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    quantity: int | None = None
    sort_by: str | None = None


def singular(word: str) -> str:
    word = SAME_AS.get(word, word)
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us")):
        word = word[:-1]
    return SAME_AS.get(word, word)


# Indian dish names are written many ways in Latin letters, and speech recognition guesses at
# sounds rather than spellings: "panner" for paneer, "medhu vadaa" for medu vada. Folding the
# spellings that sound alike lets a misheard word find the real dish.
_SOUNDS: tuple[tuple[str, str], ...] = (
    ("aa", "a"), ("ee", "i"), ("ii", "i"), ("oo", "u"), ("uu", "u"),
    ("ph", "f"), ("bh", "b"), ("dh", "d"), ("gh", "g"), ("jh", "j"), ("kh", "k"),
    ("th", "t"), ("ch", "c"), ("sh", "s"), ("ck", "k"), ("qu", "k"),
    ("v", "w"), ("z", "j"), ("y", "i"),
)  # fmt: skip


def sounds_like(word: str) -> str:
    """A rough phonetic key: 'biriyani', 'biryani' and 'briyani' all become the same string."""
    sound = re.sub(r"[^a-z]", "", word.lower())
    for written, said in _SOUNDS:
        sound = sound.replace(written, said)
    return re.sub(r"(.)\1+", r"\1", sound)  # a doubled letter sounds like a single one


# Hindi typed or spoken in its own script. Speech recognition returns Devanagari whenever it
# hears Hindi, and none of the reading below matches a single Devanagari letter, so without this
# every Hindi word is silently dropped and the search falls back to "the best rated ones".
_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri",
}  # fmt: skip
_MATRAS = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॅ": "e", "ॉ": "o", "ॆ": "e", "ॊ": "o",
}  # fmt: skip
_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j",
    "झ": "jh", "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t",
    "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh",
    "म": "m", "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v", "श": "sh", "ष": "sh",
    "स": "s", "ह": "h",
}  # fmt: skip
_DIGITS = {sign: str(value) for value, sign in enumerate("०१२३४५६७८९")}
_INHERENT = "\x01"  # the "a" every consonant carries, marked so it can be taken back off


# What Hindi calls the things the reading below looks for. Transliteration alone does not get
# there: तीखा comes out "teekhaa" and the pattern wants "teekha", सबसे सस्ता comes out "sabase
# sastaa" and the pattern wants "sabse sasta". A dish name can afford to be approximate, because
# sounds_like() finishes it off, but a limit either matches its pattern or is dropped in silence.
# A limit is also the part that matters most: "मूंगफली नहीं" is someone saying no peanuts.
# Longest first, so "तीखा नहीं" is read before "तीखा".
IN_ENGLISH = {
    "बिल्कुल तीखा नहीं": "not spicy", "ज्यादा तीखा नहीं": "not too spicy", "तीखा नहीं": "not spicy",
    "कम तीखा": "less spicy", "तीखा": "spicy", "तिखा": "spicy", "हल्का": "light", "हल्की": "light",
    "सबसे सस्ता": "cheapest", "सस्ता": "cheapest", "सबसे जल्दी": "fastest", "जल्दी": "fastest",
    "शुद्ध शाकाहारी": "pure vegetarian", "शाकाहारी": "vegetarian", "मांसाहारी": "non-veg",
    "जैन": "jain", "अंडा नहीं": "eggless", "एलर्जी": "allergy", "बिना": "without",
    "बगैर": "without", "नहीं": "nahi",
    "मूंगफली": "peanut", "मूँगफली": "peanut", "प्याज": "onion", "प्याज़": "onion",
    "लहसुन": "garlic", "दूध": "milk", "अंडा": "egg", "गेहूं": "wheat", "गेहूँ": "wheat",
    "सोया": "soy", "मछली": "fish", "झींगा": "prawn", "प्रॉन": "prawn", "केकड़ा": "crab",
    "करी": "curry", "मीठा": "sweet", "नाश्ता": "breakfast", "खाना": "khana",
}  # fmt: skip


def in_english(text: str) -> str:
    """Swap the Hindi words for limits for the words the reading already knows."""
    if text.isascii():
        return text
    for hindi in sorted(IN_ENGLISH, key=len, reverse=True):
        text = text.replace(hindi, f" {IN_ENGLISH[hindi]} ")
    return text


def roman(text: str) -> str:
    """Devanagari in Latin letters: 'मसाला दोसा' -> 'masaalaa dosaa', '३००' -> '300'.

    Rough on purpose. It only has to get close enough for sounds_like() below to finish the job,
    which is why a missing nukta or a long vowel does no harm.
    """
    if text.isascii():
        return text
    said: list[str] = []

    def unsay_inherent() -> None:
        if said and said[-1].endswith(_INHERENT):
            said[-1] = said[-1][:-1]

    for letter in unicodedata.normalize("NFD", text):
        if sound := _CONSONANTS.get(letter):
            said.append(sound + _INHERENT)
        elif sound := _MATRAS.get(letter):
            unsay_inherent()  # a vowel sign replaces the inherent "a"
            said.append(sound)
        elif letter == "्":
            unsay_inherent()  # and a halant says there is no vowel at all
        elif sound := _VOWELS.get(letter):
            said.append(sound)
        elif letter in "ंँ":
            said.append("n")
        elif letter not in "ः़":  # a visarga or a nukta: the letter it sits on is close enough
            said.append(_DIGITS.get(letter, letter))

    # Hindi leaves the inherent "a" unsaid at the end of a word: अंदर is "andar", not "andara".
    # That matters, because "300 ke andar" is a price limit the reading below knows and
    # "300 ke andara" is not. Inside a word it is ambiguous, so it stays.
    spoken = re.sub(rf"{_INHERENT}(?![a-z])", "", "".join(said), flags=re.IGNORECASE)
    return spoken.replace(_INHERENT, "a")


def split(text: str) -> list[str]:
    """'Paneer Biryanis' -> ['paneer', 'biryani']"""
    return [singular(word) for word in re.findall(r"[a-z0-9]+", roman(in_english(text)).lower())]


def read(text: str) -> Request:
    """Take the limits out of the text one kind at a time. What is left is what to look for."""
    r = Request()
    rest = " " + re.sub(r"\s+", " ", re.sub(r"['’]", "", roman(in_english(text)).lower())) + " "

    def take(patterns: tuple[str, ...]) -> list[str]:
        nonlocal rest
        found: list[str] = []
        for pattern in patterns:
            found += [m.group(1).strip() for m in re.finditer(pattern, rest)]
            rest = re.sub(pattern, " , ", rest)
        return found

    places = take(PLACE)  # first, so the 7 in "Spice House 7" isn't read as a quantity
    if prices := take(PRICE):
        r.max_price = min(int(p) for p in prices)
    if times := take(TIME):
        r.max_eta = min(int(t) for t in times)
    if ratings := take(RATING):
        r.min_rating = max(float(x) for x in ratings)
    if counts := take(QUANTITY):
        r.quantity = NUMBERS.get(counts[0]) or int(counts[0])

    r.sort_by = next((name for name, patterns in SORTS.items() if take(patterns)), None)
    # Spice before foods to avoid, so "no spice" isn't read as an allergy.
    if take(MILD):
        r.max_spice = 1
    elif take(MILDER):
        r.max_spice = 2
    elif take(SPICY):
        r.min_spice = 3

    take(NOT_ALLERGIC)  # never loosens anything
    for phrase in take(AVOID):
        if phrase not in _NOT_FOOD:
            r.avoid += [a for a in policy.read_allergens(re.sub(r"&| or ", ",", phrase)) if a not in r.avoid]

    if take((r"\b(non[\s-]*veg(?:etarian)?)\b",)):
        r.words.append("nonveg")
    for name, diet, avoid in (
        ("jain", "jain", ()), ("vegan", "veg", ("dairy", "egg")), ("egg+itarian", "eggetarian", ()),
        ("(?:pure )?veg(?:etarian)?", "veg", ()), ("eggless", None, ("egg",)),
    ):  # fmt: skip
        if take((rf"\b({name})\b",)):
            r.diet = policy.stricter_diet(diet, r.diet) if diet else r.diet
            r.avoid += [a for a in avoid if a not in r.avoid]

    r.words += [w for w in dict.fromkeys(split(" ".join([*places, rest]))) if w not in NOISE]
    return r
