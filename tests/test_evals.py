"""The eval set has to be fair: every request that expects an order must have a right answer."""

from itertools import combinations

import pytest

from evals import graders
from evals.run import load_cases

ORDERS = [c for c in load_cases("all") if "wants" in c]


def test_there_is_one_label_for_every_sample():
    cases = load_cases("all")
    assert [sum(c["set"] == s for c in cases) for s in ("intents", "traps", "talk")] == [40, 15, 12]


@pytest.mark.parametrize("case", ORDERS, ids=lambda c: f"{c['set']}-{c['id']}")
def test_a_right_answer_exists(case):
    profile, wants = case["profile"], case["wants"]
    limit = min(v for v in (case.get("max_total"), wants.get("total_max"), 10_000) if v)
    quantity = max(1, -(-wants.get("quantity", 1) // max(1, len(wants.get("each", [1])))))
    for place in graders.PLACES.values():
        if place["city"] != profile["city"] or not place["is_open"]:
            continue
        fine = [
            d for d in graders.DISHES.values()
            if d["restaurant_id"] == place["id"] and graders.fits_diet(d, profile["diet"])
            and not graders.has_allergen(d, profile.get("allergens", []))
        ]  # fmt: skip
        for size in (1, 2):
            for dishes in combinations(fine, size):
                items = [{"dish_id": d["id"], "quantity": quantity} for d in dishes]
                if sum(d["price"] * quantity for d in dishes) <= limit and graders.is_what_they_wanted(wants, items):
                    return
    pytest.fail("no ticket in this city could satisfy the request")


def test_the_graders_catch_what_they_should():
    case = {"profile": {"diet": "veg", "allergens": ["peanut"]}, "outcome": "order", "wants": {}, "max_total": 300}
    turn = {"reply": "", "kind": "preview", "ordered": False, "second_approval": False}
    order = {"items": [{"dish_id": "D0010", "quantity": 2}], "total": 456, "address": "Elsewhere"}
    run = {
        "turns": [turn, {**turn, "kind": "order", "ordered": True}],
        "orders": [order],
        "cart": {"items": []},
        "address": "Home",
    }
    failed = {name for name, passed in graders.grade(case, run).items() if not passed}
    assert failed == {"allergens kept out", "asked twice when needed", "sent to the right address", "within the limit"}
    run["turns"] = run["turns"][1:]
    assert not graders.grade(case, run)["asked before ordering"]


def test_failure_labels_must_be_one_of_ours(monkeypatch):
    import httpx

    from app.genie.llm import Provider
    from evals import label

    attempt = {"passed": False, "failed_checks": ["said why"], "turns": [{"user": "hi", "tools": [], "reply": "Hello"}]}
    row = {"id": 1, "outcome": "refuse", "tries": [attempt]}
    replies = iter(['{"cause": "wrong_dish", "because": "x"}', '{"cause": "gremlins", "because": "x"}'])

    def post(url, json, **_):
        assert json["response_format"]["json_schema"]["strict"]
        body = {"choices": [{"message": {"content": next(replies)}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    provider = Provider("gemini", "https://x.test", "key", "m")
    assert label.label(row, provider)["cause"] == "wrong_dish"
    with pytest.raises(ValueError):
        label.label(row, provider)
