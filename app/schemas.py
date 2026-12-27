"""The shapes that go in and out. The REST API and the MCP tools share them, so they can't drift apart."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# --- Catalogue --------------------------------------------------------------------------------


class Dish(BaseModel):
    dish_id: str
    name: str
    price: int = Field(description="Rupees for one")
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(description="0 (none) to 5 (very hot)")
    allergens: list[str]
    rating: float
    eta_minutes: int = Field(description="Cooking time plus travel to this user's address")


class MenuDish(Dish):
    allowed: bool = Field(description="False if this user's diet or allergies rule it out")
    why_not: str | None = None


class RestaurantResult(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    rating: float
    price_band: int = Field(description="1 (cheap) to 3 (expensive)")
    travel_minutes: int
    dishes: list[Dish]


SearchStatus = Literal[
    "match", "blocked_by_diet", "blocked_by_allergy", "closed", "outside_limits",
    "not_in_city", "not_on_menu", "unknown_restaurant",
]  # fmt: skip


class SearchResult(BaseModel):
    status: SearchStatus
    message: str = Field(description="What was found, or exactly why nothing was")
    applied: list[str] = Field(description="Every rule and filter used, including the user's own profile")
    restaurants: list[RestaurantResult]
    alternatives: list[RestaurantResult] = Field(description="Closest safe choices when there is no match")


class Menu(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    can_order: bool
    note: str | None = Field(None, description="Why this user can't order here, if they can't")
    travel_minutes: int
    dishes: list[MenuDish]


# --- Cart and orders --------------------------------------------------------------------------


class CartLine(BaseModel):
    dish_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    spice_level: int
    price: int
    quantity: int
    line_total: int


class CartView(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartLine]
    total: int
    eta_minutes: int | None
    warnings: list[str] = Field(description="Things to tell the user, such as going over budget")


class Preview(BaseModel):
    confirmation_id: str = Field(description="Pass this to place_order, only after the user says yes")
    expires_at: str
    cart: CartView
    address: str
    needs_second_approval: bool = Field(description="True if place_order will ask the user once more")
    reasons: list[str] = Field(description="Why one yes is not enough")


OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class OrderView(BaseModel):
    order_id: str
    status: OrderStatus
    restaurant_id: str
    restaurant_name: str
    items: list[CartLine]
    total: int
    address: str
    eta_minutes: int
    placed_at: str
    can_cancel: bool
    seconds_to_next_status: int | None = Field(description="On the simulator's clock. Null once it is over")


class PlaceResult(BaseModel):
    status: Literal["placed", "needs_second_approval"]
    message: str
    order: OrderView | None = None
    confirmation_id: str | None = Field(None, description="A new id, valid only if the user says yes again")
    reasons: list[str] = []


# --- Accounts ---------------------------------------------------------------------------------


class ProfileIn(BaseModel):
    """Everything is optional, so the same shape works for sign-up and for edits."""

    name: str | None = Field(None, max_length=80)
    diet: str | None = Field(None, examples=["veg", "jain", "eggetarian", "nonveg"])
    allergens: list[str] | str | None = Field(None, examples=[["peanut", "dairy"]])
    city: str | None = Field(None, examples=["Bengaluru"])
    address: str | None = Field(None, max_length=200)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    budget: int | None = Field(None, ge=0, le=100_000)


class SignUp(ProfileIn):
    email: str = Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)


class LogIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class Profile(BaseModel):
    email: str | None
    name: str
    diet: str
    allergens: list[str]
    not_tracked: list[str] = Field(description="Allergies the menu data has no column for")
    city: str
    address: str
    budget: int | None


class AddItem(BaseModel):
    dish_id: str
    quantity: int = Field(1, ge=1, le=50)
    replace_cart: bool = False


class SetQuantity(BaseModel):
    quantity: int = Field(ge=0, le=50)


class PlaceOrder(BaseModel):
    confirmation_id: str


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
