"""Ranking, duplicate detection and overlap elimination."""

from __future__ import annotations

import re
from collections.abc import Sequence

from iftyedits.core.clips import ClipCandidate


def _overlap_ratio(a: ClipCandidate, b: ClipCandidate) -> float:
    shared = min(a.end, b.end) - max(a.start, b.start)
    return max(shared, 0.0) / min(a.duration, b.duration)


def _similarity(a: ClipCandidate, b: ClipCandidate) -> float:
    sa = set(re.findall(r"[a-z']+", a.text.lower()))
    sb = set(re.findall(r"[a-z']+", b.text.lower()))
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


def select_top(
    candidates: Sequence[ClipCandidate],
    limit: int,
    max_overlap: float = 0.1,
    max_similarity: float = 0.7,
) -> list[ClipCandidate]:
    """Pick the best non-overlapping, non-duplicate candidates by total score."""
    chosen: list[ClipCandidate] = []
    for cand in sorted(candidates, key=lambda c: (-c.score.total, c.start)):
        if len(chosen) >= limit:
            break
        if any(
            _overlap_ratio(cand, kept) > max_overlap or _similarity(cand, kept) > max_similarity
            for kept in chosen
        ):
            continue
        chosen.append(cand)
    return chosen
