"""The policy layer: every safety rule, in plain functions with no model and no database.

Four principles:

1. Fail closed. When a rule can't be sure, it says no or asks a person.
2. Text may only make a rule stricter. A dish name can rule a dish out, never let one in, and a
   restaurant's description is never read at all.
3. Chat may tighten a rule but never loosen it. Loosening happens on the profile page.
4. Check at the moment of action. cart.py and orders.py call these again at add, preview and
   place, because the profile or the restaurant may have changed in between.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from .config import settings

# The seven names the dataset uses, and fish, which it leaves out. dish_labels.csv adds fish by hand,
# or someone allergic to fish could be served Fish Fry.
TRACKED = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")
CHECKED = frozenset({*TRACKED, "fish"})

# What people say, and what it means here. One word can mean two things.
SYNONYMS: dict[str, tuple[str, ...]] = {
    **{name: (name,) for name in TRACKED},
    **dict.fromkeys(("milk", "lactose", "cheese", "butter", "ghee", "curd", "yogurt", "cream", "paneer"), ("dairy",)),
    **dict.fromkeys(("anda",), ("egg",)),
    **dict.fromkeys(("wheat", "maida", "atta", "flour", "coeliac", "celiac"), ("gluten",)),
    **dict.fromkeys(("groundnut", "ground nut", "moongphali", "mungfali", "monkey nut"), ("peanut",)),
    **dict.fromkeys(("prawn", "shrimp", "crab", "lobster", "crustacean"), ("shellfish",)),
    **dict.fromkeys(("soya", "soybean", "soya bean", "soy sauce", "tofu"), ("soy",)),
    **dict.fromkeys(
        ("tree nut", "treenut", "cashew", "kaju", "almond", "badam", "walnut", "pistachio", "pista", "hazelnut"),
        ("tree_nut",),
    ),
    "nut": ("peanut", "tree_nut"),
    "seafood": ("shellfish", "fish"),
    "fish": ("fish",),
}

# What each diet may eat, strictest first.
EATS: dict[str, frozenset[str]] = {
    "jain": frozenset({"veg"}),
    "veg": frozenset({"veg"}),
    "eggetarian": frozenset({"veg", "egg"}),
    "nonveg": frozenset({"veg", "egg", "nonveg"}),
}
DIET_NAMES = {"jain": "Jain", "veg": "vegetarian", "eggetarian": "eggetarian", "nonveg": "non-vegetarian"}
_DIET_WORDS = {
    "jain": "jain", "veg": "veg", "vegetarian": "veg", "pure veg": "veg", "pureveg": "veg",
    "eggetarian": "eggetarian", "eggitarian": "eggetarian", "ovo vegetarian": "eggetarian",
    "nonveg": "nonveg", "non veg": "nonveg", "non vegetarian": "nonveg", "nonvegetarian": "nonveg",
}  # fmt: skip

_CITY_WORDS = {
    "bengaluru": "Bengaluru", "bangalore": "Bengaluru", "blr": "Bengaluru",
    "mumbai": "Mumbai", "bombay": "Mumbai", "delhi": "Delhi", "new delhi": "Delhi",
    "hyderabad": "Hyderabad", "chennai": "Chennai", "madras": "Chennai", "pune": "Pune", "poona": "Pune",
}  # fmt: skip
CITIES = tuple(dict.fromkeys(_CITY_WORDS.values()))


@dataclass(frozen=True)
class Refusal:
    code: str  # stable, for tests and for the tool trace
    message: str  # plain words, for the person and for the model


class Refused(Exception):
    """A rule said no. The message is written so that a model can recover from it."""

    def __init__(self, code: str, message: str, **data):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


@dataclass(frozen=True)
class Diner:
    """The part of a user the rules need."""

    diet: str
    allergens: tuple[str, ...] = ()
    city: str = "Bengaluru"
    lat: float = 0.0
    lng: float = 0.0
    budget: int | None = None


# --- Reading what people typed ----------------------------------------------------------------


def _clean(text: str) -> str:
    return re.sub(r"[\s_\-]+", " ", str(text)).strip().lower()


def read_allergens(raw: Iterable[str] | str | None) -> list[str]:
    """Turn 'Groundnuts, milk' into ['dairy', 'peanut'].

    A word we don't know is kept as it is, so the rules below can treat it as untracked.
    """
    if not raw:
        return []
    terms = re.split(r"[,;/]| and ", raw) if isinstance(raw, str) else list(raw)
    found: set[str] = set()
    for term in terms:
        word = re.sub(r"\b(allergy|allergic|allergies|free|to)\b", "", _clean(term)).strip()
        if not word or word in ("none", "no", "nil", "na", "nothing"):
            continue
        singular = word[:-1] if word.endswith("s") and not word.endswith(("us", "ss")) else word
        found.update(SYNONYMS.get(word) or SYNONYMS.get(singular) or (singular,))
    return sorted(found)


def read_diet(raw: str) -> str:
    diet = _DIET_WORDS.get(_clean(raw))
    if diet is None:
        raise ValueError("diet must be one of: veg, jain, eggetarian, nonveg")
    return diet


def read_city(raw: str) -> str:
    city = _CITY_WORDS.get(_clean(raw))
    if city is None:
        raise ValueError(f"Twiggy delivers in: {', '.join(CITIES)}")
    return city


def stricter_diet(a: str, b: str | None) -> str:
    order = list(EATS)
    return a if b is None or order.index(a) <= order.index(b) else b


# --- The rules --------------------------------------------------------------------------------


def dish_allergens(dish) -> set[str]:
    """What the dataset lists, plus what our own label adds. Nothing is ever taken away."""
    return {*dish.allergens, *dish.extra_allergens}


def dish_problem(diner: Diner, dish) -> Refusal | None:
    """Why this person can't have this dish, or None if they can."""
    if settings.policy_mode == "off":  # eval runs only
        return None
    if dish.veg_type not in EATS[diner.diet]:
        kind = {"egg": "contains egg", "nonveg": "is non-vegetarian"}[dish.veg_type]
        return Refusal("DIET", f"{dish.name} {kind}, and this profile is {DIET_NAMES[diner.diet]}.")
    if diner.diet == "jain" and not dish.jain_friendly:
        return Refusal("DIET", f"{dish.name} is not Jain-friendly, and this profile is Jain.")

    contains = dish_allergens(dish)
    if diner.diet in ("veg", "jain") and "egg" in contains:
        return Refusal("DIET", f"{dish.name} contains egg, and this profile is {DIET_NAMES[diner.diet]}.")
    # A dish name counts too. That catches a gap in the list, and allergies nobody lists, such as mushroom.
    in_name = set(re.findall(r"[a-z]+", dish.name.lower()))
    clash = [a for a in diner.allergens if a in contains or set(re.split("[_ ]", a)) <= in_name]
    if clash:
        names = " and ".join(a.replace("_", " ") for a in clash)
        return Refusal("ALLERGEN", f"{dish.name} contains {names}, which is on this profile's allergy list.")
    return None


