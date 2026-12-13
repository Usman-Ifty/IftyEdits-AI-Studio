"""Tests for LLM suggestion grounding and the unavailable provider."""

from __future__ import annotations

import pytest

from iftyedits.adapters.llm import UnavailableProvider
from iftyedits.core.errors import ProviderUnavailableError
from iftyedits.core.transcript import Word
from iftyedits.services.clipping.grounding import Suggestion, validate_suggestion

WORDS = [
    Word(t, i * 0.5, i * 0.5 + 0.4)
    for i, t in enumerate(["we", "built", "it", "in", "a", "garage"])
]


def test_grounded_suggestion_passes() -> None:
    assert validate_suggestion(Suggestion(0.0, 3.0, "Built it, in a garage"), WORDS) is None


@pytest.mark.parametrize(
    "s",
    [
        Suggestion(0.0, 3.0, "we landed on the moon"),
        Suggestion(50.0, 60.0, "we built it"),
        Suggestion(2.0, 1.0, "we built it"),
        Suggestion(0.0, 3.0, "  "),
    ],
)
def test_ungrounded_rejected(s: Suggestion) -> None:
    assert validate_suggestion(s, WORDS) is not None


def test_unavailable_provider_reports() -> None:
    p = UnavailableProvider()
    assert not p.available()
    with pytest.raises(ProviderUnavailableError):
        p.complete("hi")
