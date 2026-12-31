"""One chat turn, from the user's message to Genie's reply.

The loop is written by hand, so every step is visible: the model proposes a tool call, code checks
it, the MCP server runs it, and the result goes back to the model. Two things are never left to the
model. It can't place an order, because it is never given place_order. And a yes is read by code,
and only counts right after a preview.

turn() yields small events ({"type": "text", ...}), which main.py streams to the page.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import defaultdict
from collections.abc import AsyncIterator

from fastapi.concurrency import run_in_threadpool
from mcp import Client
from mcp.client.oauth import BearerAuth
from sqlalchemy import delete, select

from .. import accounts, cart, clock, events, orders, policy, words
from ..config import settings
from ..db import ChatMessage, ChatState, User, transaction
from ..policy import Refused
from . import gate, prompts
from .llm import Models, NoModel, Reply, providers_from_env
from .prompts import Context
from .rules import Rules
from .say import item_list, say

log = logging.getLogger("genie")

HISTORY = 12  # messages of the chat that the model sees again
CLAIMS_AN_ORDER = re.compile(
    r"\border(?: is| has been|'s)? placed\b|\bi(?:'ve| have) (?:placed|ordered)\b|\border (?:place )?(?:ho gaya|kar diya)\b",
    re.IGNORECASE,
)
_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)  # one turn at a time for each user

models = Models(providers_from_env()) if settings.genie_brain == "model" else Models([])


def model_name() -> str:
    return models.name or Rules.name


# --- Tools: Genie is a normal MCP client ------------------------------------------------------


def simple_schema(schema: dict) -> dict:
    """Optional fields arrive as "string or null". Say just "string": it is shorter, and every provider accepts it."""
    if isinstance(schema.get("anyOf"), list):
        real = [option for option in schema["anyOf"] if option.get("type") != "null"]
        if len(real) == 1:
            schema = {**{k: v for k, v in schema.items() if k != "anyOf"}, **real[0]}
    out = {}
    for key, value in schema.items():
        if key == "title" or (key == "default" and value is None):
            continue
        if key == "properties":
            value = {name: simple_schema(field) for name, field in value.items()}
        elif key == "items":
            value = simple_schema(value)
        out[key] = value
    return out


class Toolbox:
    """Calls the Twiggy MCP server over HTTP with the user's own token, like any outside client."""

    _specs: list[dict] = []

    def __init__(self, url: str, token: str):
        self._client = Client(url, auth=BearerAuth(token, allow_insecure_http=True), validate_tool_results=False)

    async def __aenter__(self) -> Toolbox:
        await self._client.__aenter__()
        if not Toolbox._specs:
            listed = await self._client.list_tools()
            Toolbox._specs = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": simple_schema(t.input_schema),
                    },
                }
                for t in listed.tools
                if t.name != "place_order"  # the model never learns that it exists
            ]
        return self

    async def __aexit__(self, *error) -> None:
        await self._client.__aexit__(*error)

    @property
    def specs(self) -> list[dict]:
        return [*Toolbox._specs, prompts.ASK_USER]

    async def call(self, name: str, args: dict) -> tuple[bool, dict]:
        """Returns (worked, result). A refusal is a result too: the model reads it and recovers."""
        result = await self._client.call_tool(name, args)
        text = "".join(block.text for block in result.content if block.type == "text")
        try:
            return not result.is_error, json.loads(text)
        except json.JSONDecodeError:  # the SDK's own message about bad arguments is plain text
            return False, {"error": "BAD_ARGUMENTS", "message": text[:500]}


def summary(name: str, ok: bool, result: dict) -> str:
    """One readable line for the tool trace on the page."""
    if not ok:
        return result.get("message", "That didn't work.")
    if name == "search_restaurants":
        return result["message"]
    if name == "get_menu":
        fine = sum(d["allowed"] for d in result["dishes"])
        return f"{len(result['dishes'])} dishes, {fine} of them fine for you"
    if name in ("add_to_cart", "update_cart_item", "view_cart"):
        return f"{item_list(result['items'])}, ₹{result['total']:,}" if result["items"] else "nothing on it now"
    if name == "preview_order":
        return f"₹{result['cart']['total']:,}, about {result['cart']['eta_minutes']} minutes"
    if name == "place_order":
        return "Order placed" if result["status"] == "placed" else "Needs a second yes"
    return result.get("status", "Done").replace("_", " ").capitalize()


