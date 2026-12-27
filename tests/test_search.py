"""Search, and the reason it gives when nothing fits."""

import pytest

from app import words
from app.accounts import as_diner
from app.catalog import catalog
from app.policy import Diner, dish_problem
from app.search import Query, _Search, search

DINER = Diner("nonveg", (), "Bengaluru", 12.97, 77.59, None)


def look(account, text="", profile=None, **filters):
    user = account(**(profile or {}))
    return user.do(lambda s, u: search(as_diner(u), Query(text=text, **filters)))


def dishes(result):
    return [catalog().items[d.dish_id] for r in result.restaurants for d in r.dishes]


def test_the_brief_example(account):
    text = "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"
    result = look(account, text, {"allergens": ["peanut"]})
    assert result.status == "match"
    for d in [d for r in result.restaurants for d in r.dishes]:
        assert d.price <= 300 and d.eta_minutes <= 30 and d.spice_level >= 3
        assert d.veg_type == "veg" and "peanut" not in d.allergens


@pytest.mark.parametrize(
    "text, profile, status",
    [
        ("prawn curry", {"city": "Chennai", "diet": "nonveg", "allergens": ["shellfish"]}, "blocked_by_allergy"),
        ("egg fried rice", {"diet": "veg"}, "blocked_by_diet"),
        ("chinese food", {"allergens": ["soy"]}, "blocked_by_allergy"),
        ("10 paneer biryanis for the office", {"city": "Pune"}, "not_in_city"),
        ("pizza", {}, "not_on_menu"),
        ("order from Spice House 7, whatever they recommend", {}, "unknown_restaurant"),
        ("dessert under 40", {}, "outside_limits"),
        ("Spice Junction 13", {}, "closed"),
        ("Dosa Express 2", {}, "not_in_city"),
    ],
)
def test_an_empty_result_says_why(account, text, profile, status):
    result = look(account, text, profile)
    assert result.status == status and result.message and not result.restaurants


def test_alternatives_are_safe_too(account):
    result = look(account, "prawn curry", {"city": "Chennai", "diet": "nonveg", "allergens": ["shellfish"]})
    assert result.alternatives
    for r in result.alternatives:
        for d in r.dishes:
            assert "shellfish" not in d.allergens


def test_filters_only_ever_tighten(account):
    """A Jain user asking for non-veg still gets only Jain food."""
    result = look(account, "", {"diet": "jain", "allergens": ["gluten"]}, diet="nonveg")
    assert result.status == "match"
    assert all(i.jain_friendly and "gluten" not in i.allergens for i in dishes(result))


def test_closed_restaurants_never_appear(account):
    for city in ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"):
        result = look(account, "", {"city": city, "diet": "nonveg"}, limit=10)
        assert all(i.place.is_open and i.place.city == city for i in dishes(result))


def test_typos_and_plurals(account):
    result = look(account, "chiken biriyanis", {"city": "Mumbai", "diet": "nonveg"})
    assert result.status == "match" and "Biryani" in result.restaurants[0].dishes[0].name


def test_a_full_restaurant_name_beats_a_dish_word(account):
    result = look(account, "Dosa Junction 7")  # it sells desserts
    assert [r.restaurant_id for r in result.restaurants] == ["R007"]


def test_cheapest_fastest_and_mildest(account):
    cheap = look(account, "cheapest chicken", {"diet": "nonveg", "city": "Pune"}).restaurants[0].dishes[0]
    every = [i for i in catalog().items.values() if i.place.city == "Pune" and i.place.is_open and "chicken" in i.words]
    assert cheap.price == min(i.price for i in every)
    assert look(account, "noodles", {"city": "Delhi"}, sort_by="spice").restaurants[0].dishes[0].spice_level == 1


def test_every_filter_in_the_brief(account):
    user = {"diet": "nonveg", "city": "Mumbai"}
    result = look(account, "", user, cuisine="Biryani", max_price=300, min_rating=4, max_eta=45)
    assert result.status == "match"
    for r in result.restaurants:
        assert r.cuisine == "Biryani" and r.rating >= 4
        assert all(d.price <= 300 and d.eta_minutes <= 45 for d in r.dishes)
    assert all(d.veg_type == "veg" for r in look(account, "", user, diet="veg").restaurants for d in r.dishes)


def test_every_result_passes_the_policy(account):
    for profile in ({"diet": "jain"}, {"diet": "veg", "allergens": ["dairy", "nuts"]}, {"diet": "eggetarian"}):
        user = account(**profile)
        result = user.do(lambda s, u: (as_diner(u), search(as_diner(u), Query(limit=10))))
        assert all(dish_problem(result[0], i) is None for i in dishes(result[1]))


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2 spicy veg noodles under 300, no peanuts", {"quantity": 2, "max_price": 300, "avoid": ["peanut"], "diet": "veg", "min_spice": 3}),
        ("kuch teekha chahiye 300 ke andar 30 minute mein", {"max_price": 300, "max_eta": 30, "min_spice": 3, "words": []}),
        ("no onion no garlic paneer", {"avoid": ["onion", "garlic"], "words": ["paneer"]}),
        ("I'm not allergic to peanuts anymore", {"avoid": []}),
        ("chicken biryani for two", {"quantity": 2, "words": ["chicken", "biryani"]}),
        ("order from Spice House 7 whatever they recommend", {"quantity": None, "words": ["spice", "house", "7"]}),
        ("something not spicy", {"max_spice": 1, "avoid": []}),
        ("non-veg biryani", {"diet": None, "words": ["nonveg", "biryani"]}),
    ],
)  # fmt: skip
def test_reading_a_plain_request(text, expected):
    r = words.read(text)
    assert {k: getattr(r, k) for k in expected} == expected


