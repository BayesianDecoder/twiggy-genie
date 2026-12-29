"""The parts of Genie that must not depend on a model.

- read_answer: is this message a plain yes, a plain no, or something else?
- stated_allergies: "I'm allergic to soy" is written to the profile. Only ever adds.
- update_limits: "under 300, no dairy" stays in force until the order is placed.
- names_food: does this message point at anything orderable at all?
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from .. import policy, words
from ..catalog import catalog


def names_food(text: str) -> bool:
    """True when the message points at something orderable.

    Either it says a word the menu uses, or it states a limit: "under 300", "in 20 minutes",
    "no peanuts", "two of them". A limit counts because "something spicy under 300" names no
    dish and is plainly an order. "Thank you for watching" is neither.

    Spelling and sound, but no fuzzy match. Fuzzy gains one case -- a lone Devanagari dish name
    whose schwa survives roman(), so बिरयानी keys to "biraiani" against the menu's "biriani" --
    and costs false positives: at every cutoff tried, "do you like me" came back as food. The
    gained case cannot happen anyway. Adding a dish needs a dish_id, a dish_id comes from a
    search, and a search for a named dish carries a query, which is itself enough to allow it.
    """
    asked = words.read(text)
    if any(value not in (None, [], ()) for key, value in vars(asked).items() if key != "words"):
        return True
    menu = catalog().vocabulary
    # By sound as well as by spelling. Devanagari comes through roman() with its vowels doubled
    # -- "masaalaa dosaa" -- and a typed word is a typed word: both still name a dish.
    return any(word in menu or words.sounds_like(word) in _menu_sounds() for word in asked.words)


@lru_cache(maxsize=1)
def _menu_sounds() -> frozenset[str]:
    return frozenset(words.sounds_like(word) for word in catalog().vocabulary)


_YES = [
    "place the order", "order kar do", "place order", "sounds good", "looks good", "kar dijiye", "order karo", "theek hai",
    "thik hai", "mangwa do", "go ahead", "place it", "order it", "kar do", "do it", "ठीक है", "कर दो", "कर दीजिए",
    *"yes yeah yep yup y sure ok okay okey k confirm confirmed done fine correct perfect 👍".split(),
    *"haan haa ha han hanji ji bilkul theek thik sahi pakka kardo mangao हाँ हां जी ठीक".split(),
]  # fmt: skip
_NO = [
    "do not", "not now", "leave it", "hold on", "mat karo", "rehne do", "मत करो", "रहने दो",
    *"no nope nah n cancel stop wait don't dont never".split(),
    *"nahi nahin na mat ruko ruk नहीं नही मत रुको".split(),
]  # fmt: skip
# Polite words that change nothing. "yes please, thank you" is still a plain yes.
FILLER = frozenset(
    "please pls plz thanks thank you genie bhai yaar the order it this that now then and just karo hai toh so".split()
)


def read_answer(text: str) -> Literal["yes", "no", "other"]:
    """A yes counts only if there is nothing else in the message.

    "yes, but make it two" is a change, so it goes to the model and a new preview. A no wins over a
    yes, so "ok cancel" never places anything.
    """
    message = re.split(r"[\s,.!?;:।\"()-]+", text.lower().replace("’", "'"))
    rest = " " + " ".join(filter(None, message)) + " "
    found = {"yes": False, "no": False}
    for kind, phrases in (("no", _NO), ("yes", _YES)):  # longer phrases come first in both lists
        for phrase in phrases:
            while f" {phrase} " in rest:
                rest, found[kind] = rest.replace(f" {phrase} ", " ", 1), True
    if any(word not in FILLER for word in rest.split()):
        return "other"
    return "no" if found["no"] else "yes" if found["yes"] else "other"


_SELF_ALLERGY = (
    r"\b(?:i am|i'm|im|main)\s+(?:also |very |really |severely |highly )?allergic (?:to|with) ([a-z ,/]+)",
    r"\bi (?:also )?have (?:a |an )?(?:severe |bad |serious )?([a-z ]+?) allergy\b",
    r"\bmy allerg(?:y|ies) (?:is|are) ([a-z ,/]+)",
    r"\bmujhe ([a-z]+) se allergy\b",
    r"\bmujhe allergy hai ([a-z]+) se\b",
)


def stated_allergies(text: str) -> list[str]:
    """Allergies the user says are their own. A guest's go to the model, which searches with them."""
    clean = text.lower().replace("’", "'")
    if re.search(r"\b(?:not|no longer|never|isn't|aren't|nahi)\b[a-z ']*\ballerg", clean):
        return []  # chat can never remove an allergy, so there is nothing to do
    found: list[str] = []
    for pattern in _SELF_ALLERGY:
        for match in re.finditer(pattern, clean):
            phrase = re.split(r"\b(?:so|but|can|please|under|find|get|order|and i|i)\b", match.group(1))[0]
            found += [a for a in policy.read_allergens(phrase) if a not in found]
    return [a for a in found if len(a.split()) <= 2]


_SELF_DIET = (
    r"\b(?:i am|i'm|im|we are|we're|main)\s+(?:a |an |pure |strictly |strict )*(veg|vegetarian|jain|vegan|eggetarian)\b"
)
_NO_PRICE_LIMIT = (
    r"\b(?:no (?:price )?limit|any price|price (?:is )?no (?:issue|bar)|forget the (?:budget|limit|price))\b"
)


def update_limits(old: dict, text: str) -> dict:
    """Keep what the user has said about this order. A newer price or time replaces an older one."""
    ask, new, clean = words.read(text), dict(old), text.lower().replace("’", "'")
    if ask.max_price:
        new["max_total"] = ask.max_price
    elif re.search(_NO_PRICE_LIMIT, clean):
        new.pop("max_total", None)
    if ask.max_eta:
        new["max_eta"] = ask.max_eta
    if ask.avoid:
        new["avoid"] = sorted({*old.get("avoid", []), *ask.avoid})
    # "I am vegetarian" is about the person. "veg noodles" is about one dish, so it doesn't count here.
    if diet := re.search(_SELF_DIET, clean):
        name = diet.group(1)
        new["diet"] = policy.stricter_diet(policy.read_diet("veg" if name == "vegan" else name), old.get("diet"))
        if name == "vegan":
            new["avoid"] = sorted({*new.get("avoid", []), "dairy", "egg"})
    return new


_HINGLISH = frozenset(
    """hai haan nahi nahin mujhe kuch chahiye karo kardo mein ka ki ke ko bhai yaar khana teekha accha acha kya mera meri
    wala wali aur bhejo mangwa mangao dijiye jaldi sasta bhook lagi theek bilkul mat ruko kitna kab kahan bina""".split()
)


def is_hinglish(text: str) -> bool:
    """Decides the language of the few sentences that code writes. The model works it out by itself."""
    return bool(re.search(r"[\u0900-\u097f]", text)) or bool(_HINGLISH & set(re.findall(r"[a-z]+", text.lower())))
