"""Measure clip selection against hand-labelled examples. Pure functions, no I/O.

A labelled example is a transcript plus the time spans a person marked as complete, worth-it
clips. Three numbers come out for the top few ranked clips: how often one of them lands on a
labelled span (hit rate), how many start on a thought opener instead of in the middle of one,
and how many end on a finished sentence. They measure the engine on the examples supplied, so
they say nothing about footage that looks different.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from iftyedits.core.scoring import overlap_fraction

OPENERS_THAT_CONTINUE = frozenset(
    {"and", "but", "so", "because", "then", "which", "that", "also", "or", "plus", "however"}
    | {"anyway"}
)
"""A sentence starting with one of these usually continues an earlier thought."""
HIT_OVERLAP = 0.6
"""A clip hits a labelled span when it covers this share of the shorter of the two."""


class ClipLike(Protocol):
    """Anything with a time span and its text: a scored or a stored clip suggestion."""

    @property
    def start_s(self) -> float: ...
    @property
    def end_s(self) -> float: ...
    @property
    def excerpt(self) -> str: ...


@dataclass(frozen=True, slots=True)
class Labelled:
    """One transcript with the spans a person judged to be good complete clips."""

    name: str
    good_spans: tuple[tuple[float, float], ...]


@dataclass(frozen=True, slots=True)
class EvalResult:
    """Aggregate over every example."""

    examples: int
    hit_rate: float
    clean_start_rate: float
    clean_end_rate: float


def starts_mid_thought(excerpt: str) -> bool:
    """True when a clip's first words continue a thought from before it."""
    first = excerpt.strip().split(" ", 1)[0].strip(",.!?;:'\"").lower()
    return first in OPENERS_THAT_CONTINUE


def ends_unfinished(excerpt: str) -> bool:
    """True when a clip's text does not finish with sentence punctuation."""
    return not excerpt.rstrip().endswith((".", "?", "!", "…", '."', '?"', '!"'))


def hit(clips: Sequence[ClipLike], good: Sequence[tuple[float, float]]) -> bool:
    """Does any clip cover a labelled span well enough?"""
    return any(
        overlap_fraction((c.start_s, c.end_s), span) >= HIT_OVERLAP for c in clips for span in good
    )


def evaluate(per_example: Sequence[tuple[Labelled, Sequence[ClipLike]]]) -> EvalResult:
    """Score the top clips of each example. Empty input gives zeros, not an error."""
    hits = starts = ends = clips = 0
    for label, top in per_example:
        hits += hit(top, label.good_spans)
        for clip in top:
            clips += 1
            starts += not starts_mid_thought(clip.excerpt)
            ends += not ends_unfinished(clip.excerpt)
    n = len(per_example)
    return EvalResult(
        n,
        hits / n if n else 0.0,
        starts / clips if clips else 0.0,
        ends / clips if clips else 0.0,
    )
