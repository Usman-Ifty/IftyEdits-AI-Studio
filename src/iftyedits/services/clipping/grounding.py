"""Reject LLM-suggested moments that are not supported by the transcript."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from iftyedits.core.transcript import Word


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A moment proposed by an LLM, with the quote it claims to rely on."""

    start: float
    end: float
    quote: str


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", text.lower()))


def validate_suggestion(
    suggestion: Suggestion, words: Sequence[Word], tolerance: float = 1.0
) -> str | None:
    """Return None when grounded, else the reason the suggestion is rejected."""
    if not words:
        return "empty transcript"
    if suggestion.end <= suggestion.start:
        return "end is not after start"
    if suggestion.start < words[0].start - tolerance or suggestion.end > words[-1].end + tolerance:
        return "timestamps outside the transcript"
    inside = [w for w in words if w.end >= suggestion.start and w.start <= suggestion.end]
    if not _norm(suggestion.quote):
        return "missing quote"
    if _norm(suggestion.quote) not in _norm(" ".join(w.text for w in inside)):
        return "quote not found in the transcript within the stated range"
    return None
