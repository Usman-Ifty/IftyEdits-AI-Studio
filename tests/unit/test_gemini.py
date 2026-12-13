"""An online OpenAI-compatible service such as Gemini, through a local stub."""

from __future__ import annotations

import io
import json
import urllib.request
from collections.abc import Callable

import pytest
from pydantic import SecretStr

from iftyedits.adapters.ai_router import build_text_model, check_local, probe_ollama
from iftyedits.adapters.llm import OpenAICompatibleModel
from iftyedits.config import Settings
from iftyedits.core.errors import LlmError, LlmRateLimitError
from tests.unit.test_ai_providers import Reply, Stub, serve  # noqa: F401

OK = json.dumps({"choices": [{"message": {"content": "fine"}}]}).encode()
KEY = "test-key-not-real"


def _model(stub: Stub, retries: int, waits: list[float]) -> OpenAICompatibleModel:
    return OpenAICompatibleModel(
        stub.url, "gemini-test", KEY, 5, max_retries=retries, sleep=waits.append
    )


def test_a_rate_limit_is_waited_out(serve: Callable[[list[Reply]], Stub]) -> None:  # noqa: F811
    stub = serve([(429, b"{}", {}), (503, b"{}", {"retry-after": "7"}), (200, OK, {})])
    waits: list[float] = []
    assert _model(stub, 2, waits).complete("s", "u") == "fine"
    assert waits == [20.0, 7.0]


def test_retries_are_bounded(serve: Callable[[list[Reply]], Stub]) -> None:  # noqa: F811
    stub = serve([(429, b"{}", {"retry-after": "999"}), (429, b"{}", {})])
    waits: list[float] = []
    with pytest.raises(LlmRateLimitError):
        _model(stub, 1, waits).complete("s", "u")
    assert waits == [60.0]


def test_other_errors_are_not_retried(serve: Callable[[list[Reply]], Stub]) -> None:  # noqa: F811
    stub = serve([(400, b"{}", {})])
    waits: list[float] = []
    with pytest.raises(LlmError, match="HTTP 400") as caught:
        _model(stub, 2, waits).complete("s", "u")
    assert waits == [] and KEY not in str(caught.value)


def test_the_configured_service_is_used_and_probed_with_the_key(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str | None] = []

    def fake(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        sent.append(request.get_header("Authorization"))
        return io.BytesIO(json.dumps({"data": [{"id": "models/gemini-test"}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    configured = settings.model_copy(
        update={
            "llm_base_url": "https://example.invalid/v1beta/openai",
            "llm_model": "gemini-test",
            "llm_api_key": SecretStr(KEY),
        }
    )
    model = build_text_model(configured)
    assert model is not None and model.name == "ollama:gemini-test"
    said = probe_ollama(configured)
    assert "is installed" in said and KEY not in said
    assert sent == [f"Bearer {KEY}"]


def test_the_connection_test_leaves_room_for_thinking(
    settings: Settings,
    serve: Callable[[list[Reply]], Stub],  # noqa: F811
) -> None:
    stub = serve([(200, OK, {})])
    configured = settings.model_copy(update={"llm_base_url": stub.url, "llm_model": "m"})
    assert "answered" in check_local(configured)
    asked = stub.seen[0][1]["max_tokens"]
    assert isinstance(asked, int) and asked >= 1024