# --- The turn ---------------------------------------------------------------------------------


async def turn(user_id: str, token: str, text: str, mcp_url: str) -> AsyncIterator[dict]:
    async with _locks[user_id]:
        async for event in Turn(user_id, token, text.strip(), mcp_url).run():
            yield event


def echoes_the_user(args: dict, text: str) -> bool:
    """Does this search look for words the user actually used?

    A search is only evidence that the user named something if its words came from them. Asked
    "thank you for watching!", a model searched {"cuisine": "North Indian", "query": "paneer"}
    and nothing in the message says either. Only query and cuisine are read: numbers and diets
    are added to every search by code, from the profile and from limits stated earlier, so they
    say nothing about this message. This is what lets a restaurant name through -- "Spice Hub 7"
    is not on the menu, but it is in what they typed.
    """
    said = set(words.split(text))
    said |= {words.sounds_like(word) for word in said}
    looking = words.split(f"{args.get('query') or ''} {args.get('cuisine') or ''}")
    return any(word in said or words.sounds_like(word) in said for word in looking)


class Turn:
    def __init__(self, user_id: str, token: str, text: str, mcp_url: str):
        self.user_id, self.token, self.text, self.mcp_url = user_id, token, text, mcp_url
        self.hinglish = gate.is_hinglish(text)
        self.said, self.kind = "", "text"  # what Genie says, saved at the end
        self.offline = False  # the model was lost part way through, and rules.py took over
        self.filled = False  # something went into the cart this turn, so it owes the user a ticket
        self.touched = False  # a cart tool changed the cart this turn, so a preview is news
        self.narrowed = False  # a search this turn carried something the user actually asked for
        self.offered: set[str] = set()  # dish ids Genie named in its own last reply
        self.awaiting: str | None = None  # the confirmation this reply asks about
        self.placed = False
        self.seen: dict[str, dict] = {}  # every dish the tools returned, by id
        self.choices: list[str] = []  # what the page offers as buttons under the reply
        self.usage = {"tools": 0, "model_calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "model": ""}
        self.first_word_ms: int | None = None
        self.started = time.perf_counter()

    async def run(self) -> AsyncIterator[dict]:
        pending, new_allergies = await run_in_threadpool(self._begin)
        if new_allergies:
            names = ", ".join(a.replace("_", " ") for a in new_allergies)
            yield {"type": "profile", "allergies_added": new_allergies}
            yield self._text(say("allergy", self.hinglish, names=names) + " ")
        try:
            async with Toolbox(self.mcp_url, self.token) as self.tools:
                answer = gate.read_answer(self.text) if pending else "other"
                if answer == "yes":
                    steps = self._place(pending)
                elif answer == "no":
                    steps = self._decline()
                else:
                    steps = self._agent()
                async for event in steps:
                    yield event
        except Exception:
            log.exception("turn failed")
            self.kind = "failed"
            yield self._text(say("stuck", self.hinglish))
        await run_in_threadpool(self._finish)
        self.usage["cost_usd"] = round(self.usage["cost_usd"], 6)
        yield {"type": "done", **self.usage, "ms": self._ms(), "first_word_ms": self.first_word_ms, "kind": self.kind}

    # --- Before and after -----------------------------------------------------------------

    def _begin(self) -> tuple[str | None, list[str]]:
        """Save the message and take in what code can read from it without a model."""
        with transaction() as s:
            user, state = s.get(User, self.user_id), s.get(ChatState, self.user_id)
            # Whatever this message is, it uses up the question before it. A later yes needs a new preview.
            pending, state.awaiting_confirmation = state.awaiting_confirmation, None
            last = s.scalar(self._messages().limit(1))
            just_asked = last is not None and last.role == "assistant" and last.kind == "question"
            # The dishes Genie named in its own last reply, so "the second one" can still be added
            # without the user spelling out what it is. _finish writes them into the note.
            if last is not None and last.role == "assistant":
                self.offered = set(re.findall(r"\bD\d+\b", last.note or ""))
            past = list(s.scalars(self._messages().limit(HISTORY)))[::-1]
            while past and past[0].role == "assistant":
                past.pop(0)  # some providers insist that a chat starts with the user
            self.history = [{"role": m.role, "content": f"{m.content}\n{m.note}".strip()} for m in past if m.content]

            new = [a for a in gate.stated_allergies(self.text) if a not in user.allergens]
            if new:
                user.allergens = sorted({*user.allergens, *new})  # chat can add an allergy, never remove one
            state.limits = gate.update_limits(state.limits or {}, self.text)
            s.add(ChatMessage(user_id=self.user_id, role="user", content=self.text, created_at=clock.now()))
            s.flush()
            try:
                latest = orders.track(s, user)
            except Refused:
                latest = None
            self.context = Context(
                text=self.text, profile=accounts.profile_of(user), cart=cart.view(s, user), limits=dict(state.limits),
                latest_order=latest, usuals=orders.usuals(s, user), just_asked=just_asked,
            )  # fmt: skip
        return pending, new

    def _messages(self):
        return select(ChatMessage).where(ChatMessage.user_id == self.user_id).order_by(ChatMessage.id.desc())

    def _finish(self) -> None:
        """Save the reply, and remember which preview a yes would answer."""
        named = [d for d in self.seen.values() if d["name"] in self.said][:8]
        note = "; ".join(f"{d['name']} is {d['dish_id']}, ₹{d['price']}, {d['restaurant']}" for d in named)
        with transaction() as s:
            state = s.get(ChatState, self.user_id)
            state.awaiting_confirmation = self.awaiting
            if self.placed:
                state.limits = {}
            s.add(
                ChatMessage(
                    user_id=self.user_id, role="assistant", kind=self.kind, content=self.said.strip(),
                    note=f"[{note}]" if note else "", created_at=clock.now(),
                )
            )  # fmt: skip

    # --- Small helpers --------------------------------------------------------------------

    def _ms(self) -> int:
        return round((time.perf_counter() - self.started) * 1000)

    def _text(self, text: str) -> dict:
        self.first_word_ms = self.first_word_ms or self._ms()
        self.said += text
        return {"type": "text", "text": text}

    async def _call(self, name: str, args: dict) -> AsyncIterator[dict]:
        """Run one tool, with events for the trace. The last event carries the result."""
        self.usage["tools"] += 1
        number, started = self.usage["tools"], time.perf_counter()
        yield {"type": "tool", "id": number, "name": name, "args": args, "state": "running"}
        ok, result = await self.tools.call(name, args)
        ms = round((time.perf_counter() - started) * 1000)
        line = summary(name, ok, result)
        yield {
            "type": "tool",
            "id": number,
            "name": name,
            "args": args,
            "state": "done",
            "ok": ok,
            "ms": ms,
            "summary": line,
        }
        if ok and name in ("add_to_cart", "update_cart_item"):
            yield {"type": "cart", "cart": result}
        yield {"type": "_result", "ok": ok, "result": result}

    # --- Yes and no: no model here --------------------------------------------------------

    async def _place(self, confirmation_id: str) -> AsyncIterator[dict]:
        """The user said a plain yes to the preview in the last message."""
        ok, result = False, {}
        async for event in self._call("place_order", {"confirmation_id": confirmation_id}):
            if event["type"] == "_result":
                ok, result = event["ok"], event["result"]
            else:
                yield event
        if ok and result["status"] == "placed":
            order, self.placed, self.kind = result["order"], True, "order"
            yield {"type": "order", "order": order}
            yield {"type": "cart", "cart": {"items": [], "total": 0, "warnings": []}}
            yield self._text(
                say("placed", self.hinglish, restaurant=order["restaurant_name"], total=order["total"],
                    items=item_list(order["items"]), eta=order["eta_minutes"])
            )  # fmt: skip
        elif ok:
            self.awaiting, self.kind = result["confirmation_id"], "preview"
            yield {"type": "second_approval", "reasons": result["reasons"]}
            yield self._text(say("second", self.hinglish, reasons=" ".join(result["reasons"])))
        elif result["error"] in ("EXPIRED", "CART_CHANGED"):
            yield self._text(say("again", self.hinglish) + " ")
            async for event in self._preview({}):
                if event["type"] == "_result":  # the fresh preview was refused, so say why
                    yield self._text(event["result"]["message"])
                else:
                    yield event
        else:
            yield self._text(result["message"])

    async def _decline(self) -> AsyncIterator[dict]:
        yield self._text(say("declined", self.hinglish))

    async def _preview(self, args: dict) -> AsyncIterator[dict]:
        """Show a preview and ask. This ends the turn, whoever started it."""
        async for event in self._call("preview_order", args):
            if event["type"] != "_result":
                yield event
            elif event["ok"]:
                preview = event["result"]
                self.awaiting, self.kind = preview["confirmation_id"], "preview"
                if not self.said.strip():
                    # The model wrote no sentence of its own, so say what is in the cart rather
                    # than only where it came from. Every word here comes from the preview.
                    #
                    # Which sentence depends on whether the cart moved. Answering "thanks" with
                    # "Here's 1 x Masala Dosa, 272 in all" reads as a fresh bill for something
                    # they did not just ask for. The ticket still has to be shown — a yes counts
                    # only right after a preview — so the ticket stays and the words change.
                    cart = preview["cart"]
                    found = say(
                        "found" if self.touched else "still",
                        self.hinglish,
                        items=item_list(cart["items"]),
                        restaurant=cart["restaurant_name"],
                        total=cart["total"],
                    )
                    yield self._text(found + " ")
                yield {"type": "preview", "preview": preview}
                yield self._text(("" if self.said.endswith((" ", "\n")) else " ") + say("confirm", self.hinglish))
            else:
                yield event

    # --- The agent loop -------------------------------------------------------------------

    async def _agent(self) -> AsyncIterator[dict]:
        brain = models if models.providers else Rules(self.context)
        messages = [
            {"role": "system", "content": prompts.system()},
            *self.history,
            {"role": "user", "content": prompts.render(self.context)},
        ]
        said_nothing = 0
        for step in range(1, settings.agent_max_steps + 1):
            reply = Reply()
            try:
                async for piece in brain.think(messages, self.tools.specs, last_step=step == settings.agent_max_steps):
                    if isinstance(piece, str):
                        yield self._text(piece)
                    else:
                        reply = piece
            except NoModel as e:
                # rules.py reads the same messages, so it carries on from whatever the tools have found so far.
                log.warning("no model: %s", e)
                self.offline = True
                yield {"type": "offline"}
                brain = Rules(self.context)
                continue
            await self._count(reply)
            if not reply.tool_calls:
                # Some models answer with nothing at all: no sentence and no tool call. Breaking
                # here is what puts "I couldn't finish that" under a request as plain as "kadai
                # paneer". Ask once more before believing it, but don't spend the whole turn on it.
                said_nothing += not self.said.strip()
                if self.said.strip() or said_nothing > 2:
                    break
                continue
            messages.append(reply.as_message())
            if self.said and not self.said.endswith((" ", "\n")):
                yield self._text("\n")

            failed = False
            for call in reply.tool_calls:
                name, args, problem = self._check(call)
                if failed:
                    problem = {"error": "SKIPPED", "message": "Not run, because the call before it failed."}
                if problem is None and name == "ask_user":
                    self.kind = "question"
                    yield self._text(str(args.get("question", "")))
                    yield {"type": "choices", "options": [str(o) for o in args.get("options") or []][:4]}
                    return
                ok, result = False, problem or {}
                if problem is None:
                    run = self._preview(args) if name == "preview_order" else self._call(name, args)
                    async for event in run:
                        if event["type"] == "_result":
                            ok, result = event["ok"], event["result"]
                        else:
                            yield event
                    if self.awaiting:
                        return  # a preview is on the screen, so the turn is the user's
                    # "Filled" has to mean the cart holds something, not that a cart tool
                    # worked: update_cart_item with a quantity of 0 empties it, and previewing
                    # an empty cart only produces "Add a dish first".
                    if ok and name in ("add_to_cart", "update_cart_item", "clear_cart"):
                        self.touched = True
                        self.filled = bool(result.get("items"))
                    self._remember(name, ok, result)
                failed = not ok
                content = json.dumps(result, ensure_ascii=False)
                messages.append({"role": "tool", "tool_call_id": call["id"], "name": name, "content": content})

        if self.filled and not self.awaiting:
            # The model put something in the cart and then stopped without asking for a yes. The
            # user is left with a full cart and "I couldn't finish that", which is both wrong and
            # alarming. The ticket is the turn's whole point, so code finishes it: preview_order
            # orders nothing, it only shows what is there and waits.
            async for event in self._preview({}):
                yield event
            if self.awaiting:
                return

        if not self.said.strip():
            # Only now is it worth mentioning. Losing the model mid-turn is common on a free tier,
            # and rules.py usually finishes the job from what the tools already found. Saying "my
            # language model isn't available" over a correct order reads as a broken app.
            #
            # And when there was nothing to order in the first place, nothing went wrong: a model
            # that searches twice and gives up on "thank you for watching!" has understood it
            # correctly. Apologising for that reads as a bug. Ask what they want instead.
            if not self.offline and not self.context.cart.items and not gate.names_food(self.text):
                self.kind = "question"
                yield self._text(say("what", self.hinglish))
            else:
                yield self._text(say("offline" if self.offline else "stuck", self.hinglish))
        elif CLAIMS_AN_ORDER.search(self.said):
            # The model claimed something that only code can do. Correct it on the spot.
            yield self._text(" " + say("not_placed", self.hinglish))
        if self.choices:
            yield {"type": "choices", "options": self.choices}

    def _wants_nothing_yet(self, dish_id: str) -> bool:
        """True when nothing said this turn points at a dish, so adding one would be a guess.

        "hello" is not an order. The model searches anyway, and a search with no filters answers
        with the best rated dishes, which is right for "what's good?" and wrong for a greeting:
        the model took the first one, added it, and the user got a ₹272 ticket for saying hi.
        Asking is the model's job and it mostly does it; this is the floor under that, in code.

        Five things have to be true at once, so the usual ways of ordering are untouched: the cart
        was empty, no search this turn looked for words the user used, the dish is not one
        Genie itself offered last reply ("the second one" names a dish without naming it), the
        message held no limit either, and the dish is not one they have had before ("my usual").

        Answering a question Genie asked is deliberately not enough on its own. It was, and the
        guard went quiet in the one place it was needed most: Genie asks "what would you like?",
        the user types something that is still not an order, and a dish lands in the cart.
        """
        if self.touched or self.narrowed or self.context.cart.items:
            return False
        if dish_id.upper() in self.offered or gate.names_food(self.text):
            return False  # one we just put in front of them, or something they named themselves
        eaten = {item.dish_id for usual in self.context.usuals for item in usual.get("items", [])}
        return dish_id.upper() not in eaten

    def _check(self, call: dict) -> tuple[str, dict, dict | None]:
        """Look at a proposed call before it runs. Returns (tool name, arguments, problem or None).

        The limits the user stated are added here by code, so a model that forgets "under 300"
        doesn't matter. They can only make a search stricter.
        """
        name = call["function"]["name"]
        try:
            args = json.loads(call["function"]["arguments"] or "{}")
        except json.JSONDecodeError:
            args = None
        if not isinstance(args, dict):
            return name, {}, {"error": "BAD_ARGUMENTS", "message": "The arguments were not a JSON object."}
        if name not in {spec["function"]["name"] for spec in self.tools.specs}:
            return name, args, {"error": "NO_SUCH_TOOL", "message": f"There is no tool called {name}."}

        limits = self.context.limits if settings.policy_mode == "enforce" else {}
        avoid = limits.get("avoid", [])
        if name == "search_restaurants":
            # Read before code adds the profile's own filters below.
            self.narrowed = self.narrowed or echoes_the_user(args, self.text)
            args["avoid_allergens"] = sorted({*(args.get("avoid_allergens") or []), *avoid})
            if stated := limits.get("diet"):
                given = str(args.get("diet") or stated).lower()
                args["diet"] = policy.stricter_diet(given if given in policy.EATS else stated, stated)
            for key, stated in (("max_price", limits.get("max_total")), ("max_eta_minutes", limits.get("max_eta"))):
                given = [v for v in (args.get(key), stated) if v]
                args[key] = min(given) if given else None
            args = {k: v for k, v in args.items() if v not in (None, [], "")}
        elif name == "preview_order" and limits.get("max_total"):
            args["max_total"] = min(args.get("max_total") or limits["max_total"], limits["max_total"])
        elif name == "add_to_cart":
            if settings.policy_mode == "enforce" and self._wants_nothing_yet(str(args.get("dish_id", ""))):
                message = "They have not said what they want yet. Ask them with ask_user before adding anything."
                return name, args, {"error": "NOTHING_ASKED_FOR", "message": message}
            dish = self.seen.get(str(args.get("dish_id", "")).upper())
            if dish and (clash := sorted(set(avoid) & set(dish["allergens"]))):
                message = f"{dish['name']} contains {', '.join(clash)}, and the user said no to that for this order."
                return name, args, {"error": "USER_SAID_NO", "message": message}
        elif name == "ask_user" and self.context.just_asked:
            message = "You asked a question last time. Use the answer, pick something sensible and call preview_order."
            return name, args, {"error": "ALREADY_ASKED", "message": message}
        return name, args, None

    def _remember(self, name: str, ok: bool, result: dict) -> None:
        """Keep every dish the tools returned, so names in the reply can be tied to ids later."""
        if not ok:
            return
        if name == "search_restaurants":
            self.choices = [f"{r['dishes'][0]['name']} from {r['name']}" for r in result["alternatives"]]
        for place in (
            [result] if name == "get_menu" else [*result.get("restaurants", []), *result.get("alternatives", [])]
        ):
            for dish in place.get("dishes", []):
                self.seen[dish["dish_id"]] = {**dish, "restaurant": place["name"]}

    async def _count(self, reply: Reply) -> None:
        self.usage["model_calls"] += 1
        self.usage["tokens_in"] += reply.tokens_in
        self.usage["tokens_out"] += reply.tokens_out
        self.usage["cost_usd"] += reply.cost
        self.usage["model"] = reply.model
        detail = {
            "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out, "cost_usd": reply.cost,
            "first_token_ms": reply.first_token_ms, "tool_calls": [c["function"]["name"] for c in reply.tool_calls],
        }  # fmt: skip
        await run_in_threadpool(events.record, self.user_id, "model", reply.model, True, "", detail, reply.ms)


# --- The saved chat ---------------------------------------------------------------------------


def history(user_id: str, limit: int = 40) -> list[dict]:
    query = select(ChatMessage).where(ChatMessage.user_id == user_id).order_by(ChatMessage.id.desc()).limit(limit)
    with transaction() as s:
        return [{"role": m.role, "kind": m.kind, "content": m.content} for m in s.scalars(query)][::-1]


def forget(user_id: str) -> None:
    with transaction() as s:
        s.execute(delete(ChatMessage).where(ChatMessage.user_id == user_id))
        state = s.get(ChatState, user_id)
        state.awaiting_confirmation, state.limits = None, {}
