"""Fallback models and the daily limit of a free online service, through local stubs."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import pytest

from iftyedits.adapters.ai_router import build_text_model
from iftyedits.adapters.llm import (
    FallbackModel,
    OpenAICompatibleModel,
    _resets,
    build_model,
    daily_limit,
)
from iftyedits.config import Settings
from iftyedits.core.errors import (
    LlmBusyError,
    LlmError,
    LlmFormatError,
    LlmQuotaError,
    LlmRateLimitError,
    LlmUnavailableError,
)
from iftyedits.core.usage import Usage
from iftyedits.services.ai_clips import _patiently
from tests.unit.test_ai_providers import Reply, Stub, serve  # noqa: F401

OK = json.dumps({"choices": [{"message": {"content": "fine"}}]}).encode()


def _quota_body(quota_id: str, delay: str = "48291s") -> bytes:
    """The shape Google answers a used-up quota with."""
    return json.dumps(
        [
            {
                "error": {
                    "code": 429,
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [
                        {"@type": "QuotaFailure", "violations": [{"quotaId": quota_id}]},
                        {"@type": "RetryInfo", "retryDelay": delay},
                    ],
                }
            }
        ]
    ).encode()


DAILY = _quota_body("GenerateRequestsPerDayPerProjectPerModel-FreeTier")


class Fake:
    """A model that answers or raises what it is told to, in order."""

    def __init__(self, name: str, *replies: str | LlmError) -> None:
        self.name = name
        self.replies = list(replies)
        self.calls = 0
        self.last_usage: Usage | None = None

    def complete(self, system: str, user: str, *, max_tokens: int = 2048) -> str:
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, LlmError):
            raise reply
        self.last_usage = Usage(3, 4)
        return reply


def test_a_daily_limit_is_recognised_with_its_reset() -> None:
    assert daily_limit(DAILY) == 48291.0
    assert daily_limit(_quota_body("RequestsPerDay-FreeTier", "soon")) == 0.0
    assert daily_limit(_quota_body("GenerateRequestsPerMinutePerProject-FreeTier")) is None
    assert daily_limit(b"{}") is None
    assert daily_limit(b"not json") is None


def test_the_reset_time_is_told_in_local_time() -> None:
    now = datetime(2026, 11, 28, 23, 35, tzinfo=timezone(timedelta(hours=5)))
    assert _resets(48291, now) == "It resets around 13:00 on 29 November."
    assert _resets(0, now) == "It resets within a day."


def test_a_daily_limit_is_not_waited_for(serve: Callable[[list[Reply]], Stub]) -> None:  # noqa: F811
    stub = serve([(429, DAILY, {})])
    waits: list[float] = []
    model = OpenAICompatibleModel(stub.url, "big", "", 5, max_retries=2, sleep=waits.append)
    with pytest.raises(LlmQuotaError, match="Today's free limit for big is used up") as caught:
        model.complete("s", "u")
    assert waits == [] and caught.value.retry_after_s == 48291.0
    assert "rate limit" not in str(caught.value).lower()  # nothing pauses and tries again


def test_a_busy_service_has_its_own_error(serve: Callable[[list[Reply]], Stub]) -> None:  # noqa: F811
    stub = serve([(503, b"{}", {})])
    with pytest.raises(LlmBusyError, match="HTTP 503"):
        OpenAICompatibleModel(stub.url, "big", "", 5).complete("s", "u")


def test_the_next_model_answers_and_the_used_up_one_is_left_alone() -> None:
    first = Fake("big", LlmQuotaError("used up", 600.0), "big again")
    second = Fake("lite", "one", "two")
    now = [0.0]
    model = FallbackModel([first, second], clock=lambda: now[0])
    assert model.name == "big"
    assert model.complete("s", "u") == "one"
    assert model.name == "lite" and model.last_usage == Usage(3, 4)
    assert model.complete("s", "u") == "two"
    assert first.calls == 1
    now[0] = 601.0
    assert model.complete("s", "u") == "big again" and model.name == "big"


@pytest.mark.parametrize("problem", [LlmRateLimitError("slow down"), LlmBusyError("busy")])
def test_a_passing_problem_moves_on_and_is_tried_again_later(problem: LlmError) -> None:
    first = Fake("big", problem, "back")
    model = FallbackModel([first, Fake("lite", "one")])
    assert model.complete("s", "u") == "one"
    assert model.complete("s", "u") == "back"


@pytest.mark.parametrize("problem", [LlmUnavailableError("bad key"), LlmFormatError("bad")])
def test_other_problems_of_the_first_model_are_final(problem: LlmError) -> None:
    second = Fake("lite", "one")
    with pytest.raises(type(problem)):
        FallbackModel([Fake("big", problem), second]).complete("s", "u")
    assert second.calls == 0


def test_a_broken_fallback_is_passed_over() -> None:
    first, typo = Fake("big", LlmBusyError("busy")), Fake("typo", LlmUnavailableError("404"))
    model = FallbackModel([first, typo, Fake("tiny", "x")])
    assert model.complete("s", "u") == "x"


def test_when_every_daily_limit_is_used_up_the_soonest_reset_is_told() -> None:
    model = FallbackModel(
        [Fake("big", LlmQuotaError("a", 7200.0)), Fake("lite", LlmQuotaError("b", 3600.0))]
    )
    for _ in range(2):  # the second time nobody is asked again
        with pytest.raises(LlmQuotaError, match="every AI model") as caught:
            model.complete("s", "u")
        assert caught.value.retry_after_s == 3600.0


def test_what_can_be_waited_out_is_reported_first() -> None:
    model = FallbackModel(
        [Fake("big", LlmQuotaError("used up")), Fake("lite", LlmRateLimitError("slow down"))]
    )
    with pytest.raises(LlmRateLimitError, match="slow down"):
        model.complete("s", "u")


def test_a_broken_fallback_does_not_hide_the_first_reason() -> None:
    model = FallbackModel(
        [Fake("big", LlmQuotaError("big is used up")), Fake("typo", LlmUnavailableError("404"))]
    )
    with pytest.raises(LlmQuotaError, match="big is used up"):
        model.complete("s", "u")


def test_fallbacks_need_at_least_one_model() -> None:
    with pytest.raises(ValueError, match="at least one"):
        FallbackModel([])


def test_a_used_up_day_is_not_waited_for_by_the_clip_ranking() -> None:
    model = Fake("big", LlmQuotaError("used up"))
    waits: list[float] = []

    def wait(seconds: float) -> None:
        waits.append(seconds)

    with pytest.raises(LlmQuotaError):
        _patiently(model, "s", "p", wait)
    assert waits == [] and model.calls == 1


def test_the_setting_builds_the_chain(settings: Settings) -> None:
    one = settings.model_copy(update={"llm_model": "big"})
    assert isinstance(build_model(one), OpenAICompatibleModel)
    same = one.model_copy(update={"llm_fallback_models": " big , "})
    assert isinstance(build_model(same), OpenAICompatibleModel)
    chain = one.model_copy(update={"llm_fallback_models": "lite, tiny"})
    model = build_model(chain)
    assert isinstance(model, FallbackModel)
    assert [m.name for m in model._models] == ["big", "lite", "tiny"]


def test_the_app_uses_the_fallback_and_names_who_answered(
    settings: Settings,
    serve: Callable[[list[Reply]], Stub],  # noqa: F811
) -> None:
    stub = serve([(429, DAILY, {}), (200, OK, {})])
    configured = settings.model_copy(
        update={"llm_base_url": stub.url, "llm_model": "big", "llm_fallback_models": "lite"}
    )
    model = build_text_model(configured)
    assert model is not None and model.name == "ollama:big"
    assert model.complete("s", "u") == "fine"
    assert model.name == "ollama:lite"
    assert [body["model"] for _, body in stub.seen] == ["big", "lite"]
