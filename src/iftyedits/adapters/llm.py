"""A language-model client for any OpenAI-compatible chat endpoint (Ollama, LM Studio, ...).

The default endpoint is a local Ollama server, so nothing leaves the machine unless the owner
points ``IFTYEDITS_LLM_BASE_URL`` somewhere else, for example at Google's Gemini API. Standard
library only. The API key is read from settings, sent only in the Authorization header, and never
logged or put in an error. A busy or rate-limiting service (429, 503) is retried a bounded number
of times, except when it says the allowance of the whole day is used up. With fallback models
configured, the next one is asked when a model cannot answer for such a reason.
"""

from __future__ import annotations

import contextlib
import json
import logging
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from urllib.parse import urlparse

from iftyedits.config import Settings
from iftyedits.core.errors import (
    LlmBusyError,
    LlmError,
    LlmFormatError,
    LlmQuotaError,
    LlmRateLimitError,
    LlmTimeoutError,
    LlmUnavailableError,
)
from iftyedits.core.protocols import TextModel
from iftyedits.core.usage import Usage

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_RETRY_STATUS = {429, 503}
_BUSY_STATUS = {500, 502, 503, 504}
logger = logging.getLogger(__name__)
_FIRST_WAIT_S = 20.0
"""Free online tiers limit requests per minute, so a short wait would be wasted."""
_MAX_WAIT_S = 60.0


def endpoint_host(base_url: str) -> str:
    """Host name of the endpoint (what the UI shows; never the path or credentials)."""
    return urlparse(base_url).hostname or ""


def is_local(base_url: str) -> bool:
    """True when prompts stay on this computer."""
    return endpoint_host(base_url) in _LOCAL_HOSTS


class OpenAICompatibleModel:
    """Chat completions over HTTP."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        timeout_s: float,
        *,
        max_retries: int = 0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise LlmUnavailableError("The AI endpoint must be an http:// or https:// address.")
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._model = model
        self._api_key = api_key
        self._timeout = timeout_s
        self._retries = max_retries
        self._sleep = sleep
        self.last_usage: Usage | None = None

    @property
    def name(self) -> str:
        """Model identifier."""
        return self._model

    def _send(self, request: urllib.request.Request) -> bytes:
        attempt = 0
        while True:
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                    return bytes(response.read(8_000_000))
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    resets_in = daily_limit(_error_body(exc))
                    if resets_in is not None:
                        raise LlmQuotaError(
                            f"Today's free limit for {self._model} is used up. "
                            f"{_resets(resets_in)}",
                            resets_in or None,
                        ) from exc
                if exc.code not in _RETRY_STATUS or attempt >= self._retries:
                    raise
                self._sleep(_wait_s(exc.headers.get("retry-after"), attempt))
                attempt += 1

    def complete(self, system: str, user: str, *, max_tokens: int = 2048) -> str:
        """Send one prompt and return the reply text."""
        self.last_usage = None
        payload = json.dumps(
            {
                "model": self._model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": 0.3,
                "max_tokens": max_tokens,
                "stream": False,
            }
        ).encode()
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        request = urllib.request.Request(self._url, data=payload, headers=headers, method="POST")  # noqa: S310 - scheme checked in __init__
        try:
            body = self._send(request)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise LlmRateLimitError(
                    "The AI service is rate limiting requests. Wait and retry."
                ) from exc
            if exc.code in (401, 403):
                raise LlmUnavailableError(
                    "The AI service rejected the credentials (check IFTYEDITS_LLM_API_KEY)."
                ) from exc
            if exc.code == 404:
                raise LlmUnavailableError(
                    f"The AI service has no model named “{self._model}” or no chat endpoint."
                ) from exc
            kind = LlmBusyError if exc.code in _BUSY_STATUS else LlmError
            raise kind(f"The AI service answered with an error (HTTP {exc.code}).") from exc
        except TimeoutError as exc:
            raise LlmTimeoutError("The AI service took too long to answer.") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, socket.timeout | TimeoutError):
                raise LlmTimeoutError("The AI service took too long to answer.") from exc
            raise LlmUnavailableError(
                "Could not reach the AI service. Is it running? "
                f"(host: {endpoint_host(self._url) or 'unknown'})"
            ) from exc
        except OSError as exc:
            raise LlmUnavailableError("Could not reach the AI service.") from exc
        try:
            data = json.loads(body)
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LlmFormatError("The AI service reply was not in the expected format.") from exc
        used = data.get("usage") if isinstance(data, dict) else None
        if isinstance(used, dict):
            p_tok, c_tok = used.get("prompt_tokens"), used.get("completion_tokens")
            self.last_usage = Usage(
                p_tok if isinstance(p_tok, int) and not isinstance(p_tok, bool) else None,
                c_tok if isinstance(c_tok, int) and not isinstance(c_tok, bool) else None,
            )
        if not isinstance(content, str) or not content.strip():
            raise LlmFormatError("The AI service returned an empty answer.")
        return content


def _wait_s(retry_after: str | None, attempt: int) -> float:
    """Seconds to wait before the next try: what the service asked for, else a doubling wait."""
    try:
        asked = float(retry_after) if retry_after else _FIRST_WAIT_S * 2**attempt
    except ValueError:
        asked = _FIRST_WAIT_S * 2**attempt
    return min(max(0.0, asked), _MAX_WAIT_S)


def _error_body(error: urllib.error.HTTPError) -> bytes:
    try:
        return bytes(error.read(100_000))
    except (OSError, AttributeError):
        return b""


def daily_limit(body: bytes) -> float | None:
    """Seconds until the allowance returns when an error reply says a per-day limit is used up
    (0 when it does not say when), else None. Reads the shape of Google's quota errors."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    per_day, wait = False, 0.0
    pending: list[object] = [data]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            quota, delay = item.get("quotaId"), item.get("retryDelay")
            per_day = per_day or (isinstance(quota, str) and "PerDay" in quota)
            if isinstance(delay, str):
                with contextlib.suppress(ValueError):
                    wait = max(0.0, float(delay.removesuffix("s")))
            pending.extend(item.values())
    return wait if per_day else None


