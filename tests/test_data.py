"""The dataset, and the claims the design rests on."""

import json
from collections import Counter

import pytest

from app import policy, seed
from app.catalog import catalog
from app.config import DATA_DIR

RAW = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))


def test_everything_loaded_with_its_original_id():
    assert len(catalog().places) == 120 and len(catalog().items) == 3000
    first = catalog().items["D0001"]
    assert (first.name, first.price, first.place.id) == ("Mysore Masala Dosa", 343, "R001")


def test_3000_dishes_are_46_dishes_and_each_has_a_label():
    names = {seed.base_name(d["name"]) for d in RAW}
    assert len(names) == 46 == len(seed.read_labels())
    assert names == {label["base_name"] for label in seed.read_labels()}
    assert "Veg Thali (Coastal)" in names  # its bracket is part of the name, not a size


def test_seeding_twice_changes_nothing():
    assert seed.seed() == "already seeded"


@pytest.mark.parametrize(
    "change", [{"price": 0}, {"veg_type": "vegan"}, {"spice_level": 9}, {"restaurant_id": "R999"}, {"name": "Pizza"}]
)
def test_bad_data_stops_the_load(change):
    restaurants = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    broken = [{**RAW[0], **change}, *RAW[1:]]
    with pytest.raises(ValueError, match="1 problems"):
        seed.check(restaurants, broken, seed.read_labels())


def test_our_labels_add_only_fish():
    """The dataset has no fish allergen. That is the one gap the labels close."""
    added = Counter()
    for item in catalog().items.values():
        for allergen in policy.dish_allergens(item) - set(item.allergens):
            added[(item.base_name, allergen)] += 1
    assert added == {("Fish Fry", "fish"): 93}
