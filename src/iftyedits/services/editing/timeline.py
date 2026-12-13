"""Silence removal as a list of kept source segments, driven by word timestamps."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

from iftyedits.core.transcript import Word

Segment = tuple[float, float]


def keep_segments(
    words: Sequence[Word], start: float, end: float, max_gap: float = 0.7, keep: float = 0.2
) -> list[Segment]:
    """Source segments of [start, end] left after cutting long pauses between words.

    A pause longer than ``max_gap`` is shortened to ``2 * keep`` seconds; speech is never cut.
    """
    if end <= start:
        raise ValueError("end must be after start")
    inside = [w for w in words if w.end > start and w.start < end]
    segments: list[Segment] = []
    seg_start = start
    for prev, nxt in pairwise(inside):
        if nxt.start - prev.end > max_gap:
            segments.append((seg_start, prev.end + keep))
            seg_start = nxt.start - keep
    segments.append((seg_start, end))
    return [(a, b) for a, b in segments if b - a > 0.01]


def remap(time: float, segments: Sequence[Segment]) -> float:
    """Map a source time onto the edited timeline, clamping times inside removed gaps."""
    offset = 0.0
    for a, b in segments:
        if time < a:
            return offset
        if time <= b:
            return offset + (time - a)
        offset += b - a
    return offset


def total_duration(segments: Sequence[Segment]) -> float:
    """Length of the edited timeline."""
    return sum(b - a for a, b in segments)
