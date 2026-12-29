"""Search, and an honest answer when nothing fits.

An empty list tells a model nothing, so it guesses. Every search here returns a status that says
which rule or limit emptied the list, and the closest safe dishes instead.

There is no vector search. The 3,000 dishes are only 46 different dishes, and matching words finds
them exactly, for free, with nothing to host.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import get_close_matches
from functools import lru_cache

from . import policy, words
from .catalog import Item, Place, best_first, catalog, group, travel_minutes
from .policy import Diner
from .schemas import SearchResult


@lru_cache(maxsize=1)
def _by_sound() -> dict[str, str]:
    """Every word on the menu under its phonetic key, so a misheard word can find the real one."""
    index: dict[str, str] = {}
    for word in sorted(catalog().vocabulary):
        index.setdefault(words.sounds_like(word), word)
    return index


def _bones(word: str) -> str:
    """Just the consonants: 'chicken' and 'chikan' are both 'ckn'."""
    return re.sub(r"[aeiou]", "", words.sounds_like(word))


@lru_cache(maxsize=1)
def _by_bones() -> dict[str, list[str]]:
    """The menu under its consonants. Hindi writes vowels loosely and speech hears them worse,
    but the consonants survive: of the 130 words on this menu only butter and bhature collide."""
    index: dict[str, list[str]] = {}
    for word in sorted(catalog().vocabulary):
        if len(bones := _bones(word)) >= 3:  # fewer consonants than that matches far too much
            index.setdefault(bones, []).append(word)
    return index


@dataclass
class Query:
    text: str = ""
    cuisine: str = ""
    diet: str | None = None
    avoid: tuple[str, ...] = ()
    max_price: int | None = None
    max_eta: int | None = None
    min_rating: float | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    sort_by: str | None = None
    limit: int = 5


def search(diner: Diner, query: Query) -> SearchResult:
    return _Search(diner, query).run()


def _lowest(*values):
    return min((v for v in values if v is not None), default=None)


def _highest(*values):
    return max((v for v in values if v is not None), default=None)


@dataclass
class _Search:
    diner: Diner
    query: Query
    notes: list[str] = field(default_factory=list)

    def __post_init__(self):
        """Combine what the tool was asked with what the text says. Everything can only get stricter."""
        q, diner = self.query, self.diner
        ask = words.read(f"{q.text} {q.cuisine}")
        # Devanagari spells its vowels loosely and speech hears them worse, so when the request
        # was written in it, let a word match on consonants alone. Latin text stays strict:
        # there "point" is the restaurant's name, not a misspelling of peanut.
        said_in_hindi = not f"{q.text} {q.cuisine}".isascii()
        self.asked = [self.fix_typo(word, vowels_unsure=said_in_hindi) for word in ask.words]
        diet = policy.stricter_diet(policy.stricter_diet(diner.diet, q.diet), ask.diet)
        avoid = tuple(sorted({*diner.allergens, *ask.avoid, *policy.read_allergens(q.avoid)}))
        self.eater = Diner(diet, avoid, diner.city, diner.lat, diner.lng, diner.budget)
        # The profile's budget is a default, not a safety rule, so a stated price replaces it.
        self.max_price = _lowest(q.max_price, ask.max_price) or diner.budget
        self.max_eta = _lowest(q.max_eta, ask.max_eta)
        self.min_rating = _highest(q.min_rating, ask.min_rating)
        self.min_spice = _highest(q.min_spice, ask.min_spice)
        self.max_spice = _lowest(q.max_spice, ask.max_spice)
        self.order = best_first(diner, q.sort_by or ask.sort_by or "rating")

    def fix_typo(self, word: str, vowels_unsure: bool = False) -> str:
        """So that "biriyani" finds biryani, and "panner" finds paneer. The change is in the answer.

        A typed word and a misheard word go wrong differently, so there are four tries, surest
        first. Typing slips on letters, so compare spellings. Speech slips on sounds, so compare
        sounds. Each try only runs when the one before it found nothing.
        """
        vocabulary = catalog().vocabulary
        if word in vocabulary:
            return word
        by_sound, sound = _by_sound(), words.sounds_like(word)
        # Three sounds are enough to trust an exact match: "phish" keys to "fis" and is fish. A
        # fuzzy match needs four, because two or three sounds look alike across half the menu.
        if len(sound) >= 3 and sound in by_sound:
            # Sounding exactly alike beats looking a bit alike: "panir" is paneer, not Pani Puri.
            close = [by_sound[sound]]
        elif close := get_close_matches(word, vocabulary, n=1, cutoff=0.8):
            pass  # close is bound to [] when this finds nothing, which the tries below rely on
        elif vowels_unsure and len(same_bones := _by_bones().get(_bones(word), [])) == 1:
            # Same consonants, any vowels: "chikan" is chicken, "matan" is mutton. Hindi writes
            # its vowels loosely and speech hears them worse. Only when the consonants point at
            # one word: butter and bhature are both "btr", and guessing there would be a lie.
            close = same_bones
        elif len(sound) >= 4 and (near := get_close_matches(sound, list(by_sound), n=1, cutoff=0.82)):
            close = [by_sound[near[0]]]
        if not close:
            return word
        self.notes.append(f"read '{word}' as '{close[0]}'")
        return close[0]

    # --- One dish at a time ---------------------------------------------------------------

    def minutes(self, item: Item) -> int:
        return item.prep_minutes + travel_minutes(self.diner, item.place)

    def missed_limit(self, item: Item) -> str | None:
        """Which of the user's wishes this dish misses. Safety is separate: see policy.dish_problem."""
        if self.max_price is not None and item.price > self.max_price:
            return "price"
        if self.max_eta is not None and self.minutes(item) > self.max_eta:
            return "time"
        if self.min_rating is not None and item.place.rating < self.min_rating:
            return "restaurant rating"
        if self.min_spice is not None and item.spice_level < self.min_spice:
            return "spice"
        if self.max_spice is not None and item.spice_level > self.max_spice:
            return "spice"
        return None

    def fits(self, item: Item) -> bool:
        return item.place.is_open and not policy.dish_problem(self.eater, item) and not self.missed_limit(item)

    # --- The search -----------------------------------------------------------------------

    def run(self) -> SearchResult:
        self.read_names()
        hits = [i for i in self.candidates if set(self.known) <= i.words]
        local = [i for i in hits if i.place.city == self.diner.city]
        good = sorted(filter(self.fits, local), key=self.order)
        if good:
            places = len({i.place.id for i in good})
            message = f"{len(good)} dishes at {places} restaurant{'s' if places > 1 else ''} fit."
            if not self.asked:
                message += " No dish or restaurant was named, so these are the best rated ones."
            return self.answer("match", message, found=good)
        status, message = self.why_nothing(hits, local)
        return self.answer(status, message, others=self.closest(hits))

    def read_names(self) -> None:
        """Do the words name a restaurant, dishes, or nothing we know?"""
        every, vocabulary = list(catalog().items.values()), catalog().vocabulary
        self.known = [w for w in self.asked if w in vocabulary]
        unknown = [w for w in self.asked if w not in vocabulary]
        self.named, full_name = _places_named(set(self.asked))
        if self.named and (full_name or unknown):
            in_names = {w for p in self.named for w in words.split(p.name)}
            self.known = [w for w in self.known if w not in in_names]
            self.candidates = [i for i in every if i.place in self.named]
            return
        self.named = []
        self.candidates = [] if unknown and not self.known else every
        if unknown and self.known:
            self.notes.append(f"nothing on any menu matches '{' '.join(unknown)}', so that part was ignored")

    def why_nothing(self, hits: list[Item], local: list[Item]) -> tuple[str, str]:
        """The status and the reason, most basic reason first."""
        label, city = " ".join(self.asked) or "that", self.diner.city
        if not hits:
            if self.named:
                return "not_on_menu", f"{self.named[0].name} does not sell '{' '.join(self.known)}'."
            places = catalog().places.values()
            if tuple(self.asked[:2]) in {tuple(words.split(p.name)[:2]) for p in places}:
                here = [p.name for p in places if p.city == city and p.is_open]
                close = get_close_matches(label.title(), here, n=3, cutoff=0.5)
                hint = f" Names here that look similar: {', '.join(close)}." if close else ""
                return "unknown_restaurant", f"No restaurant is called '{label}'.{hint}"
            return "not_on_menu", f"No restaurant on Twiggy sells '{label}'."
        if not local:
            where = ", ".join(sorted({i.place.city for i in hits}))
            if self.named:
                return (
                    "not_in_city",
                    f"{self.named[0].name} is in {where}, not {city}. Twiggy delivers within one city.",
                )
            return "not_in_city", f"Nobody in {city} sells '{label}'. It is sold in {where}."

        problems = {i.id: policy.dish_problem(self.eater, i) for i in local}
        safe = [i for i in local if problems[i.id] is None]
        if not safe:
            codes = Counter(p.code for p in problems.values())
            code = codes.most_common(1)[0][0]
            example = next(p.message for p in problems.values() if p.code == code)
            status = "blocked_by_allergy" if code == "ALLERGEN" else "blocked_by_diet"
            return status, f"All {len(local)} dishes for '{label}' are ruled out. {example}"
        near = [i for i in safe if i.place.is_open]
        if not near:
            return "closed", f"Everywhere in {city} that sells '{label}' is closed."

        missed = Counter(self.missed_limit(i) for i in near).most_common()
        cheapest = min(near, key=lambda i: (i.price, i.id))
        return "outside_limits", (
            f"{len(near)} dishes for '{label}' are safe, but each misses a limit "
            f"({', '.join(f'{limit}: {n}' for limit, n in missed)}). The cheapest is {cheapest.name} ({cheapest.id}) "
            f"at ₹{cheapest.price}, and the fastest takes {min(map(self.minutes, near))} minutes."
        )

    def closest(self, hits: list[Item]) -> list[Item]:
        """Up to three different dishes that do fit, most similar first."""

        def closeness(item: Item) -> int:
            return (
                3 * len(set(self.known) & item.words)
                + 2 * any(item.main_ingredient == h.main_ingredient for h in hits)
                + any(item.place.cuisine == h.place.cuisine for h in hits)
                + any(item.course == h.course for h in hits)
            )

        here = [i for i in catalog().items.values() if i.place.city == self.diner.city and self.fits(i)]
        kinds: dict[str, Item] = {}
        for item in sorted(here, key=lambda i: (-closeness(i), *self.order(i))):
            kinds.setdefault(item.base_name, item)
        return list(kinds.values())[:3]

    # --- The answer -----------------------------------------------------------------------

    def answer(self, status: str, message: str, found: list[Item] = (), others: list[Item] = ()) -> SearchResult:
        if unsure := [a for a in self.eater.allergens if a not in policy.CHECKED]:
            self.notes.append(f"the menu does not record {', '.join(unsure)}, so this could not be checked for it")
        return SearchResult(
            status=status,
            message=" ".join([message, *(f"Note: {n}." for n in self.notes)]),
            applied=self.applied(),
            restaurants=group(self.diner, list(found), self.query.limit),
            alternatives=group(self.diner, list(others), 3),
        )

    def applied(self) -> list[str]:
        parts = [f"{policy.DIET_NAMES[self.eater.diet]} diet", f"in {self.diner.city}"]
        parts += [f"no {a.replace('_', ' ')}" for a in self.eater.allergens]
        for value, text in (
            (self.max_price, "₹{} or less each"), (self.max_eta, "within {} minutes"),
            (self.min_rating, "restaurants rated {} or more"), (self.min_spice, "spice {} or more"),
            (self.max_spice, "spice {} or less"),
        ):  # fmt: skip
            parts += [text.format(value)] if value is not None else []
        return parts


def _places_named(wanted: set[str]) -> tuple[list[Place], bool]:
    """Restaurants the words name, and whether they gave a full name such as 'Dosa Junction 7'."""
    places = [(p, set(words.split(p.name))) for p in catalog().places.values()]
    full = [p for p, name in places if name <= wanted]
    if full:
        return full, True
    return [p for p, name in places if len(wanted) >= 2 and wanted <= name], False
