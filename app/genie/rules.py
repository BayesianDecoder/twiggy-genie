"""A brain with no language model: read the words, search, add the best match, preview.

It has two jobs. It is the baseline that the evals compare the model against, and it keeps simple
orders working when every model provider is down. It answers in the same format as llm.py, so the
loop, the tools and the yes gate are exactly the same.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator

from .. import words
from .llm import Reply
from .prompts import Context

MOODS = ["Something light", "A biryani", "Street food", "A dessert"]


class Rules:
    name = "rules (no model)"

    def __init__(self, context: Context):
        self.context = context

    async def think(
        self, messages: list[dict], tools: list[dict], last_step: bool = False
    ) -> AsyncIterator[str | Reply]:
        text, call = self._decide(self._results(messages))
        reply = Reply(text=text, provider="rules", model=self.name)
        if call:
            name, args = call
            function = {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}
            reply.tool_calls = [{"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function", "function": function}]
        if text:
            yield text
        yield reply

    @staticmethod
    def _results(messages: list[dict]) -> list[tuple[str, dict]]:
        """What the tools have answered so far in this turn: (tool name, result)."""
        names, results = {}, []
        for message in messages:
            for call in message.get("tool_calls") or []:
                names[call["id"]] = call["function"]["name"]
            if message["role"] == "tool":
                results.append((names.get(message["tool_call_id"], ""), json.loads(message["content"])))
        return results

    def _decide(self, results: list[tuple[str, dict]]) -> tuple[str, tuple[str, dict] | None]:
        """The next words, and the next tool call if there is one."""
        text, cart = self.context.text, self.context.cart
        ask = words.read(text)

        if not results:
            if "usual" in text.lower() and self.context.usuals:
                item = self.context.usuals[0]["items"][0]
                return "", ("add_to_cart", {"dish_id": item.dish_id, "quantity": item.quantity, "replace_cart": True})
            if again := re.search(r"\bmake (?:it|that) (\w+)\b", text.lower()):
                number = words.NUMBERS.get(again.group(1)) or (int(again.group(1)) if again.group(1).isdigit() else 0)
                if number and len(cart.items) == 1:
                    return "", ("update_cart_item", {"dish_id": cart.items[0].dish_id, "quantity": number})
                if cart.items:
                    return "", ("ask_user", {"question": "Which one?", "options": [i.name for i in cart.items]})
                question = f"{again.group(1).capitalize()} of what? Your cart is empty."
                return "", ("ask_user", {"question": question, "options": MOODS})
            if re.search(r"\b(track|where is|where's|status)\b", text.lower()) and self.context.latest_order:
                return "", ("track_order", {})
            if not any((ask.words, ask.diet, ask.avoid, ask.max_price, ask.max_eta, ask.min_spice, ask.max_spice)):
                return "", ("ask_user", {"question": "What are you in the mood for?", "options": MOODS})
            return "", ("search_restaurants", {"query": text})

        tool, result = results[-1]
        if "error" in result:
            return result["message"], None
        if tool == "search_restaurants":
            if result["status"] != "match":
                others = [f"{d['name']} (₹{d['price']})" for r in result["alternatives"] for d in r["dishes"][:1]]
                offer = f" The closest I can offer: {', '.join(others)}." if others else ""
                return result["message"] + offer, None
            best = result["restaurants"][0]
            dish = best["dishes"][0]
            other_place = cart.restaurant_id not in (None, best["restaurant_id"])
            args = {"dish_id": dish["dish_id"], "quantity": ask.quantity or 1, "replace_cart": other_place}
            return f"{dish['name']} from {best['name']} is the best rated match.", ("add_to_cart", args)
        if tool in ("add_to_cart", "update_cart_item"):
            return "", ("preview_order", {"max_total": ask.max_price} if ask.max_price else {})
        if tool == "track_order":
            return f"Your order from {result['restaurant_name']} is {result['status'].replace('_', ' ').lower()}.", None
        return "Tell me a dish or a restaurant and I'll find it.", None
