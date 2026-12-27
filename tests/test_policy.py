"""The safety rules on their own, with no database and no model."""

from types import SimpleNamespace

import pytest

from app import policy
from app.policy import Diner, approval_reasons, dish_problem, read_allergens, read_city, read_diet


def dish(name="Plain Dish", veg_type="veg", jain=True, allergens=()):
    return SimpleNamespace(name=name, veg_type=veg_type, jain_friendly=jain, allergens=allergens, extra_allergens=())


@pytest.mark.parametrize(
    "diet, veg_type, jain, allowed",
    [
        ("veg", "veg", False, True), ("veg", "egg", False, False), ("veg", "nonveg", False, False),
        ("jain", "veg", True, True), ("jain", "veg", False, False), ("jain", "egg", False, False),
        ("eggetarian", "egg", False, True), ("eggetarian", "nonveg", False, False),
        ("nonveg", "nonveg", False, True),
    ],
)  # fmt: skip
def test_diets(diet, veg_type, jain, allowed):
    assert (dish_problem(Diner(diet), dish(veg_type=veg_type, jain=jain)) is None) == allowed


def test_listed_allergen_is_refused_and_named():
    problem = dish_problem(Diner("veg", ("peanut",)), dish("Lemon Rice", allergens=("peanut",)))
    assert problem.code == "ALLERGEN" and "peanut" in problem.message


def test_an_allergen_missing_from_the_list_is_caught_by_the_name():
    for allergy, name in (("fish", "Fish Fry (Large)"), ("egg", "Egg Curry"), ("tree_nut", "Tree Nut Burfi")):
        assert dish_problem(Diner("nonveg", (allergy,)), dish(name, "nonveg")).code == "ALLERGEN"


def test_an_allergy_the_data_does_not_track_is_caught_by_name_and_needs_a_second_yes():
    diner = Diner("veg", ("mushroom",))
    assert dish_problem(diner, dish("Mushroom Masala")).code == "ALLERGEN"
    assert dish_problem(diner, dish("Jeera Rice")) is None
    assert "mushroom" in approval_reasons(diner, 100, None)[0]


@pytest.mark.parametrize("total, asks", [(2000, False), (2001, True), (1999, False)])
def test_second_approval_starts_above_2000(total, asks):
    assert bool(approval_reasons(Diner("veg"), total, None)) == asks


def test_second_approval_over_a_stated_limit():
    assert approval_reasons(Diner("veg"), 301, 300) and not approval_reasons(Diner("veg"), 300, 300)


@pytest.mark.parametrize(
    "said, means",
    [
        ("Groundnuts, milk", ["dairy", "peanut"]), (["nuts"], ["peanut", "tree_nut"]), ("Tree-Nut", ["tree_nut"]),
        (["seafood"], ["fish", "shellfish"]), ("none", []), ([], []), (None, []), (["Mushrooms"], ["mushroom"]),
        ("lactose and wheat", ["dairy", "gluten"]), (["soy allergy", "eggs"], ["egg", "soy"]),
    ],
)  # fmt: skip
def test_reading_allergens(said, means):
    assert read_allergens(said) == means


def test_reading_diets_and_cities():
    assert read_diet("Non-Veg") == "nonveg" and read_diet("Vegetarian") == "veg"
    assert read_city("bangalore") == "Bengaluru" and read_city("New Delhi") == "Delhi"
    with pytest.raises(ValueError):
        read_diet("carnivore")
    with pytest.raises(ValueError):
        read_city("Varanasi")


def test_the_stricter_diet_always_wins():
    assert policy.stricter_diet("nonveg", "jain") == "jain" == policy.stricter_diet("jain", "nonveg")
    assert policy.stricter_diet("veg", None) == "veg"
