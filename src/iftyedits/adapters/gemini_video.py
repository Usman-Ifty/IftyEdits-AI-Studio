"""A Gemini model that watches a short video, with the standard library only.

The video is sent inline with the request through ``models.generateContent``, so nothing is
stored as a file at Google. Request and reply shapes follow
https://ai.google.dev/gemini-api/docs/video-understanding (generateContent variant) as read on
2026-12-04; requests with inline data must stay under 20 MB. The key is sent only in a header
that is not forwarded on redirects, and is never logged or put in an error.
"""

from __future__ import annotations

import base64
import json
import socket
import urllib.error
import urllib.request
from collections.abc import Sequence
from urllib.parse import quote

from iftyedits.adapters.llm import daily_limit, is_local
from iftyedits.core.errors import (
    LlmError,
    LlmFormatError,
    LlmQuotaError,
    LlmRateLimitError,
    LlmTimeoutError,
    LlmUnavailableError,
)

MAX_VIDEO_BYTES = 14_000_000
"""Base64 adds a third, which keeps the whole request under 20 MB."""
MAX_REPLY_BYTES = 2_000_000
_BUSY_STATUS = (500, 502, 503, 504)


class GeminiVideoModel:
    """Asks one model after another until one answers about the video."""

    def __init__(
        self, base_url: str, models: Sequence[str], api_key: str, timeout_s: float
    ) -> None:
        base = base_url.rstrip("/")
        if not (base.startswith("https://") or (base.startswith("http://") and is_local(base))):
            raise LlmUnavailableError("The video model address must start with https://.")
        if not models:
            raise LlmUnavailableError("No video model is set.")
        self._base = base
        self._models = tuple(models)
        self._key = api_key
        self._timeout = timeout_s
        self.answered_by = models[0]
        """The model of the last answer."""

    def watch(self, prompt: str, video_mp4: bytes) -> str:
        """The model's reply to ``prompt`` about the video."""
        if len(video_mp4) > MAX_VIDEO_BYTES:
            raise LlmError("The video is too large to send to the model.")
        body = json.dumps(
            {
                "contents": [
                    {
                        "parts": [
                            {
                                "inline_data": {
                                    "mime_type": "video/mp4",
                                    "data": base64.b64encode(video_mp4).decode("ascii"),
                                }
                            },
                            {"text": prompt},
                        ]
                    }
                ]
            }
        ).encode()
        problem: LlmError = LlmUnavailableError("No video model could answer.")
        for model in self._models:
            try:
                reply = self._ask(model, body)
            except (LlmQuotaError, LlmRateLimitError, _NextModel) as exc:
                problem = exc
                continue
            self.answered_by = model
            return reply
        raise problem

    def _ask(self, model: str, body: bytes) -> str:
        request = urllib.request.Request(  # noqa: S310 - scheme checked in __init__
            f"{self._base}/models/{quote(model, safe='')}:generateContent",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        request.add_unredirected_header("x-goog-api-key", self._key)
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                raw = response.read(MAX_REPLY_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise _http_error(exc, model) from exc
        except TimeoutError as exc:
            raise LlmTimeoutError("Gemini took too long to answer.") from exc
        except (urllib.error.URLError, OSError) as exc:
            if isinstance(getattr(exc, "reason", None), socket.timeout):
                raise LlmTimeoutError("Gemini took too long to answer.") from exc
            raise LlmUnavailableError("Gemini could not be reached.") from exc
        if len(raw) > MAX_REPLY_BYTES:
            raise LlmFormatError("Gemini sent more than expected.")
        return _text(raw)


class _NextModel(LlmError):
    """This model cannot answer now; another one may."""


def _http_error(error: urllib.error.HTTPError, model: str) -> LlmError:
    try:
        body = bytes(error.read(100_000))
    except (OSError, AttributeError):
        body = b""
    if error.code in (401, 403):
        return LlmUnavailableError("Gemini refused the key. Check the AI key.")
    if error.code == 429:
        if daily_limit(body) is not None or b"limit: 0" in body:
            return LlmQuotaError("Today's free Gemini limit is used up. Try again tomorrow.")
        return LlmRateLimitError("Gemini is busy. Wait a minute and try again.")
    if error.code == 404:
        return _NextModel(f"Gemini has no model named “{model}”.")
    if error.code in _BUSY_STATUS:
        return _NextModel(f"Gemini is busy (HTTP {error.code}). Try again in a few minutes.")
    return LlmError(f"Gemini answered with an error (HTTP {error.code}).")


def _text(raw: bytes) -> str:
    """The text of the first candidate."""
    try:
        parts = json.loads(raw)["candidates"][0]["content"]["parts"]
        text = "".join(p["text"] for p in parts if "text" in p and not p.get("thought"))
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LlmFormatError("Gemini sent a reply without an answer.") from exc
    if not text.strip():
        raise LlmFormatError("Gemini returned an empty answer.")
    return text