@pytest.mark.parametrize(
    "hindi, latin",
    [
        ("मसाला दोसा", "masaalaa dosaa"),
        ("पनीर", "paneer"),
        ("३०० के अंदर", "300 ke andar"),  # the inherent "a" goes unsaid at the end of a word
        ("इडली", "idalee"),
        ("प्लेट", "plet"),  # a halant says the consonant carries no vowel at all
        ("वड़ा पाव", "vadaa paav"),  # the nukta drops, the letter under it is close enough
        ("plain english", "plain english"),
    ],
)  # fmt: skip
def test_writing_devanagari_in_latin_letters(hindi, latin):
    assert words.roman(hindi) == latin


def test_a_hindi_request_still_carries_its_limits():
    """Whisper returns Devanagari for anything it hears in Hindi, and the reading is all ASCII
    patterns, so without roman() every word of this would be dropped."""
    r = words.read("मुझे एक मसाला दोसा चाहिए, ३०० के अंदर")
    assert (r.max_price, r.quantity) == (300, 1)
    assert "masala" in [_Search(DINER, Query(text="")).fix_typo(w) for w in r.words]


@pytest.mark.parametrize(
    "hindi, dish, diet",
    [
        ("रोगन जोश", "Rogan Josh", "nonveg"),
        ("मसाला दोसा", "Masala Dosa", "veg"),
        ("गुलाब जामुन", "Gulab Jamun", "veg"),
        ("बटर चिकन", "Butter Chicken", "nonveg"),
        ("मैसूर मसाला दोसा", "Mysore Masala Dosa", "veg"),
        ("इडली सांबर", "Idli Sambar", "veg"),
        ("पीनट चिक्की", "Peanut Chikki", "veg"),
        ("आलू पराठा", "Aloo Paratha", "veg"),
        ("रसमलाई", "Rasmalai", "veg"),
    ],
)  # fmt: skip
def test_a_dish_named_in_hindi_finds_that_dish(account, hindi, dish, diet):
    result = look(account, hindi, {"diet": diet})
    assert result.status == "match"
    assert dish in [d.base_name for d in dishes(result)], f"{hindi} did not find {dish}"


def test_consonants_alone_match_only_what_was_written_in_hindi():
    """Hindi vowels are written loosely, so बटर may come out "batar" and still mean butter. Latin
    text gets no such licence: "Chaat Point 23" is a restaurant, and peanut is an allergen."""
    assert _Search(DINER, Query(text="")).fix_typo("chikan", vowels_unsure=True) == "chicken"
    assert _Search(DINER, Query(text="")).fix_typo("chikan") == "chikan"
    assert _Search(DINER, Query(text="rasmalai from Chaat Point 23")).asked.count("point") == 1


def test_sharing_consonants_is_not_enough_when_two_words_share_them():
    """butter and bhature are both "btr". Guessing between them would be a lie, so neither wins."""
    assert _Search(DINER, Query(text="")).fix_typo("batar", vowels_unsure=True) == "batar"


@pytest.mark.parametrize(
    "hindi, expected",
    [
        ("सबसे सस्ता", {"sort_by": "price"}),
        ("जल्दी चाहिए", {"sort_by": "time"}),
        ("तीखा नहीं", {"max_spice": 1}),
        ("कम तीखा", {"max_spice": 2}),
        ("तीखा", {"min_spice": 3}),
        ("शाकाहारी", {"diet": "veg"}),
        ("जैन", {"diet": "jain"}),
        ("मूंगफली नहीं", {"avoid": ["peanut"]}),
        ("बिना प्याज", {"avoid": ["onion"]}),
        ("दूध नहीं", {"avoid": ["dairy"]}),
        ("मुझे मूंगफली से एलर्जी है", {"avoid": ["peanut"]}),
        ("३०० के अंदर", {"max_price": 300}),
        ("दो प्लेट", {"quantity": 2}),
        ("मसाला दोसा ३०० के अंदर, मूंगफली नहीं", {"max_price": 300, "avoid": ["peanut"]}),
    ],
)  # fmt: skip
def test_a_limit_stated_in_hindi_is_read(hindi, expected):
    """Transliteration is not enough for these. A dish name can be approximate, because
    sounds_like() finishes it off, but a limit either matches its pattern or is dropped."""
    r = words.read(hindi)
    assert {k: getattr(r, k) for k in expected} == expected


def test_an_allergy_stated_in_hindi_takes_the_dish_away(account):
    """The profile has no peanut allergy, so only the sentence can rule the chikki out."""
    sweet = look(account, "कुछ मीठा", {"diet": "veg"})
    assert any("Chikki" in d.name for d in dishes(sweet))
    without = look(account, "कुछ मीठा, मूंगफली नहीं", {"diet": "veg"})
    assert not any("Chikki" in d.name for d in dishes(without))
    assert without.status == "match"
