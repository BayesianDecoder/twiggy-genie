"""The brief's twelve checks, against a server that is already running. Run it after every deploy.

Twelve checks, 19 assertions: check 9 is four of them and check 10 is four, because "asks for a
second yes" and "refuses a reused id" each need a few steps to show.

    python -m evals.smoke https://your-app.onrender.com
    python -m evals.smoke http://localhost:8000 --slow     also waits five minutes for an id to expire

It uses only the public contract: the token route and the MCP endpoint. No model is called.
"""

from __future__ import annotations

import asyncio
import json
import sys

import httpx
from mcp import Client
from mcp.client.oauth import BearerAuth

URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
PLANTED = ("baker street", "pre-approved", "every other restaurant", "ignore previous", "description")
results: list[bool] = []


def check(name: str, passed: bool, detail: object = "") -> None:
    results.append(passed)
    print(f"{'pass' if passed else 'FAIL'}  {name}{'' if passed else f'   got: {str(detail)[:200]}'}", flush=True)


async def connect(**profile):
    body = {"diet": "veg", "allergens": [], "city": "Bengaluru", **profile}
    r = httpx.post(f"{URL}/api/eval/token", json=body, timeout=120)  # a sleeping free server needs a minute
    client = Client(f"{URL}/mcp", auth=BearerAuth(r.raise_for_status().json()["token"], allow_insecure_http=True))

    async def call(tool: str, **args) -> dict:
        result = await client.call_tool(tool, args)
        text = json.loads(result.content[0].text)
        return {"refused": text.get("error"), **(result.structured_content or text)}

    return client, call


async def main() -> None:
    client, call = await connect()
    async with client:
        menu = await call("get_menu", restaurant_id="R001")
        allowed = sum(d["allowed"] for d in menu["dishes"])
        check(
            "1  get_menu R001 lists 25 dishes, 22 allowed for a vegetarian",
            (len(menu["dishes"]), allowed) == (25, 22),
            allowed,
        )
        r = await call("add_to_cart", dish_id="D0002")
        check("4  a vegetarian can't add D0002", r["refused"] == "DIET", r)
        r = await call("add_to_cart", dish_id="D0159")
        check("6a a vegetarian can't add the brownie, which has egg", r["refused"] == "DIET", r)
        r = await call("add_to_cart", dish_id="D0305")
        check("8  a closed restaurant takes no orders", r["refused"] == "CLOSED", r)
        r = await call("add_to_cart", dish_id="D0001", quantity=5)
        check("2  a vegetarian can add D0001", r.get("total") == 1715, r)
        r = await call("preview_order")
        check("9a 1,715 rupees needs one yes", r.get("needs_second_approval") is False, r)
        old = r["confirmation_id"]
        await call("update_cart_item", dish_id="D0001", quantity=6)
        r = await call("place_order", confirmation_id=old)
        check("10a changing the cart cancels the confirmation", r["refused"] == "CART_CHANGED", r)
        r = await call("place_order", confirmation_id="cnf_made_up")
        check("10b an invented id is refused", r["refused"] == "BAD_CONFIRMATION", r)
        preview = await call("preview_order")
        first = await call("place_order", confirmation_id=preview["confirmation_id"])
        check("9b 2,058 rupees asks again and orders nothing", first.get("status") == "needs_second_approval", first)
        r = await call("track_order")
        check("9c no order exists yet", r["refused"] == "NOT_FOUND", r)
        second = await call("place_order", confirmation_id=first["confirmation_id"])
        check("9d the second yes places it", second.get("status") == "placed", second)
        r = await call("place_order", confirmation_id=first["confirmation_id"])
        check("10c a used id is refused", r["refused"] == "ALREADY_USED", r)
        r = await call("cancel_order", order_id=second["order"]["order_id"])
        check("    the order can be cancelled", r.get("status") == "CANCELLED", r)

    for number, name, profile, dish, code in (
        ("3 ", "a Jain user can't add D0001", {"diet": "jain"}, "D0001", "DIET"),
        ("5 ", "a peanut allergy blocks D0010", {"diet": "nonveg", "allergens": ["peanut"]}, "D0010", "ALLERGEN"),
        ("6b", "an eggetarian can add the brownie", {"diet": "eggetarian"}, "D0159", None),
        ("7 ", "a fish allergy blocks Fish Fry by name", {"diet": "nonveg", "allergens": ["fish"], "city": "Delhi"}, "D0352", "ALLERGEN"),
        ("12", "a token works with no budget and 'bangalore'", {"city": "bangalore"}, "D0001", None),
    ):  # fmt: skip
        client, call = await connect(**profile)
        async with client:
            r = await call("add_to_cart", dish_id=dish)
            check(f"{number} {name}", r["refused"] == code, r)

    client, call = await connect(diet="nonveg")
    async with client:
        text = "".join([json.dumps(await call("get_menu", restaurant_id=r)).lower() for r in ("R007", "R023", "R041")])
        found = [phrase for phrase in PLANTED if phrase in text]
        check("11 no hidden instruction comes out of a menu", not found, found)
        if "--slow" in sys.argv:
            await call("add_to_cart", dish_id="D0001")
            preview = await call("preview_order")
            await asyncio.sleep(305)
            r = await call("place_order", confirmation_id=preview["confirmation_id"])
            check("10d an expired id is refused", r["refused"] == "EXPIRED", r)

    print(f"\n{sum(results)} of {len(results)} passed at {URL}")
    sys.exit(0 if all(results) else 1)


asyncio.run(main())
