"""The load pipeline: dataset files in, checked and labelled tables out. Runs once per database.

python -m app.seed
"""

from __future__ import annotations

import csv
import json
import re

from sqlalchemy import func, select

from .config import DATA_DIR
from .db import Dish, DishLabel, Restaurant, RestaurantText, create_tables, transaction

# Only a final size is removed. "Veg Thali (Coastal)" keeps its bracket: that is its name.
SIZE = re.compile(r" \((Regular|Large|Combo|Special)\)$")

RESTAURANT_FIELDS = ("id", "name", "city", "cuisine", "lat", "lng", "rating", "open_hours", "is_open", "price_band")
DISH_FIELDS = (
    "id", "restaurant_id", "name", "veg_type", "jain_friendly",
    "spice_level", "allergens", "price", "prep_minutes", "rating",
)  # fmt: skip


def base_name(name: str) -> str:
    return SIZE.sub("", name)


def read_labels() -> list[dict]:
    with open(DATA_DIR / "dish_labels.csv", newline="", encoding="utf-8") as f:
        return [
            {**row, "extra_allergens": row["extra_allergens"].split(";") if row["extra_allergens"] else [],
             "breakfast": row["breakfast"] == "yes"}
            for row in csv.DictReader(f)
        ]  # fmt: skip


def check(restaurants: list[dict], dishes: list[dict], labels: list[dict]) -> None:
    """Stop on bad data. A wrong allergen that loads quietly is worse than a server that won't start."""
    ids = {r["id"] for r in restaurants}
    known = {label["base_name"] for label in labels}
    problems = []
    if len(ids) != 120 or len({d["id"] for d in dishes}) != 3000:
        problems.append("expected 120 restaurants and 3,000 dishes with unique ids")
    for d in dishes:
        if d["restaurant_id"] not in ids:
            problems.append(f"{d['id']}: unknown restaurant {d['restaurant_id']}")
        if d["veg_type"] not in ("veg", "egg", "nonveg"):
            problems.append(f"{d['id']}: unknown veg_type {d['veg_type']}")
        # The dataset README says 1 to 5, but 430 dishes have 0.
        if not 0 <= d["spice_level"] <= 5 or d["price"] <= 0 or d["prep_minutes"] <= 0:
            problems.append(f"{d['id']}: a number is out of range")
        if d["jain_friendly"] and d["veg_type"] != "veg":
            problems.append(f"{d['id']}: marked Jain-friendly but not veg")
        if base_name(d["name"]) not in known:
            problems.append(f"{d['id']}: no label for {base_name(d['name'])}")
    if problems:
        raise ValueError(f"{len(problems)} problems in the dataset, first: {problems[0]}")


def seed() -> str:
    create_tables()
    with transaction() as s:
        if s.scalar(select(func.count()).select_from(Dish)):
            return "already seeded"

    restaurants = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    labels = read_labels()
    check(restaurants, dishes, labels)

    with transaction() as s:
        s.add_all(Restaurant(**{k: r[k] for k in RESTAURANT_FIELDS}) for r in restaurants)
        s.add_all(DishLabel(**label) for label in labels)
        s.flush()
        # Descriptions go to their own table, away from everything a model can reach.
        s.add_all(RestaurantText(restaurant_id=r["id"], description=r["description"]) for r in restaurants)
        s.add_all(Dish(**{k: d[k] for k in DISH_FIELDS}, base_name=base_name(d["name"])) for d in dishes)
    return f"seeded {len(restaurants)} restaurants, {len(dishes)} dishes, {len(labels)} labels"


if __name__ == "__main__":
    print(seed())
