"""Talks to a language model over the OpenAI-compatible chat API that Gemini, Groq and most others offer.

It streams, retries, falls back to the next provider, and counts tokens and cost. It is plain
HTTP, so you can see exactly what goes over the wire.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from ..config import settings

log = logging.getLogger("genie.llm")

# US dollars per million tokens, input and output, checked in December 2026.
PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.8-flash": (0.75, 3.75),
    "openai/gpt-oss-120b": (0.33, 0.71),
}


@dataclass(frozen=True)
class Provider:
    name: str
    url: str
    key: str
    model: str
    extra: dict = field(default_factory=dict)  # settings only this provider understands


def providers_from_env() -> list[Provider]:
    """In the order to try them. A provider without a key is left out."""
    options = [
        Provider(
            "gemini",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            os.getenv("GEMINI_API_KEY", ""),
            os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            {"reasoning_effort": "low"},
        ),
        Provider(
            "groq",
            "https://api.groq.com/openai/v1",
            os.getenv("GROQ_API_KEY", ""),
            os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
            {"reasoning_effort": "low"},
        ),
        # Any other compatible service.
        Provider("other", os.getenv("LLM_BASE_URL", ""), os.getenv("LLM_API_KEY", ""), os.getenv("LLM_MODEL", "")),
    ]
    return [p for p in options if p.key and p.url and p.model]


class ModelError(Exception):
    def __init__(self, status: int, message: str, retry_after: float = 0):
        super().__init__(f"{status}: {message}")
        self.status, self.retry_after = status, retry_after


# A provider can report a failure inside a 200 stream. Gemini numbers its codes; Groq names them,
# and a name is all some of them send. The number is what decides whether to wait and retry, so a
# name has to become one: without this, int("rate_limit_exceeded") raised ValueError, nothing caught
# it, and a turn that had already filled the cart ended on "I couldn't finish that".
NAMED_CODES = {
    "rate_limit_exceeded": 429,
    "tokens_exceeded": 429,
    "requests_exceeded": 429,
    "over_capacity": 503,
    "service_unavailable": 503,
    "internal_server_error": 500,
    "context_length_exceeded": 400,
    "model_not_found": 404,
    "invalid_api_key": 401,
    "authentication_error": 401,
    "insufficient_quota": 429,
}


def error_in_stream(error: object) -> ModelError:
    """Read whatever shape the provider used to say it had failed."""
    detail = error if isinstance(error, dict) else {"message": str(error)}
    code = detail.get("code")
    if isinstance(code, bool) or not isinstance(code, (int, float)):
        named = str(code or detail.get("type") or "").strip()
        code = int(named) if named.isdigit() else NAMED_CODES.get(named, 500)
    return ModelError(int(code), str(detail)[:300])


class NoModel(Exception):
    """Every provider failed, or the day's ceiling is reached. Genie carries on with rules.py."""


@dataclass
class Reply:
    text: str = ""
    # Kept exactly as they arrived. Gemini puts a signature inside each tool call and rejects the
    # next request with a 400 if it doesn't come back unchanged.
    tool_calls: list[dict] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    ms: int = 0
    first_token_ms: int | None = None

    def as_message(self) -> dict:
        message: dict = {"role": "assistant", "content": self.text or None, "_provider": self.provider}
        if self.tool_calls:
            message["tool_calls"] = self.tool_calls
        return message


def _for_provider(messages: list[dict], provider: Provider) -> list[dict]:
    """Drop our own marker. A signature goes back only to the provider that wrote it."""
    out = []
    for message in messages:
        message = dict(message)
        if message.pop("_provider", provider.name) != provider.name and "tool_calls" in message:
            keep = ("id", "type", "function")
            message["tool_calls"] = [{k: call[k] for k in keep if k in call} for call in message["tool_calls"]]
        out.append(message)
    return out


def merge_tool_calls(calls: list[dict], pieces: list[dict]) -> None:
    """Join streamed pieces into whole calls.

    OpenAI splits one call over many pieces that share an index. Gemini sends each call whole, and
    may leave the index out, so a new id also starts a new call.
    """
    for piece in pieces:
        piece = dict(piece)
        index, call_id = piece.pop("index", None), piece.get("id")
        current = next((c for c in reversed(calls) if index is None or c["_index"] == index), None)
        if current is None or (call_id and current.get("id") and call_id != current["id"]):
            function = piece.pop("function", {}) or {}
            calls.append(
                {
                    **piece,
                    "type": "function",
                    "function": {"name": function.get("name") or "", "arguments": function.get("arguments") or ""},
                    "_index": index if index is not None else len(calls),
                }
            )
            continue
        function = piece.pop("function", {}) or {}
        current["function"]["name"] += function.get("name") or ""
        current["function"]["arguments"] += function.get("arguments") or ""
        current.update({k: v for k, v in piece.items() if v})


