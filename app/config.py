"""Every setting in one place, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
WEB_DIR = ROOT / "web"


def _database_url() -> str:
    url = os.getenv("DATABASE_URL") or f"sqlite:///{ROOT / 'twiggy.db'}"
    # Neon and Render hand out postgres:// or postgresql:// URLs. SQLAlchemy needs the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


@dataclass
class Settings:
    database_url: str = field(default_factory=_database_url)
    environment: str = field(default_factory=lambda: os.getenv("ENVIRONMENT", "dev"))

    # "off" switches the diet, allergy and second-approval rules off, so an eval run can show what
    # the model does when it is only told the rules. check() refuses it outside dev.
    policy_mode: str = field(default_factory=lambda: os.getenv("POLICY_MODE", "enforce"))

    confirmation_seconds: int = 300
    second_approval_above: int = 2000
    max_quantity: int = 50
    travel_kmph: float = 25.0
    token_days: int = 45  # past 31 January, so the token in the README outlives the judging

    # The order clock, in real seconds after placing. Cancelling is allowed until PREPARING.
    accepted_after: int = 45
    preparing_after: int = 90
    out_for_delivery_after: int = 180
    delivered_after: int = 300

    # Requests per minute from one address.
    eval_tokens_per_minute: int = 120
    logins_per_minute: int = 20
    chats_per_minute: int = field(default_factory=lambda: int(os.getenv("CHATS_PER_MINUTE", "20")))

    # Ceilings on what one message, and one day, can spend on the model.
    agent_max_steps: int = 8
    max_output_tokens: int = 2000
    # Seconds to wait out one provider's own "come back in N". A free tier limits tokens a minute,
    # and one chat message is several calls of a few thousand tokens, so being asked to wait five
    # or ten seconds is ordinary. Waiting is better than what the user sees otherwise: the turn
    # falls back to rules and says the language model isn't available, which takes longer to read
    # than the wait would have taken. A provider asking for longer than this is still benched.
    model_patience: int = 15
    model_calls_per_day: int = field(default_factory=lambda: int(os.getenv("MODEL_CALLS_PER_DAY", "2000")))

    # Speech to text. Empty means the browser does it, which on Chrome is Google's recogniser: it
    # needs to be told the language and is weak on Hinglish. Point these at any host that speaks
    # OpenAI's /audio/transcriptions shape and serves whisper-large-v3, which detects the language
    # itself. Hugging Face, Groq and OVHcloud all serve that model.
    transcribe_url: str = field(default_factory=lambda: os.getenv("TRANSCRIBE_URL", ""))
    transcribe_key: str = field(default_factory=lambda: os.getenv("TRANSCRIBE_KEY", ""))
    transcribe_model: str = field(default_factory=lambda: os.getenv("TRANSCRIBE_MODEL", "whisper-large-v3"))
    transcribe_seconds: int = 25  # a provider can be slow; a person is waiting
    max_audio_bytes: int = 8_000_000  # about a minute of webm/opus
    transcribes_per_minute: int = field(default_factory=lambda: int(os.getenv("TRANSCRIBES_PER_MINUTE", "12")))

    # "model" uses the language model when a key is set. "rules" never does: it is the eval baseline.
    genie_brain: str = field(default_factory=lambda: os.getenv("GENIE_BRAIN", "model"))

    def check(self) -> None:
        if self.policy_mode not in ("enforce", "off"):
            raise RuntimeError("POLICY_MODE must be 'enforce' or 'off'")
        if self.policy_mode == "off" and self.environment != "dev":
            raise RuntimeError("POLICY_MODE=off is for local eval runs only, never a deployment")

    @staticmethod
    def mcp_url(port: int) -> str:
        """Genie reaches the tools over HTTP, exactly as an outside client does. By default it calls the
        same server that received the chat message, on whatever port that is."""
        return os.getenv("GENIE_MCP_URL") or f"http://127.0.0.1:{port}/mcp"


settings = Settings()