def _resets(seconds: float, now: datetime | None = None) -> str:
    if seconds <= 0:
        return "It resets within a day."
    when = (now or datetime.now().astimezone()) + timedelta(seconds=seconds + 59)
    return f"It resets around {when:%H:%M} on {when.day} {when:%B}."


class FallbackModel:
    """Asks the first model; when it cannot answer for lack of allowance or because the service
    is busy, the next ones in order. A model whose daily limit is used up is not asked again."""

    def __init__(
        self, models: Sequence[TextModel], clock: Callable[[], float] = time.monotonic
    ) -> None:
        if not models:
            raise ValueError("Give at least one model")
        self._models = tuple(models)
        self._used = self._models[0]
        self._clock = clock
        self._spent: dict[str, tuple[float, LlmQuotaError]] = {}
        self.last_usage: Usage | None = None

    @property
    def name(self) -> str:
        """The model that answered last (or was asked last)."""
        return self._used.name

    def complete(self, system: str, user: str, *, max_tokens: int = 2048) -> str:
        """The first answer any of the models can give."""
        self.last_usage = None
        problems: list[LlmError] = []
        for index, model in enumerate(self._models):
            spent = self._spent.get(model.name)
            if spent is not None and self._clock() < spent[0]:
                problems.append(spent[1])
                continue
            self._used = model
            try:
                reply = model.complete(system, user, max_tokens=max_tokens)
            except LlmQuotaError as exc:
                until = self._clock() + (exc.retry_after_s or 3600.0)
                self._spent[model.name] = (until, exc)
                problems.append(exc)
            except (LlmRateLimitError, LlmBusyError) as exc:
                problems.append(exc)
            except LlmError as exc:
                if index == 0:  # a wrong key or a bad answer is not a reason to switch
                    raise
                problems.append(exc)
            else:
                used = getattr(model, "last_usage", None)
                self.last_usage = used if isinstance(used, Usage) else None
                if index:
                    logger.info("%s answered instead of %s", model.name, self._models[0].name)
                return reply
            logger.warning("%s could not answer: %s", model.name, problems[-1])
        raise _most_useful(problems)


def _most_useful(problems: Sequence[LlmError]) -> LlmError:
    """What to report when no model answered: something worth waiting for comes first."""
    passing = [
        p
        for p in problems
        if isinstance(p, LlmRateLimitError | LlmBusyError) and not isinstance(p, LlmQuotaError)
    ]
    if passing:
        return passing[0]
    spent = [p for p in problems if isinstance(p, LlmQuotaError)]
    if len(spent) < len(problems) or len(spent) == 1:
        return problems[0]  # the first model's own reason says it best
    waits = [p.retry_after_s for p in spent if p.retry_after_s]
    soonest = min(waits) if waits else None
    return LlmQuotaError(
        f"Today's free limit is used up for every AI model. {_resets(soonest or 0)}", soonest
    )


def build_model(settings: Settings) -> TextModel | None:
    """The configured model (with its fallbacks), or None when no model name is set."""
    first = settings.llm_model.strip()
    if not first:
        return None
    others = [name.strip() for name in settings.llm_fallback_models.split(",")]
    models = [
        OpenAICompatibleModel(
            settings.llm_base_url,
            name,
            settings.llm_api_key.get_secret_value(),
            settings.llm_timeout_s,
            max_retries=settings.ai_max_retries,
        )
        for name in dict.fromkeys([first, *others])
        if name
    ]
    return models[0] if len(models) == 1 else FallbackModel(models)
