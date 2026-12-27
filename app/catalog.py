"""Restaurants and dishes, loaded once into memory.

The menu is 3,000 rows and never changes while the server runs, so a search can be a plain loop.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import select

from . import db, policy, words
from .config import settings
from .policy import Diner, Refused
from .schemas import Dish, Menu, MenuDish, RestaurantResult


@dataclass(frozen=True)
class Place:
    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


@dataclass(frozen=True)
class Item:
    """A dish joined to its label and its restaurant."""

    id: str
    name: str
    base_name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: tuple[str, ...]
    extra_allergens: tuple[str, ...]
    price: int
    prep_minutes: int
    rating: float
    main_ingredient: str
    course: str
    words: frozenset[str]
    place: Place


@dataclass(frozen=True)
class Catalog:
    places: dict[str, Place]
    items: dict[str, Item]
    vocabulary: frozenset[str]
    centres: dict[str, tuple[float, float]]


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    with db.transaction() as s:
        places = {
            r.id: Place(r.id, r.name, r.city, r.cuisine, r.lat, r.lng, r.rating, r.open_hours, r.is_open, r.price_band)
            for r in s.scalars(select(db.Restaurant))
        }
        rows = s.execute(select(db.Dish, db.DishLabel).join(db.DishLabel)).all()
    items = {}
    for d, label in sorted(rows, key=lambda row: row[0].id):
        place = places[d.restaurant_id]
        text = [d.name, place.cuisine, label.search_words, label.main_ingredient, label.course, label.weight]
        text += ["breakfast"] * label.breakfast + ["nonveg"] * (d.veg_type == "nonveg")
        items[d.id] = Item(
            id=d.id, name=d.name, base_name=d.base_name, veg_type=d.veg_type, jain_friendly=d.jain_friendly,
            spice_level=d.spice_level, allergens=tuple(d.allergens), extra_allergens=tuple(label.extra_allergens),
            price=d.price, prep_minutes=d.prep_minutes, rating=d.rating, main_ingredient=label.main_ingredient,
            course=label.course, words=frozenset(words.split(" ".join(text))), place=place,
        )  # fmt: skip
    centres = {}
    for city in policy.CITIES:
        here = [p for p in places.values() if p.city == city]
        centres[city] = (sum(p.lat for p in here) / len(here), sum(p.lng for p in here) / len(here))
    vocabulary = frozenset(word for item in items.values() for word in item.words)
    return Catalog(places, items, vocabulary, centres)


# --- Distance and time ------------------------------------------------------------------------


def kilometres(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance on a sphere (the haversine formula)."""
    a, b = math.radians(lat1), math.radians(lat2)
    h = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def travel_minutes(diner: Diner, place: Place) -> int:
    return math.ceil(kilometres(diner.lat, diner.lng, place.lat, place.lng) / settings.travel_kmph * 60)


# --- Turning rows into results ----------------------------------------------------------------


def dish_fields(item: Item, travel: int) -> dict:
    return dict(
        dish_id=item.id, name=item.name, price=item.price, veg_type=item.veg_type,
        jain_friendly=item.jain_friendly, spice_level=item.spice_level,
        allergens=sorted(policy.dish_allergens(item)), rating=item.rating, eta_minutes=item.prep_minutes + travel,
    )  # fmt: skip


def best_first(diner: Diner, sort_by: str = "rating"):
    """A sort key. Rating decides unless the user asked for the cheapest, the fastest or the mildest."""

    def key(i: Item):
        minutes = i.prep_minutes + travel_minutes(diner, i.place)
        first = {"price": i.price, "time": minutes, "spice": i.spice_level}.get(sort_by, 0)
        return (first, -i.rating, minutes, i.price, i.id)

    return key


def group(diner: Diner, items: list[Item], restaurants: int, per_restaurant: int = 3) -> list[RestaurantResult]:
    """Keep the given order, and show different dishes before different sizes of the same one."""
    by_place: dict[str, list[Item]] = {}
    for item in items:
        by_place.setdefault(item.place.id, []).append(item)
    results = []
    for found in list(by_place.values())[:restaurants]:
        first_of_each = list({i.base_name: i for i in reversed(found)}.values())[::-1]
        chosen = (first_of_each + [i for i in found if i not in first_of_each])[:per_restaurant]
        place, travel = found[0].place, travel_minutes(diner, found[0].place)
        results.append(
            RestaurantResult(
                restaurant_id=place.id, name=place.name, cuisine=place.cuisine, rating=place.rating,
                price_band=place.price_band, travel_minutes=travel, dishes=[Dish(**dish_fields(i, travel)) for i in chosen],
            )
        )  # fmt: skip
    return results


def find_place(restaurant_id: str) -> Place:
    place = catalog().places.get(str(restaurant_id).strip().upper())
    if place is None:
        raise Refused("NOT_FOUND", f"There is no restaurant with the id {restaurant_id}. Use search_restaurants.")
    return place


def find_item(dish_id: str) -> Item:
    item = catalog().items.get(str(dish_id).strip().upper())
    if item is None:
        raise Refused("NOT_FOUND", f"There is no dish with the id {dish_id}. Use search_restaurants or get_menu.")
    return item


def menu(diner: Diner, restaurant_id: str) -> Menu:
    """All 25 dishes, with the unsafe ones marked rather than hidden, so Genie can say why."""
    place = find_place(restaurant_id)
    travel = travel_minutes(diner, place)
    blocked = policy.restaurant_problem(diner, place)
    dishes = []
    for item in catalog().items.values():
        if item.place is place:
            problem = policy.dish_problem(diner, item)
            dishes.append(
                MenuDish(
                    **dish_fields(item, travel), allowed=problem is None, why_not=problem.message if problem else None
                )
            )
    return Menu(
        restaurant_id=place.id, name=place.name, city=place.city, cuisine=place.cuisine, rating=place.rating,
        open_hours=place.open_hours, can_order=blocked is None, note=blocked.message if blocked else None,
        travel_minutes=travel, dishes=dishes,
    )  # fmt: skip
