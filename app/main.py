"""The web server: the REST API, the MCP endpoint, the chat stream and the web page.

uvicorn app.main:app --reload
"""

import asyncio
import json
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from starlette.routing import Route

from . import accounts, cart, catalog, ears, mcp_server, orders, policy, seed, suggest
from . import search as searching
from .accounts import as_diner
from .config import WEB_DIR, settings
from .db import User, transaction
from .genie import loop as genie
from .policy import Refused
from .schemas import (
    AddItem,
    CartView,
    ChatIn,
    LogIn,
    Menu,
    OrderView,
    PlaceOrder,
    PlaceResult,
    Preview,
    Profile,
    ProfileIn,
    SearchResult,
    SetQuantity,
    SignUp,
)  # fmt: skip


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.check()
    await run_in_threadpool(seed.seed)
    await run_in_threadpool(catalog.catalog)
    async with mcp_server.mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy", version="1.0.0", lifespan=lifespan, description="Food ordering for people and agents.")

# Both spellings, with no redirect between them: some MCP clients drop the token on a redirect.
app.router.routes += [Route(path, mcp_server.endpoint) for path in ("/mcp", "/mcp/")]

STATUS_CODES = {
    "NOT_FOUND": 404,
    "BAD_LOGIN": 401,
    "UNAUTHORIZED": 401,
    "SLOW_DOWN": 429,
    "BAD_PROFILE": 422,
    "BAD_ARGUMENT": 422,
}


@app.exception_handler(Refused)
async def refused(_: Request, no: Refused) -> JSONResponse:
    return JSONResponse({"error": no.code, "message": no.message}, STATUS_CODES.get(no.code, 409))


# --- Who is calling ---------------------------------------------------------------------------

COOKIE = "twiggy_session"
_recent: dict[tuple[str, str], deque] = defaultdict(deque)


def limit(setting: str):
    """A simple limit per address, kept in memory. Enough for one server."""

    def check(request: Request) -> None:
        calls, now = _recent[(setting, request.client.host if request.client else "")], time.monotonic()
        while calls and calls[0] < now - 60:
            calls.popleft()
        if len(calls) >= getattr(settings, setting):
            raise Refused("SLOW_DOWN", "Too many requests from this address. Wait a minute and try again.")
        calls.append(now)

    return Depends(check)


