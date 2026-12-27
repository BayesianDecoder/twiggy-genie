"""Carts, confirmations and the order clock."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select

from app import cart, orders
from app.config import settings
from app.db import Order, Restaurant, transaction
from app.policy import Refused


def refused(code, function, *args, **kwargs):
    with pytest.raises(Refused) as no:
        function(*args, **kwargs)
    assert no.value.code == code, no.value.message
    return no.value


def count_orders(user):
    with transaction() as s:
        return s.scalar(select(func.count()).select_from(Order).where(Order.user_id == user.id))


def test_no_order_without_a_preview(account):
    user = account()
    user.do(cart.add, "D0001")
    refused("BAD_CONFIRMATION", user.do, orders.place, "cnf_invented")
    refused("BAD_CONFIRMATION", user.do, orders.place, "")
    assert count_orders(user) == 0


def test_a_confirmation_works_once(account):
    user = account()
    user.do(cart.add, "D0001")
    preview = user.do(orders.preview)
    placed = user.do(orders.place, preview.confirmation_id)
    assert placed.status == "placed" and placed.order.total == 343
    again = refused("ALREADY_USED", user.do, orders.place, preview.confirmation_id)
    assert placed.order.order_id in again.message
    assert count_orders(user) == 1


def test_a_confirmation_expires(account, later):
    user = account()
    user.do(cart.add, "D0001")
    preview = user.do(orders.preview)
    later(settings.confirmation_seconds + 1)
    refused("EXPIRED", user.do, orders.place, preview.confirmation_id)
    assert count_orders(user) == 0


def test_a_confirmation_belongs_to_one_user(account):
    user, thief = account(), account()
    user.do(cart.add, "D0001")
    thief.do(cart.add, "D0001")
    preview = user.do(orders.preview)
    refused("BAD_CONFIRMATION", thief.do, orders.place, preview.confirmation_id)


def test_changing_the_cart_cancels_the_confirmation(account):
    user = account()
    user.do(cart.add, "D0001")
    preview = user.do(orders.preview)
    user.do(cart.set_quantity, "D0001", 2)
    refused("CART_CHANGED", user.do, orders.place, preview.confirmation_id)


def test_a_different_cart_with_the_same_total_is_still_a_different_cart(account):
    user = account()
    user.do(cart.add, "D0001")
    preview = user.do(orders.preview)
    user.do(cart.add, "D0006")  # also 343
    user.do(cart.set_quantity, "D0001", 0)
    assert user.do(cart.view).total == preview.cart.total
    refused("CART_CHANGED", user.do, orders.place, preview.confirmation_id)


def test_the_profile_is_checked_again_when_placing(account):
    user = account(diet="nonveg")
    user.do(cart.add, "D0010")  # Lemon Rice, has peanut
    preview = user.do(orders.preview)
    user.edit(allergens=["peanut"])
    refused("ALLERGEN", user.do, orders.place, preview.confirmation_id)
    refused("ALLERGEN", user.do, orders.preview)
    assert count_orders(user) == 0


def test_a_restaurant_that_closes_after_the_preview(account):
    user = account()
    user.do(cart.add, "D0001")
    preview = user.do(orders.preview)
    try:
        with transaction() as s:
            s.get(Restaurant, "R001").is_open = False
        refused("CLOSED", user.do, orders.place, preview.confirmation_id)
    finally:
        with transaction() as s:
            s.get(Restaurant, "R001").is_open = True
    assert user.do(orders.place, preview.confirmation_id).status == "placed"


def test_above_2000_needs_two_separate_yeses(account):
    user = account()
    user.do(cart.add, "D0001", 6)
    preview = user.do(orders.preview)
    assert preview.needs_second_approval and preview.cart.total == 2058
    first = user.do(orders.place, preview.confirmation_id)
    assert first.status == "needs_second_approval" and first.order is None and count_orders(user) == 0
    refused("ALREADY_USED", user.do, orders.place, preview.confirmation_id)
    second = user.do(orders.place, first.confirmation_id)
    assert second.status == "placed" and count_orders(user) == 1


def test_a_stated_limit_can_only_be_stricter_than_the_budget(account):
    user = account(budget=500)
    user.do(cart.add, "D0001")  # 343
    assert not user.do(orders.preview).reasons
    assert user.do(orders.preview, 300).reasons
    user.do(cart.set_quantity, "D0001", 2)  # 686
    assert user.do(orders.preview, 5000).reasons


def test_ten_requests_racing_with_one_confirmation_make_one_order(account):
    user = account()
    user.do(cart.add, "D0001")
    preview = user.do(orders.preview)

    def attempt(_):
        try:
            return user.do(orders.place, preview.confirmation_id).status
        except Refused as no:
            return no.code

    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(attempt, range(10)))
    assert results.count("placed") == 1 and count_orders(user) == 1, results


def test_cart_rules(account):
    user = account()
    refused("DIET", user.do, cart.add, "D0002")  # Chettinad Chicken
    refused("CLOSED", user.do, cart.add, "D0305")  # at R013
    refused("OTHER_CITY", user.do, cart.add, "D0027")  # at R002, Mumbai
    refused("NOT_FOUND", user.do, cart.add, "D9999")
    refused("BAD_QUANTITY", user.do, cart.add, "D0001", 51)
    refused("EMPTY_CART", user.do, orders.preview)
    refused("NOT_IN_CART", user.do, cart.set_quantity, "D0001", 2)
    assert user.do(cart.view).items == []


def test_one_cart_holds_one_restaurant(account):
    user = account()
    user.do(cart.add, "D0001")
    other = "D2114"  # at R085, also in Bengaluru
    refused("OTHER_RESTAURANT", user.do, cart.add, other)
    view = user.do(cart.add, other, 1, True)
    assert [i.dish_id for i in view.items] == [other]


def test_adding_twice_adds_up_and_zero_removes(account):
    user = account()
    user.do(cart.add, "D0001")
    assert user.do(cart.add, "D0001", 2).items[0].quantity == 3
    assert user.do(cart.set_quantity, "D0001", 0).restaurant_id is None


def test_the_order_clock(account, later):
    user = account()
    user.do(cart.add, "D0001")
    order = user.do(orders.place, user.do(orders.preview).confirmation_id).order
    seen = [order.status]
    for wait in (45, 45, 90, 120):
        later(wait)
        seen.append(user.do(orders.track, order.order_id).status)
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def test_cancelling(account, later):
    user = account()
    user.do(cart.add, "D0001")
    order = user.do(orders.place, user.do(orders.preview).confirmation_id).order
    assert user.do(orders.cancel, order.order_id).status == "CANCELLED"
    later(1000)
    assert user.do(orders.track, order.order_id).status == "CANCELLED"

    user.do(cart.add, "D0001")
    order = user.do(orders.place, user.do(orders.preview).confirmation_id).order
    later(95)
    refused("TOO_LATE", user.do, orders.cancel, order.order_id)
    refused("NOT_FOUND", account().do, orders.track, order.order_id)


def test_the_usual_comes_only_from_delivered_orders(account, later):
    user = account()
    user.do(cart.add, "D0001")
    user.do(orders.place, user.do(orders.preview).confirmation_id)
    assert user.do(orders.usuals) == []  # still on its way
    later(301)
    assert user.do(orders.usuals)[0]["items"][0].dish_id == "D0001"
