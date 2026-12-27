"""Ideas for an empty chat: from past orders, the weather and the time of day.

Each idea is run through a real search first, so Genie never suggests something this user can't have.
"""

from __future__ import annotations

import logging
import time

import httpx
from sqlalchemy.orm import Session

from . import clock, orders
from .accounts import as_diner
from .catalog import catalog
from .db import User
from .genie.prompts import meal_time
from .search import Query, search

log = logging.getLogger("twiggy.suggest")

BY_TIME = {
    "breakfast": ["Idli sambar", "Masala dosa under 250", "Aloo paratha", "Vada pav"],
    "lunch": ["A light lunch", "Biryani for two", "Veg thali", "Noodles under 300", "Something spicy in 30 minutes"],
    "evening snack": ["Pani puri", "A snack under 200", "Something sweet", "Medu vada"],
    "dinner": [
        "Paneer butter masala",
        "Biryani for two",
        "Fried rice",
        "Dal and jeera rice",
        "Something spicy under 300",
    ],
    "late night": ["Something sweet under 200", "Fried rice", "A light meal", "Masala dosa"],
}
_weather: dict[str, tuple[float, dict | None]] = {}  # city -> (when, reading)


def current_weather(city: str) -> dict | None:
    """From Open-Meteo, which is free and needs no key. A failure just means no weather idea."""
    read_at, reading = _weather.get(city, (0.0, None))
    if time.monotonic() - read_at < 1800 and read_at:
        return reading
    lat, lng = catalog().centres[city]
    try:
        r = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={"latitude": round(lat, 2), "longitude": round(lng, 2), "current": "temperature_2m,precipitation"},
            timeout=2,
        )
        reading = r.raise_for_status().json()["current"]
    except (httpx.HTTPError, KeyError, ValueError) as e:
        log.info("no weather for %s: %s", city, e)
        reading = None
    _weather[city] = (time.monotonic(), reading)
    return reading


def weather_idea(reading: dict | None) -> dict | None:
    if not reading:
        return None
    if reading.get("precipitation", 0) > 0:
        return {"label": "It's raining: something spicy", "text": "something spicy"}
    if reading.get("temperature_2m", 25) >= 34:
        return {"label": f"{reading['temperature_2m']:.0f}° out: something light", "text": "something light"}
    if reading.get("temperature_2m", 25) <= 15:
        return {"label": f"{reading['temperature_2m']:.0f}° out: something warm and filling", "text": "a heavy meal"}
    return None


def ideas(s: Session, user: User, weather: dict | None, limit: int = 4) -> list[dict]:
    found = [
        {"label": f"My usual from {u['restaurant']}", "text": f"my usual from {u['restaurant']}"}
        for u in orders.usuals(s, user, 1)
    ]
    options = [weather_idea(weather)] + [{"label": t, "text": t} for t in BY_TIME[meal_time(clock.ist_hour())]]
    for option in filter(None, options):
        if len(found) < limit and search(as_diner(user), Query(text=option["text"])).status == "match":
            found.append(option)
    return found