class Models:
    """The language model as Genie's brain. See rules.py for the other one."""

    def __init__(self, providers: list[Provider], transport: httpx.AsyncBaseTransport | None = None):
        self.providers = providers
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(45, connect=5), transport=transport)
        self._resting: dict[str, float] = {}  # provider name -> when to try it again
        self._day, self._calls = "", 0

    @property
    def name(self) -> str:
        return self.providers[0].model if self.providers else ""

    async def think(
        self, messages: list[dict], tools: list[dict], last_step: bool = False
    ) -> AsyncIterator[str | Reply]:
        """Yield pieces of text as they arrive, then one Reply with the tool calls and the usage."""
        self._count_call()
        for round_ in (1, 2):
            answered = False
            async for piece in self._ask_someone(messages, tools, last_step):
                answered = True
                yield piece
            if answered:
                return
            if round_ == 2:
                break
            # Everyone is resting. Giving up here is what put "my language model isn't available"
            # on the screen in a fifth of a second, while the only provider left was asking for a
            # few seconds. Wait for whichever comes back soonest, if it is soon enough.
            naps = [self._resting.get(p.name, 0) - time.monotonic() for p in self.providers]
            nap = min((n for n in naps if n > 0), default=0.0)
            if not 0 < nap <= settings.model_patience:
                break
            log.info("every provider is resting; waiting %.1fs for the first one back", nap)
            await asyncio.sleep(nap)
        raise NoModel("no provider answered")

    async def _ask_someone(
        self, messages: list[dict], tools: list[dict], last_step: bool
    ) -> AsyncIterator[str | Reply]:
        """One pass over the providers that are not resting. Yields nothing if they all are."""
        for provider in self.providers:
            if self._resting.get(provider.name, 0) > time.monotonic():
                continue
            waited, attempt = 0.0, 0
            while True:
                spoke, attempt = False, attempt + 1
                try:
                    async for piece in self._stream(provider, messages, tools, last_step):
                        spoke = spoke or isinstance(piece, str)
                        yield piece
                    return
                # ValueError covers a reply that isn't JSON; LookupError and TypeError cover one that
                # is JSON in a shape we don't expect. A surprising provider should cost its own turn
                # on the bench, never the user's turn: the cart may already have something in it.
                except (ModelError, httpx.HTTPError, LookupError, TypeError, ValueError) as e:
                    status = getattr(e, "status", 0)
                    log.warning("%s failed (try %d): %s", provider.name, attempt, str(e)[:300])
                    if spoke:  # half a sentence is already on the page, so starting again would garble it
                        raise NoModel("the reply broke off halfway") from e
                    temporary = status in (0, 429, 500, 502, 503, 504)
                    wait = getattr(e, "retry_after", 0) or (1 if attempt == 1 else 20)
                    if temporary and waited + wait <= settings.model_patience:
                        waited += wait
                        await asyncio.sleep(wait)
                        continue
                    # Out of quota, or a wrong key: leave it alone for a while and use the next one.
                    # A 429 says when to come back, so believe it instead of guessing a flat minute:
                    # a free tier asking for 8 seconds should not cost the next minute of chat.
                    # When it says how long, believe it. When it doesn't, guess short: guessing
                    # long costs the user a turn, guessing short costs one more failed call.
                    rest = min(max(getattr(e, "retry_after", 0) or 10, 5), 45) if temporary else 600
                    self._resting[provider.name] = time.monotonic() + rest
                    break
        # Ends quietly. think() decides whether to wait for one of them and try again.

    def _count_call(self) -> None:
        today = time.strftime("%Y-%m-%d")
        self._calls = 1 if today != self._day else self._calls + 1
        self._day = today
        if self._calls > settings.model_calls_per_day:
            raise NoModel("the daily ceiling on model calls is reached")

    async def _stream(self, provider: Provider, messages, tools, last_step) -> AsyncIterator[str | Reply]:
        started, reply = time.perf_counter(), Reply(provider=provider.name, model=provider.model)
        body = {
            "model": provider.model,
            "messages": _for_provider(messages, provider),
            "tools": tools,
            "tool_choice": "none" if last_step else "auto",
            "max_tokens": settings.max_output_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            **provider.extra,
        }
        headers = {"Authorization": f"Bearer {provider.key}"}
        calls: list[dict] = []
        async with self._http.stream("POST", f"{provider.url}/chat/completions", json=body, headers=headers) as r:
            if r.status_code != 200:
                message = (await r.aread()).decode(errors="replace")
                # Groq says how long to wait in a header, Gemini in the body.
                delay = re.search(r'"retryDelay":\s*"(\d+)', message)
                delay = delay.group(1) if delay else r.headers.get("retry-after", "")
                raise ModelError(r.status_code, message, float(delay) if delay.isdigit() else 0)
            async for line in r.aiter_lines():
                data = line.removeprefix("data:").strip()
                if not line.startswith("data:") or data == "[DONE]":
                    continue
                chunk = json.loads(data)
                if "error" in chunk:
                    raise error_in_stream(chunk["error"])
                if usage := chunk.get("usage"):
                    reply.tokens_in = usage.get("prompt_tokens") or 0
                    # Thinking tokens are billed as output, and not every provider counts them in completion_tokens.
                    reply.tokens_out = max(
                        usage.get("completion_tokens") or 0, (usage.get("total_tokens") or 0) - reply.tokens_in
                    )
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content") or delta.get("tool_calls"):
                        reply.first_token_ms = reply.first_token_ms or round((time.perf_counter() - started) * 1000)
                    merge_tool_calls(calls, delta.get("tool_calls") or [])
                    if text := delta.get("content"):
                        reply.text += text
                        yield text
        reply.tool_calls = [{k: v for k, v in call.items() if k != "_index"} for call in calls]
        price_in, price_out = PRICES.get(provider.model, (0.0, 0.0))
        reply.cost = (reply.tokens_in * price_in + reply.tokens_out * price_out) / 1_000_000
        reply.ms = round((time.perf_counter() - started) * 1000)
        yield reply
