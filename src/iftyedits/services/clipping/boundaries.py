"""Candidate generation with sentence-aligned, speech-aware boundaries."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from iftyedits.core.clips import ClipCandidate, ScoreWeights
from iftyedits.core.transcript import Sentence, Word
from iftyedits.services.clipping.scoring import score_sentences


@dataclass(frozen=True, slots=True)
class DurationTarget:
    """Configurable clip length range in seconds."""

    min_seconds: float = 20.0
    max_seconds: float = 60.0

    def __post_init__(self) -> None:
        if not 0 < self.min_seconds <= self.max_seconds:
            raise ValueError("Duration target must satisfy 0 < min <= max")


def snap_to_speech(
    start: float,
    end: float,
    words: Sequence[Word],
    scene_cuts: Sequence[float] = (),
    pad: float = 0.25,
    scene_tolerance: float = 0.5,
) -> tuple[float, float]:
    """Pad a range into the surrounding silence, then snap to a nearby scene cut.

    Padding never crosses into a neighbouring word, so no speech is clipped.
    """
    prev_end = max((w.end for w in words if w.end <= start), default=0.0)
    next_start = min((w.start for w in words if w.start >= end), default=end + pad)
    new_start = max(start - pad, (prev_end + start) / 2 if prev_end < start else start)
    new_end = min(end + pad, (end + next_start) / 2 if next_start > end else end)
    for cut in scene_cuts:
        if abs(cut - new_start) <= scene_tolerance and prev_end <= cut <= start:
            new_start = cut
        if abs(cut - new_end) <= scene_tolerance and end <= cut <= next_start:
            new_end = cut
    return new_start, new_end


def generate_candidates(
    sentences: Sequence[Sentence],
    target: DurationTarget,
    weights: ScoreWeights,
    words: Sequence[Word] = (),
    scene_cuts: Sequence[float] = (),
) -> list[ClipCandidate]:
    """Build every sentence-aligned window inside the duration target and score it."""
    candidates: list[ClipCandidate] = []
    for i, first in enumerate(sentences):
        for j in range(i, len(sentences)):
            length = sentences[j].end - first.start
            if length > target.max_seconds:
                break
            if length < target.min_seconds:
                continue
            window = sentences[i : j + 1]
            start, end = snap_to_speech(first.start, sentences[j].end, words, scene_cuts)
            candidates.append(
                ClipCandidate(
                    start=start,
                    end=end,
                    text=" ".join(s.text for s in window),
                    score=score_sentences(window, weights),
                )
            )
    return candidates
