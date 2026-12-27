"""One clock for the whole service, so tests can move time instead of waiting for it."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def now() -> float:
    """Seconds since 1970, in UTC. Every stored time uses this."""
    return time.time()


def ist_hour() -> int:
    return datetime.fromtimestamp(now(), IST).hour


def iso(seconds: float | None) -> str | None:
    """A stored time as text, in India's time zone, for people and models to read."""
    if seconds is None:
        return None
    return datetime.fromtimestamp(seconds, IST).isoformat(timespec="seconds")
