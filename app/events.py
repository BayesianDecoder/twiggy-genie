"""The trace: one row for every tool call and every model call.

It is the audit log (who did what, and what was refused), and it is where the evals get their
tool counts, times and costs. It is written in its own transaction, so a refused action that
rolls back still leaves a record.
"""

from __future__ import annotations

from . import clock
from .db import Event, transaction


def record(
    user_id: str, kind: str, name: str, ok: bool, code: str = "", detail: dict | None = None, ms: int = 0
) -> None:
    with transaction() as s:
        s.add(
            Event(
                user_id=user_id, kind=kind, name=name, ok=ok, code=code, detail=detail or {}, ms=ms,
                created_at=clock.now(),
            )
        )  # fmt: skip
