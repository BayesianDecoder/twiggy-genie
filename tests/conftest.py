"""One real server for the whole test run, on a free port with its own database.

The MCP tests talk to it over HTTP, exactly as an outside client would. Set TEST_DATABASE_URL to run
everything against Postgres instead of SQLite.
"""

import os
import socket
import tempfile
import threading
import time

with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    PORT = probe.getsockname()[1]

os.environ.update(
    DATABASE_URL=os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tempfile.mkdtemp()}/test.db",
    ENVIRONMENT="dev",
    POLICY_MODE="enforce",
    GENIE_BRAIN="rules",
    GENIE_MCP_URL="",
)

import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402

from app import accounts, clock, seed  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import User, transaction  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas import ProfileIn  # noqa: E402

settings.eval_tokens_per_minute = settings.chats_per_minute = settings.logins_per_minute = 100_000


@pytest.fixture(scope="session")
def url():
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, "the server did not start"
    yield f"http://127.0.0.1:{PORT}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope="session", autouse=True)
def seeded():
    seed.seed()


@pytest.fixture
def new_token(url):
    """Make a test user the same way the graders do, and return its token."""

    def make(**profile) -> str:
        r = httpx.post(f"{url}/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", **profile})
        assert r.status_code == 200, r.text
        return r.json()["token"]

    return make


class Account:
    """A user, for tests that call the functions directly."""

    def __init__(self, **profile):
        with transaction() as s:
            self.id = accounts.create_user(s, ProfileIn(**{"diet": "veg", "city": "Bengaluru", **profile})).id

    def do(self, function, *args, **kwargs):
        with transaction() as s:
            return function(s, s.get(User, self.id), *args, **kwargs)

    def edit(self, **profile):
        self.do(lambda s, user: accounts.apply_profile(user, ProfileIn(**profile)))


@pytest.fixture
def account():
    return Account


@pytest.fixture
def later(monkeypatch):
    """Move the server's clock forward: later(301)."""
    real, shift = clock.now, [0.0]
    monkeypatch.setattr(clock, "now", lambda: real() + shift[0])
    return lambda seconds: shift.__setitem__(0, shift[0] + seconds)