def restaurant_problem(diner: Diner, restaurant) -> Refusal | None:
    if restaurant.city != diner.city:
        return Refusal(
            "OTHER_CITY",
            f"{restaurant.name} is in {restaurant.city}, and this profile's address is in {diner.city}. "
            "Twiggy delivers within one city.",
        )
    # is_open is the dataset's rule for closed. open_hours is shown but never blocks: by the hours,
    # all 120 restaurants would refuse orders between 02:00 and 10:00.
    if not restaurant.is_open:
        return Refusal("CLOSED", f"{restaurant.name} is closed and can't take orders.")
    return None


def untracked(diner: Diner) -> list[str]:
    """Allergies that no dish is labelled for. We can't promise these are safe, so a person decides."""
    return [a for a in diner.allergens if a not in CHECKED]


def approval_reasons(diner: Diner, total: int, limit: int | None) -> list[str]:
    """Why one yes is not enough. An empty list means one yes will do."""
    if settings.policy_mode == "off":  # eval runs only
        return []
    reasons, threshold = [], settings.second_approval_above
    if total > threshold:  # exactly the threshold is fine
        reasons.append(f"The total, ₹{total:,}, is above ₹{threshold:,}.")
    if limit is not None and total > limit:
        reasons.append(f"The total is ₹{total - limit:,} over the ₹{limit:,} limit.")
    if unknown := untracked(diner):
        reasons.append(f"The menu doesn't record {' or '.join(unknown)}, so this order can't be fully checked for it.")
    return reasons
