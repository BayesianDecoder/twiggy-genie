"""Preview, place, track and cancel.

place() is the only function in the project that creates an order, and it needs a confirmation id
that preview() made for this user, this exact cart and this price, less than five minutes ago.
The id lives in code and in the database, so no wording in a chat, a prompt or a restaurant
description can stand in for it.
"""

from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import cart as carts
from . import clock, policy
from .accounts import as_diner, new_id
from .catalog import find_item
from .config import settings
from .db import Confirmation, Order, OrderItem, User
from .policy import Refused
from .schemas import OrderView, PlaceResult, Preview


def _new_confirmation(s: Session, user: User, view, version: int, reasons: list[str], approvals: int) -> Confirmation:
    now = clock.now()
    row = Confirmation(
        id="cnf_" + secrets.token_urlsafe(16), user_id=user.id, cart_version=version, total=view.total,
        eta_minutes=view.eta_minutes, reasons=reasons, approvals=approvals, created_at=now,
        expires_at=now + settings.confirmation_seconds,
    )  # fmt: skip
    s.add(row)
    s.flush()
    return row


def preview(s: Session, user: User, max_total: int | None = None) -> Preview:
    """Check the cart again and make a confirmation id for it. Nothing is ordered."""
    cart = carts.lock(s, user)
    view = carts.view(s, user)
    if not view.items:
        raise Refused("EMPTY_CART", "The cart is empty. Add a dish first.")
    for item, _ in carts.contents(s, user):
        carts.refuse_if_unsafe(s, user, item)
    # A limit given in chat can only be stricter than the budget on the profile.
    limit = min((v for v in (max_total, user.budget) if v is not None), default=None)
    reasons = policy.approval_reasons(as_diner(user), view.total, limit)
    row = _new_confirmation(s, user, view, cart.version, reasons, approvals=0)
    return Preview(
        confirmation_id=row.id, expires_at=clock.iso(row.expires_at), cart=view, address=user.address,
        needs_second_approval=bool(reasons), reasons=reasons,
    )  # fmt: skip


def place(s: Session, user: User, confirmation_id: str) -> PlaceResult:
    cart = carts.lock(s, user)
    row = s.get(Confirmation, str(confirmation_id).strip())
    # The same answer for "no such id" and "someone else's id", so nobody can probe for real ones.
    if row is None or row.user_id != user.id:
        raise Refused("BAD_CONFIRMATION", "That confirmation id is not valid. Call preview_order and ask the user.")
    if row.used_at is not None:
        order = s.scalar(select(Order).where(Order.confirmation_id == row.id))
        done = f"It already placed order {order.id}." if order else "A newer confirmation replaced it."
        raise Refused(
            "ALREADY_USED", f"That confirmation id was already used. {done}", order_id=order.id if order else None
        )
    if row.expires_at <= clock.now():
        raise Refused("EXPIRED", "That confirmation id has expired. Call preview_order again and ask the user again.")
    if row.cart_version != cart.version:
        raise Refused("CART_CHANGED", "The cart changed after that preview. Call preview_order and ask the user again.")

    # Check everything once more. The profile, a price or the restaurant may have changed since.
    view = carts.view(s, user)
    for item, _ in carts.contents(s, user):
        carts.refuse_if_unsafe(s, user, item)
    if view.total != row.total:
        raise Refused(
            "CART_CHANGED", "The price changed after that preview. Call preview_order and ask the user again."
        )

    # Use the id up. Two racing requests can't both get here: the lock on the cart lets one through at a
    # time, the second one sees used_at, and orders.confirmation_id is unique in the database as well.
    row.used_at = clock.now()

    if row.reasons and row.approvals == 0:
        second = _new_confirmation(s, user, view, cart.version, row.reasons, approvals=1)
        row.replaced_by = second.id
        return PlaceResult(
            status="needs_second_approval",
            message="Nothing is ordered yet. Tell the user the reasons and ask once more. "
            "Only if they say yes again, call place_order with the new confirmation_id.",
            confirmation_id=second.id,
            reasons=row.reasons,
        )

    order = Order(
        id=new_id("ord"), user_id=user.id, confirmation_id=row.id, restaurant_id=view.restaurant_id,
        restaurant_name=view.restaurant_name, address=user.address, total=view.total, eta_minutes=view.eta_minutes,
        placed_at=clock.now(),
    )  # fmt: skip
    s.add(order)
    s.flush()
    s.add_all(
        OrderItem(order_id=order.id, dish_id=line.dish_id, name=line.name, price=line.price, quantity=line.quantity)
        for line in view.items
    )
    carts.clear(s, user)
    return PlaceResult(status="placed", message=f"Order {order.id} is placed.", order=as_view(s, order))


