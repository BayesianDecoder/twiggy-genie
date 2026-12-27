"""Accounts, sessions and the REST API."""

import json
import secrets

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.db import Token, User, transaction


@pytest.fixture
def browser(url):
    """A client with a cookie jar, signed up and logged in."""
    made = []

    def make(**profile):
        client = httpx.Client(base_url=url, timeout=20)
        email = f"{secrets.token_hex(6)}@example.com"
        r = client.post("/api/signup", json={"email": email, "password": "a long password", "diet": "veg", **profile})
        assert r.status_code == 200, r.text
        client.email = email
        made.append(client)
        return client

    yield make
    for client in made:
        client.close()


def test_sign_up_log_out_log_in(browser, url):
    client = browser(name="Asha", city="Mumbai", allergens=["nuts"], budget=400)
    me = client.get("/api/me").json()
    assert (me["name"], me["city"], me["allergens"], me["budget"]) == ("Asha", "Mumbai", ["peanut", "tree_nut"], 400)
    client.post("/api/logout")
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/login", json={"email": client.email, "password": "wrong password"}).status_code == 401
    assert (
        client.post("/api/login", json={"email": client.email.upper(), "password": "a long password"}).status_code
        == 200
    )
    assert client.get("/api/me").json()["name"] == "Asha"
    assert (
        httpx.post(f"{url}/api/signup", json={"email": client.email, "password": "a long password"}).status_code == 409
    )


def test_secrets_are_stored_only_as_hashes(browser):
    client = browser()
    token = client.post("/api/mcp-token").json()["token"]
    with transaction() as s:
        user = s.scalar(select(User).where(User.email == client.email))
        assert "a long password" not in user.password_hash
        assert token not in list(s.scalars(select(Token.token_hash)))


def test_the_session_cookie_is_not_readable_by_scripts(url):
    r = httpx.post(
        f"{url}/api/signup",
        json={"email": f"{secrets.token_hex(6)}@example.com", "password": "a long password", "diet": "veg"},
    )
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=lax" in r.headers["set-cookie"]


def test_an_mcp_token_from_the_page_opens_the_same_account(browser, url):
    client = browser()
    client.post("/api/cart/items", json={"dish_id": "D0001"})
    token = client.post("/api/mcp-token").json()["token"]
    cart = httpx.get(f"{url}/api/cart", headers={"Authorization": f"Bearer {token}"}).json()
    assert cart["total"] == 343


def test_the_profile_page_can_loosen_a_rule(browser):
    client = browser(diet="nonveg", allergens=["peanut"])
    assert client.post("/api/cart/items", json={"dish_id": "D0010"}).json()["error"] == "ALLERGEN"
    client.patch("/api/me", json={"allergens": []})
    assert client.post("/api/cart/items", json={"dish_id": "D0010"}).status_code == 200


def test_an_order_over_rest(browser):
    client = browser(budget=300)
    client.post("/api/cart/items", json={"dish_id": "D0001"})
    preview = client.post("/api/orders/preview").json()
    assert preview["reasons"] == ["The total is ₹43 over the ₹300 limit."]
    first = client.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]}).json()
    order = client.post("/api/orders", json={"confirmation_id": first["confirmation_id"]}).json()["order"]
    assert client.get("/api/orders").json()[0]["order_id"] == order["order_id"]
    assert client.post(f"/api/orders/{order['order_id']}/cancel").json()["status"] == "CANCELLED"


def test_tracking_is_pushed_and_ends(browser, later):
    client = browser()
    client.post("/api/cart/items", json={"dish_id": "D0001"})
    confirmation = client.post("/api/orders/preview").json()["confirmation_id"]
    order = client.post("/api/orders", json={"confirmation_id": confirmation}).json()["order"]["order_id"]
    later(299)
    with client.stream("GET", f"/api/orders/{order}/stream") as r:
        events = [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
    assert [e["order"]["status"] for e in events if e["type"] == "status"] == ["OUT_FOR_DELIVERY", "DELIVERED"]


@pytest.mark.parametrize(
    "body", [{"diet": "carnivore"}, {"diet": "veg", "city": "Varanasi"}, {"diet": "veg", "budget": -5}]
)
def test_eval_token_rejects_nonsense(url, body):
    assert httpx.post(f"{url}/api/eval/token", json=body).status_code == 422


def test_too_many_requests(url, monkeypatch):
    monkeypatch.setattr(settings, "eval_tokens_per_minute", 0)
    r = httpx.post(f"{url}/api/eval/token", json={"diet": "veg"})
    assert r.status_code == 429 and r.json()["error"] == "SLOW_DOWN"


def test_everything_private_needs_a_login(url):
    for method, path in (
        ("GET", "/api/me"),
        ("GET", "/api/cart"),
        ("GET", "/api/orders"),
        ("POST", "/api/chat"),
        ("GET", "/api/restaurants"),
    ):
        assert (
            httpx.request(method, url + path, json={"message": "hi"} if method == "POST" else None).status_code == 401
        )
    assert httpx.get(f"{url}/api/health").json()["ok"]


def test_ideas_are_always_things_this_user_can_have(account, monkeypatch):
    from app import clock, suggest
    from app.accounts import as_diner
    from app.search import Query, search

    for hour in (3, 8, 13, 17, 21):
        monkeypatch.setattr(clock, "ist_hour", lambda hour=hour: hour)
        for profile in (
            {"diet": "jain", "city": "Pune"},
            {"diet": "nonveg", "city": "Delhi", "allergens": ["dairy", "nuts"]},
        ):
            user = account(**profile)
            found = user.do(suggest.ideas, {"precipitation": 1.2, "temperature_2m": 24})
            assert found and found[0]["text"] == "something spicy"
            for idea in found:
                assert user.do(lambda s, u, t=idea["text"]: search(as_diner(u), Query(text=t))).status == "match"


def test_no_weather_is_no_problem(account):
    from app import suggest

    assert suggest.weather_idea(None) is None and account().do(suggest.ideas, None)


def test_options_says_which_ear_the_page_should_use(url):
    """With no provider configured the browser listens, so the page must be told to ask a language."""
    body = httpx.get(f"{url}/api/options").json()
    assert body["voice"] in ("browser", "whisper")
    assert body["voice"] == "browser", "no TRANSCRIBE_URL is set in tests"


def test_transcribe_needs_a_signed_in_person(url):
    """Every call costs money at the provider, so a stranger may not spend it."""
    r = httpx.post(f"{url}/api/transcribe", content=b"not really audio", headers={"Content-Type": "audio/webm"})
    assert r.status_code == 401


def test_transcribe_says_so_when_no_provider_is_configured(browser):
    client = browser()
    r = client.post("/api/transcribe", content=b"not really audio", headers={"Content-Type": "audio/webm"})
    assert r.status_code == 503
    assert "provider" in r.json()["detail"]
