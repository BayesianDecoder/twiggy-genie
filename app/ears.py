"""Speech to text, when a provider is configured.

The browser can do this itself, but on Chrome that is Google's recogniser: it has to be told the
language, and it is the weaker of the two on Hinglish. whisper-large-v3 works out the language from
the audio, so nobody has to choose, and it handles a sentence that switches language halfway.

Any host that speaks OpenAI's /audio/transcriptions shape will do, so the provider is a setting
rather than a dependency. The menu's own words are sent as a prompt, which biases the transcript
towards the dishes that exist instead of guessing at the sounds.
"""

from __future__ import annotations

import httpx

from .catalog import catalog
from .config import settings


class NoEars(Exception):
    """No provider is configured, or the provider failed. The browser can still try."""


def _hint() -> str:
    """The dish names, for the provider to lean on. A closed menu of 46 beats a guess."""
    names = sorted({item.base_name for item in catalog().items.values()})
    return "Indian food delivery. Dishes: " + ", ".join(names)


async def transcribe(audio: bytes, content_type: str) -> str:
    if not settings.transcribe_url or not settings.transcribe_key:
        raise NoEars("no speech provider is configured")
    if not audio:
        raise NoEars("no audio arrived")
    if len(audio) > settings.max_audio_bytes:
        raise NoEars("that recording is too long")

    suffix = "webm" if "webm" in content_type else "ogg" if "ogg" in content_type else "wav"
    files = {"file": (f"speech.{suffix}", audio, content_type or "application/octet-stream")}
    data = {"model": settings.transcribe_model, "prompt": _hint()[:900], "response_format": "json"}
    try:
        async with httpx.AsyncClient(timeout=settings.transcribe_seconds) as client:
            r = await client.post(
                settings.transcribe_url,
                headers={"Authorization": f"Bearer {settings.transcribe_key}"},
                files=files,
                data=data,
            )
        if r.status_code >= 400:
            raise NoEars(f"the speech provider said {r.status_code}")
        body = r.json()
    except httpx.HTTPError as e:
        raise NoEars("the speech provider could not be reached") from e
    except ValueError as e:
        raise NoEars("the speech provider sent something unreadable") from e

    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise NoEars("nothing was heard")
    return text.strip()
