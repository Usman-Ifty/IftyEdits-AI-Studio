"""A Gemini image model through Google's Interactions API, with the standard library only.

Image models need a key with billing, so every successful request costs money: nothing is
retried here, and a request is only made when the owner presses the button for it. The key is
sent only in a header that is not forwarded on redirects, and is never logged or put in an error.
Request and reply shapes follow https://ai.google.dev/gemini-api/docs/image-generation as read on
2026-11-29.
"""

from __future__ import annotations

import base64
import binascii
import json
import socket
import urllib.error
import urllib.request

from iftyedits.adapters.llm import daily_limit, is_local
from iftyedits.core.errors import (
    LlmError,
    LlmFormatError,
    LlmQuotaError,
    LlmRateLimitError,
    LlmTimeoutError,
    LlmUnavailableError,
)

API_REVISION = "2026-05-20"
MAX_REPLY_BYTES = 40_000_000
NOT_IN_PLAN = (
    "This image key's plan does not include image generation. Turn on billing for its project "
    "in Google AI Studio."
)


class GeminiImageModel:
    """Draws one picture per call."""

    def __init__(self, base_url: str, model: str, api_key: str, timeout_s: float) -> None:
        base = base_url.rstrip("/")
        if not (base.startswith("https://") or (base.startswith("http://") and is_local(base))):
            raise LlmUnavailableError("The image service address must start with https://.")
        self._url = f"{base}/interactions"
        self._model = model
        self._key = api_key
        self._timeout = timeout_s

    @property
    def name(self) -> str:
        """The model asked."""
        return self._model

    def generate(self, prompt: str, reference_jpeg: bytes | None = None) -> bytes:
        """The bytes of a 9:16 picture for ``prompt``, built on ``reference_jpeg`` if given."""
        parts: list[dict[str, str]] = [{"type": "text", "text": prompt}]
        if reference_jpeg is not None:
            data = base64.b64encode(reference_jpeg).decode("ascii")
            parts.append({"type": "image", "mime_type": "image/jpeg", "data": data})
        body = json.dumps(
            {
                "model": self._model,
                "input": parts,
                "response_format": {"type": "image", "aspect_ratio": "9:16"},
            }
        ).encode()
        request = urllib.request.Request(  # noqa: S310 - scheme checked in __init__
            self._url,
            data=body,
            headers={"Content-Type": "application/json", "Api-Revision": API_REVISION},
        )
        request.add_unredirected_header("x-goog-api-key", self._key)
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                raw = response.read(MAX_REPLY_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise _http_error(exc) from exc
        except TimeoutError as exc:
            raise LlmTimeoutError("The image service took too long to answer.") from exc
        except (urllib.error.URLError, OSError) as exc:
            if isinstance(getattr(exc, "reason", None), socket.timeout):
                raise LlmTimeoutError("The image service took too long to answer.") from exc
            raise LlmUnavailableError("The image service could not be reached.") from exc
        if len(raw) > MAX_REPLY_BYTES:
            raise LlmFormatError("The image service sent more than expected.")
        return _picture(raw)


def _http_error(error: urllib.error.HTTPError) -> LlmError:
    try:
        body = bytes(error.read(100_000))
    except (OSError, AttributeError):
        body = b""
    if error.code in (401, 403):
        return LlmUnavailableError("The image service refused the key. Check the image key.")
    if error.code == 429:
        if b"limit: 0" in body:
            return LlmQuotaError(NOT_IN_PLAN)
        if daily_limit(body) is not None:
            return LlmQuotaError("Today's image limit is used up. Try again tomorrow.")
        return LlmRateLimitError("The image service is busy. Wait a minute and try again.")
    return LlmError(f"The image service answered with an error (HTTP {error.code}).")


def _picture(raw: bytes) -> bytes:
    """The first image in the model's output."""
    try:
        data = json.loads(raw)
        blocks = [
            block
            for step in data["steps"]
            if step.get("type") == "model_output"
            for block in step.get("content", [])
        ]
        for block in blocks:
            if block.get("type") == "image" and block.get("data"):
                return base64.b64decode(block["data"], validate=True)
    except (ValueError, KeyError, TypeError, AttributeError, binascii.Error) as exc:
        raise LlmFormatError("The image service sent an unexpected reply.") from exc
    raise LlmFormatError("The model answered without a picture. Change the prompt and try again.")