def current_token(request: Request) -> str:
    """The browser sends a cookie, every other client sends a bearer token."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else request.cookies.get(COOKIE, "")


def current_user_id(token: Annotated[str, Depends(current_token)]) -> str:
    with transaction() as s:
        user_id = accounts.user_id_for(s, token) if token else None
    if user_id is None:
        raise Refused("UNAUTHORIZED", "Log in first.")
    return user_id


Token = Annotated[str, Depends(current_token)]
UserId = Annotated[str, Depends(current_user_id)]


def as_user(user_id: str, work: Callable[[Session, User], object]):
    with transaction() as s:
        return work(s, s.get(User, user_id))


# --- Accounts ---------------------------------------------------------------------------------


def _start_session(response: Response, s: Session, user: User) -> Profile:
    response.set_cookie(
        COOKIE, accounts.issue_token(s, user.id, "web"), max_age=settings.token_days * 86400, httponly=True,
        samesite="lax", secure=settings.environment != "dev",
    )  # fmt: skip
    return accounts.profile_of(user)


@app.post("/api/signup", tags=["account"], dependencies=[limit("logins_per_minute")])
def sign_up(body: SignUp, response: Response) -> Profile:
    with transaction() as s:
        return _start_session(response, s, accounts.create_user(s, body, body.email, body.password))


@app.post("/api/login", tags=["account"], dependencies=[limit("logins_per_minute")])
def log_in(body: LogIn, response: Response) -> Profile:
    with transaction() as s:
        return _start_session(response, s, accounts.log_in(s, body.email, body.password))


@app.post("/api/logout", tags=["account"])
def log_out(token: Token, response: Response) -> dict:
    with transaction() as s:
        accounts.revoke(s, token)
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me", tags=["account"])
def me(user_id: UserId) -> Profile:
    return as_user(user_id, lambda s, user: accounts.profile_of(user))


@app.patch("/api/me", tags=["account"])
def edit_me(body: ProfileIn, user_id: UserId) -> Profile:
    """The only place a rule can be loosened, such as removing an allergy. Chat can only tighten."""

    def work(s: Session, user: User) -> Profile:
        accounts.apply_profile(user, body)
        return accounts.profile_of(user)

    return as_user(user_id, work)


@app.post("/api/mcp-token", tags=["account"])
def new_mcp_token(user_id: UserId) -> dict:
    """A bearer token for Claude, Cursor or any other MCP client. Shown once."""
    with transaction() as s:
        return {"token": accounts.issue_token(s, user_id, "mcp")}


@app.post("/api/eval/token", tags=["evaluation"], dependencies=[limit("eval_tokens_per_minute")])
def eval_token(body: ProfileIn) -> dict:
    """Make a fresh test user and return a token for it. It can never reach an existing user."""
    with transaction() as s:
        user = accounts.create_user(s, body)
        return {"token": accounts.issue_token(s, user.id, "eval"), "profile": accounts.profile_of(user)}


# --- Food -------------------------------------------------------------------------------------


@app.get("/api/restaurants", tags=["food"])
def restaurants(
    user_id: UserId,
    q: str = "",
    cuisine: str = "",
    veg: bool = False,
    max_price: Annotated[int | None, Query(ge=1)] = None,
    min_rating: Annotated[float | None, Query(ge=0, le=5)] = None,
    max_eta: Annotated[int | None, Query(ge=1)] = None,
    sort_by: Literal["rating", "price", "time", "spice"] = "rating",
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> SearchResult:
    query = searching.Query(
        text=q, cuisine=cuisine, diet="veg" if veg else None, max_price=max_price, min_rating=min_rating,
        max_eta=max_eta, sort_by=sort_by, limit=limit,
    )  # fmt: skip
    return as_user(user_id, lambda s, user: searching.search(as_diner(user), query))


@app.get("/api/restaurants/{restaurant_id}/menu", tags=["food"])
def get_menu(restaurant_id: str, user_id: UserId) -> Menu:
    return as_user(user_id, lambda s, user: catalog.menu(as_diner(user), restaurant_id))


@app.get("/api/cart", tags=["food"])
def get_cart(user_id: UserId) -> CartView:
    return as_user(user_id, cart.view)


@app.post("/api/cart/items", tags=["food"])
def add_item(body: AddItem, user_id: UserId) -> CartView:
    return as_user(user_id, lambda s, user: cart.add(s, user, body.dish_id, body.quantity, body.replace_cart))


@app.put("/api/cart/items/{dish_id}", tags=["food"])
def set_item(dish_id: str, body: SetQuantity, user_id: UserId) -> CartView:
    return as_user(user_id, lambda s, user: cart.set_quantity(s, user, dish_id, body.quantity))


@app.delete("/api/cart", tags=["food"])
def empty_cart(user_id: UserId) -> CartView:
    def work(s: Session, user: User) -> CartView:
        cart.clear(s, user)
        return cart.view(s, user)

    return as_user(user_id, work)


# --- Orders -----------------------------------------------------------------------------------


@app.post("/api/orders/preview", tags=["orders"])
def preview(user_id: UserId, max_total: Annotated[int | None, Query(ge=1)] = None) -> Preview:
    return as_user(user_id, lambda s, user: orders.preview(s, user, max_total))


@app.post("/api/orders", tags=["orders"])
def place(body: PlaceOrder, user_id: UserId) -> PlaceResult:
    return as_user(user_id, lambda s, user: orders.place(s, user, body.confirmation_id))


@app.get("/api/orders", tags=["orders"])
def order_history(user_id: UserId) -> list[OrderView]:
    return as_user(user_id, orders.history)


@app.get("/api/orders/{order_id}", tags=["orders"])
def track(order_id: str, user_id: UserId) -> OrderView:
    return as_user(user_id, lambda s, user: orders.track(s, user, order_id))


@app.post("/api/orders/{order_id}/cancel", tags=["orders"])
def cancel(order_id: str, user_id: UserId) -> OrderView:
    return as_user(user_id, lambda s, user: orders.cancel(s, user, order_id))


def stream(events: AsyncIterator[dict]) -> StreamingResponse:
    """Server-Sent Events: one JSON object per event, over a normal HTTP response."""

    async def lines() -> AsyncIterator[str]:
        async for event in events:
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    # The second header stops proxies from holding the stream back.
    return StreamingResponse(
        lines(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.get("/api/orders/{order_id}/stream", tags=["orders"])
async def follow(order_id: str, user_id: UserId) -> StreamingResponse:
    """Push each status as it happens, then close. No polling."""

    def read() -> OrderView:
        return as_user(user_id, lambda s, user: orders.track(s, user, order_id))

    first = await run_in_threadpool(read)

    async def updates() -> AsyncIterator[dict]:
        order, waited = first, 0
        yield {"type": "status", "order": order.model_dump(mode="json")}
        while order.seconds_to_next_status is not None:
            # Look again at least every 5 seconds, so a cancellation shows up quickly.
            await asyncio.sleep(min(5, order.seconds_to_next_status))
            latest = await run_in_threadpool(read)
            waited += 5
            if latest.status != order.status:
                yield {"type": "status", "order": latest.model_dump(mode="json")}
            elif waited % 15 == 0:
                yield {"type": "waiting"}  # keeps proxies from closing a quiet connection
            order = latest

    return stream(updates())


# --- Genie ------------------------------------------------------------------------------------


@app.post("/api/chat", tags=["genie"], dependencies=[limit("chats_per_minute")])
async def chat(body: ChatIn, request: Request, user_id: UserId, token: Token) -> StreamingResponse:
    port = request.scope["server"][1]
    return stream(genie.turn(user_id, token, body.message, settings.mcp_url(port)))


@app.get("/api/chat", tags=["genie"])
def chat_history(user_id: UserId) -> list[dict]:
    return genie.history(user_id)


@app.delete("/api/chat", tags=["genie"])
def forget_chat(user_id: UserId) -> dict:
    genie.forget(user_id)
    return {"ok": True}


@app.get("/api/ideas", tags=["genie"])
def ideas(user_id: UserId) -> list[dict]:
    """Things to tap when the chat is empty. The weather is read outside the transaction, as it can be slow."""
    weather = suggest.current_weather(as_user(user_id, lambda s, user: user.city))
    return as_user(user_id, lambda s, user: suggest.ideas(s, user, weather))


# --- Page and health --------------------------------------------------------------------------


@app.get("/api/health", tags=["page"])
def health() -> dict:
    """Doesn't touch the database, so an uptime check won't keep Neon awake."""
    return {"ok": True, "model": genie.model_name()}


@app.get("/api/options", tags=["page"])
def options() -> dict:
    """What the sign-up form offers, and which ear the page should use."""
    return {
        "cities": policy.CITIES,
        "diets": policy.DIET_NAMES,
        "allergens": policy.TRACKED,
        # "whisper": record here and send the audio, and the language is worked out from it.
        # "browser": the browser listens, and has to be told which language to expect.
        "voice": "whisper" if settings.transcribe_url and settings.transcribe_key else "browser",
    }


@app.post("/api/transcribe", tags=["genie"], dependencies=[limit("transcribes_per_minute")])
async def transcribe(request: Request, user_id: UserId) -> dict:
    """Audio in, words out. The body is the recording itself, so no form parser is needed.

    Signed in only, and rate limited, because every call costs money at the provider.
    """
    try:
        said = await ears.transcribe(await request.body(), request.headers.get("content-type", ""))
    except ears.NoEars as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    return {"text": said}


# The page may only load its own files. If a dish name ever did become HTML, no script in it would run.
PAGE_POLICY = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


@app.get("/", include_in_schema=False)
def page() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html", headers={"Content-Security-Policy": PAGE_POLICY})


app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
