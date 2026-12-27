"""One cart per user, one restaurant per cart.

The safety rules run when a dish is added, and again at preview and at placing (see orders.py).
Every change raises the cart's version, which cancels any confirmation made for an earlier one.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import policy
from .accounts import as_diner
from .catalog import Item, find_item, travel_minutes
from .config import settings
from .db import Cart, CartItem, Restaurant, User
from .policy import Refused
from .schemas import CartLine, CartView


def lock(s: Session, user: User) -> Cart:
    """Take the user's cart for the rest of this transaction, so two requests can't both change it."""
    return s.get(Cart, user.id, with_for_update=True)


def contents(s: Session, user: User) -> list[tuple[Item, int]]:
    rows = s.scalars(select(CartItem).where(CartItem.user_id == user.id).order_by(CartItem.dish_id))
    return [(find_item(row.dish_id), row.quantity) for row in rows]


def line(item: Item, name: str, price: int, quantity: int) -> CartLine:
    """One line of a cart or an order. An order passes the name and price it was placed at."""
    return CartLine(
        dish_id=item.id, name=name, veg_type=item.veg_type, spice_level=item.spice_level, price=price,
        quantity=quantity, line_total=price * quantity,
    )  # fmt: skip


def refuse_if_unsafe(s: Session, user: User, item: Item) -> None:
    diner = as_diner(user)
    # The restaurant is read from the database, not from memory: it may have closed a second ago.
    restaurant = s.get(Restaurant, item.place.id)
    problem = policy.dish_problem(diner, item) or policy.restaurant_problem(diner, restaurant)
    if problem:
        raise Refused(problem.code, problem.message, dish_id=item.id)


def view(s: Session, user: User) -> CartView:
    items = contents(s, user)
    if not items:
        return CartView(restaurant_id=None, restaurant_name=None, items=[], total=0, eta_minutes=None, warnings=[])
    place, total = items[0][0].place, sum(item.price * quantity for item, quantity in items)
    warnings = []
    if user.budget is not None and total > user.budget:
        warnings.append(f"₹{total:,} is over the ₹{user.budget:,} budget.")
    return CartView(
        restaurant_id=place.id,
        restaurant_name=place.name,
        items=[line(item, item.name, item.price, quantity) for item, quantity in items],
        total=total,
        # The kitchen cooks in parallel, so the slowest dish decides.
        eta_minutes=max(i.prep_minutes for i, _ in items) + travel_minutes(as_diner(user), place),
        warnings=warnings,
    )


def add(s: Session, user: User, dish_id: str, quantity: int = 1, replace_cart: bool = False) -> CartView:
    item, cart = find_item(dish_id), lock(s, user)
    refuse_if_unsafe(s, user, item)
    if cart.restaurant_id and cart.restaurant_id != item.place.id:
        if not replace_cart:
            current = view(s, user)
            raise Refused(
                "OTHER_RESTAURANT",
                f"The cart already has food from {current.restaurant_name}, and one order is one restaurant. "
                f"To drop it and order from {item.place.name} instead, call again with replace_cart=true.",
            )
        clear(s, user)
    row = s.get(CartItem, (user.id, item.id))
    new_quantity = quantity + (row.quantity if row else 0)
    if quantity < 1 or new_quantity > settings.max_quantity:
        raise Refused("BAD_QUANTITY", f"Quantity must be between 1 and {settings.max_quantity} for one dish.")
    if row:
        row.quantity = new_quantity
    else:
        s.add(CartItem(user_id=user.id, dish_id=item.id, quantity=quantity))
    cart.restaurant_id = item.place.id
    cart.version += 1
    s.flush()
    return view(s, user)


def set_quantity(s: Session, user: User, dish_id: str, quantity: int) -> CartView:
    """The new total for one dish, not an amount to add. Zero removes it."""
    item, cart = find_item(dish_id), lock(s, user)
    row = s.get(CartItem, (user.id, item.id))
    if row is None:
        raise Refused("NOT_IN_CART", f"{item.name} is not in the cart. Use add_to_cart to add it.")
    if not 0 <= quantity <= settings.max_quantity:
        raise Refused("BAD_QUANTITY", f"Quantity must be between 0 and {settings.max_quantity}.")
    if quantity == 0:
        s.delete(row)
    else:
        refuse_if_unsafe(s, user, item)
        row.quantity = quantity
    cart.version += 1
    s.flush()
    if not contents(s, user):
        cart.restaurant_id = None
    return view(s, user)


def clear(s: Session, user: User) -> None:
    cart = lock(s, user)
    s.execute(delete(CartItem).where(CartItem.user_id == user.id))
    s.expire_all()
    cart.restaurant_id = None
    cart.version += 1
    s.flush()
