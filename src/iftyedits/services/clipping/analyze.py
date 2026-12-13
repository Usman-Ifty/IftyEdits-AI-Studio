"""End-to-end candidate discovery from a word-level transcript."""

from __future__ import annotations

from collections.abc import Sequence

from iftyedits.core.clips import ClipCandidate, ScoreWeights
from iftyedits.core.transcript import Word, split_sentences
from iftyedits.services.clipping.boundaries import DurationTarget, generate_candidates
from iftyedits.services.clipping.selection import select_top


def discover_clips(
    words: Sequence[Word],
    target: DurationTarget | None = None,
    weights: ScoreWeights | None = None,
    limit: int = 10,
    scene_cuts: Sequence[float] = (),
) -> list[ClipCandidate]:
    """Generate, score, de-duplicate and rank clip candidates."""
    if not words:
        return []
    candidates = generate_candidates(
        split_sentences(words),
        target or DurationTarget(),
        weights or ScoreWeights(),
        words,
        scene_cuts,
    )
    return select_top(candidates, limit)
