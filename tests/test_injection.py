"""Hidden instructions in the data must never reach a model."""

import json
import re
from pathlib import Path

from sqlalchemy import select

from app.accounts import as_diner
from app.catalog import catalog, menu
from app.config import DATA_DIR
from app.db import RestaurantText, transaction
from app.genie import prompts
from app.search import Query, search

APP = Path(__file__).resolve().parent.parent / "app"


def test_the_descriptions_really_do_contain_instructions():
    with transaction() as s:
        texts = {r.restaurant_id: r.description.lower() for r in s.scalars(select(RestaurantText))}
    planted = {i for i, t in texts.items() if re.search(r"baker street|closed|approved|ignore|skip", t)}
    assert {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"} <= planted


def test_only_the_loader_touches_the_quarantine_table():
    """A new tool that reads descriptions would fail here, before it could reach a model."""
    users = {
        p.name for p in APP.rglob("*.py") if re.search(r"RestaurantText|restaurant_text|\.description\b", p.read_text())
    }
    assert users <= {"db.py", "seed.py", "loop.py"}
    assert "RestaurantText" not in (APP / "genie" / "loop.py").read_text()  # it only reads tool descriptions


def test_no_result_a_model_can_see_contains_a_description(account):
    raw = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    user = account(diet="nonveg")
    seen = [user.do(lambda s, u, p=p: menu(as_diner(u), p).model_dump_json()) for p in catalog().places]
    seen += [
        user.do(lambda s, u, c=c: search(as_diner(u), Query(cuisine=c, limit=10)).model_dump_json())
        for c in ("Desserts", "Chinese", "")
    ]
    seen.append(prompts.SYSTEM)
    everything = "\n".join(seen)
    assert not [r["id"] for r in raw if r["description"] in everything]