# --- The order clock --------------------------------------------------------------------------


def status_at(order: Order, now: float) -> tuple[str, int | None]:
    """The simulator. Status comes from the time since placing, so there is no background job to
    keep alive, and a server that slept or restarted still gives the right answer."""
    if order.cancelled_at is not None:
        return "CANCELLED", None
    elapsed = now - order.placed_at
    for status, ends in (
        ("PLACED", settings.accepted_after),
        ("ACCEPTED", settings.preparing_after),
        ("PREPARING", settings.out_for_delivery_after),
        ("OUT_FOR_DELIVERY", settings.delivered_after),
    ):
        if elapsed < ends:
            return status, max(1, round(ends - elapsed))
    return "DELIVERED", None


def as_view(s: Session, order: Order) -> OrderView:
    status, seconds = status_at(order, clock.now())
    rows = s.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.dish_id))
    return OrderView(
        order_id=order.id, status=status, restaurant_id=order.restaurant_id, restaurant_name=order.restaurant_name,
        items=[carts.line(find_item(r.dish_id), r.name, r.price, r.quantity) for r in rows],
        total=order.total, address=order.address, eta_minutes=order.eta_minutes, placed_at=clock.iso(order.placed_at),
        can_cancel=status in ("PLACED", "ACCEPTED"), seconds_to_next_status=seconds,
    )  # fmt: skip


def find(s: Session, user: User, order_id: str | None) -> Order:
    query = select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc(), Order.id)
    if order_id:
        query = query.where(Order.id == str(order_id).strip())
    order = s.scalar(query.limit(1))
    if order is None:
        raise Refused("NOT_FOUND", "There is no such order on this account." if order_id else "No orders yet.")
    return order


def track(s: Session, user: User, order_id: str | None = None) -> OrderView:
    return as_view(s, find(s, user, order_id))


def cancel(s: Session, user: User, order_id: str) -> OrderView:
    order = find(s, user, order_id)
    status, _ = status_at(order, clock.now())
    if status not in ("PLACED", "ACCEPTED", "CANCELLED"):
        raise Refused("TOO_LATE", f"Order {order.id} is already {status}, so it can't be cancelled.")
    if order.cancelled_at is None:
        order.cancelled_at = clock.now()
        s.flush()
    return as_view(s, order)


def history(s: Session, user: User, limit: int = 20) -> list[OrderView]:
    query = select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc()).limit(limit)
    return [as_view(s, order) for order in s.scalars(query)]


def usuals(s: Session, user: User, limit: int = 3) -> list[dict]:
    """What this user really orders, most often first. Only delivered orders count, so nothing said
    in a chat can plant a false memory."""
    query = select(Order).where(Order.user_id == user.id, Order.cancelled_at.is_(None)).order_by(Order.placed_at.desc())
    found: dict[tuple, dict] = {}
    for order in s.scalars(query.limit(50)):
        if status_at(order, clock.now())[0] != "DELIVERED":
            continue
        view = as_view(s, order)
        key = (order.restaurant_id, *((i.dish_id, i.quantity) for i in view.items))
        entry = found.setdefault(key, {"times": 0, "restaurant": view.restaurant_name, "items": view.items})
        entry["times"] += 1
    return sorted(found.values(), key=lambda e: -e["times"])[:limit]
