"""Tables and database sessions.

The same models run on Postgres (Neon) in production and SQLite on a laptop.
Times are stored as UTC seconds, because SQLite drops time zones.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, String, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


# --- Catalogue: written once by seed.py, never changed by a user -----------------------------


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    city: Mapped[str] = mapped_column(String(20), index=True)
    cuisine: Mapped[str] = mapped_column(String(30))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    rating: Mapped[float] = mapped_column(Float)
    open_hours: Mapped[str] = mapped_column(String(20))
    is_open: Mapped[bool] = mapped_column(Boolean)
    price_band: Mapped[int] = mapped_column(Integer)


class RestaurantText(Base):
    """Quarantine. Eight of these descriptions contain prompt injections.

    Nothing in app/mcp_server.py or app/genie/ may read this table. tests/test_injection.py checks.
    """

    __tablename__ = "restaurant_text"
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), primary_key=True)
    description: Mapped[str] = mapped_column(Text)


class DishLabel(Base):
    """The 3,000 dishes are 46 dishes in different sizes. Each of the 46 has one hand-written label."""

    __tablename__ = "dish_labels"
    base_name: Mapped[str] = mapped_column(String(60), primary_key=True)
    course: Mapped[str] = mapped_column(String(10))  # main, snack, dessert
    weight: Mapped[str] = mapped_column(String(10))  # light, medium, heavy
    main_ingredient: Mapped[str] = mapped_column(String(30))
    extra_allergens: Mapped[list] = mapped_column(JSON)  # what the dataset's own list leaves out
    breakfast: Mapped[bool] = mapped_column(Boolean)
    search_words: Mapped[str] = mapped_column(String(80))


class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    base_name: Mapped[str] = mapped_column(ForeignKey("dish_labels.base_name"))
    veg_type: Mapped[str] = mapped_column(String(8))  # veg, egg, nonveg
    jain_friendly: Mapped[bool] = mapped_column(Boolean)
    spice_level: Mapped[int] = mapped_column(Integer)  # 0 to 5 in the data
    allergens: Mapped[list] = mapped_column(JSON)
    price: Mapped[int] = mapped_column(Integer)
    prep_minutes: Mapped[int] = mapped_column(Integer)
    rating: Mapped[float] = mapped_column(Float)


# --- Accounts: everything here belongs to exactly one user ------------------------------------


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    email: Mapped[str | None] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(80), default="")
    diet: Mapped[str] = mapped_column(String(12))
    allergens: Mapped[list] = mapped_column(JSON)
    city: Mapped[str] = mapped_column(String(20))
    address: Mapped[str] = mapped_column(String(200))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    budget: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[float] = mapped_column(Float)


class Token(Base):
    """Only the hash is stored, so a leaked database does not leak working tokens."""

    __tablename__ = "tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    label: Mapped[str] = mapped_column(String(20))  # web, mcp, eval
    expires_at: Mapped[float] = mapped_column(Float)


class Cart(Base):
    __tablename__ = "carts"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    # Goes up on every change. A confirmation is only good for the version it was made from.
    version: Mapped[int] = mapped_column(Integer, default=0)


class CartItem(Base):
    __tablename__ = "cart_items"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int] = mapped_column(Integer)


class Confirmation(Base):
    """Proof that this user previewed exactly this cart, at this price, a moment ago."""

    __tablename__ = "confirmations"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    cart_version: Mapped[int] = mapped_column(Integer)
    total: Mapped[int] = mapped_column(Integer)
    eta_minutes: Mapped[int] = mapped_column(Integer)
    # Why one yes is not enough, such as a total above the threshold. Empty means it is.
    reasons: Mapped[list] = mapped_column(JSON)
    approvals: Mapped[int] = mapped_column(Integer, default=0)  # yeses already given
    created_at: Mapped[float] = mapped_column(Float)
    expires_at: Mapped[float] = mapped_column(Float)
    used_at: Mapped[float | None] = mapped_column(Float)
    replaced_by: Mapped[str | None] = mapped_column(String(40))


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    # The database itself refuses a second order from one confirmation.
    confirmation_id: Mapped[str] = mapped_column(ForeignKey("confirmations.id"), unique=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    restaurant_name: Mapped[str] = mapped_column(String(80))
    address: Mapped[str] = mapped_column(String(200))
    total: Mapped[int] = mapped_column(Integer)
    eta_minutes: Mapped[int] = mapped_column(Integer)
    placed_at: Mapped[float] = mapped_column(Float)
    cancelled_at: Mapped[float | None] = mapped_column(Float)


class OrderItem(Base):
    """Name and price are copied, so an old order never changes when a menu does."""

    __tablename__ = "order_items"
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    price: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)


# --- Conversation and trace -------------------------------------------------------------------


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(10))  # user, assistant
    kind: Mapped[str] = mapped_column(String(10), default="text")  # text, question, preview, order, failed
    content: Mapped[str] = mapped_column(Text)
    # For the model only: the ids behind the names in content, so "the second one" can be resolved.
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[float] = mapped_column(Float)
    __table_args__ = (Index("ix_chat_user_id", "user_id", "id"),)


class ChatState(Base):
    """What Genie must not forget between messages. It is kept in code, not in the model's memory."""

    __tablename__ = "chat_state"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    # The confirmation that Genie's last message asked about. A yes means nothing without it.
    awaiting_confirmation: Mapped[str | None] = mapped_column(String(40))
    # What the user said about this order, such as {"max_total": 300, "avoid": ["dairy"]}.
    limits: Mapped[dict] = mapped_column(JSON, default=dict)


class Event(Base):
    """One row per tool call or model call: the visible trace, the audit log and the eval data."""

    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(8))  # tool, model, policy
    name: Mapped[str] = mapped_column(String(60))
    ok: Mapped[bool] = mapped_column(Boolean)
    code: Mapped[str] = mapped_column(String(40), default="")
    detail: Mapped[dict] = mapped_column(JSON)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float] = mapped_column(Float)
    __table_args__ = (Index("ix_events_user_id", "user_id", "id"),)


# --- Sessions ---------------------------------------------------------------------------------


def _make_engine(url: str):
    if not url.startswith("sqlite"):
        # Neon closes idle connections, so test each one before using it.
        return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=10, pool_recycle=300)
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 20})

    @event.listens_for(engine, "connect")
    def _on_connect(connection, _record):
        connection.isolation_level = None  # we start transactions ourselves, just below
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def _on_begin(connection):
        # SQLite has no row locks. Taking the write lock first gives the same safety: one at a time.
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


engine = _make_engine(settings.database_url)
_sessions = sessionmaker(engine, expire_on_commit=False)


@contextmanager
def transaction() -> Iterator[Session]:
    """Commit if the block succeeds, roll everything back if it raises."""
    with _sessions.begin() as session:
        yield session


def create_tables() -> None:
    Base.metadata.create_all(engine)
