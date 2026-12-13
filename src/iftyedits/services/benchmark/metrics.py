"""Benchmark metrics comparing configurations. Estimates only; no performance claims."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Judged:
    """A candidate with its system score and the user's verdict."""

    score: float
    accepted: bool
    start: float
    end: float


def precision_at_k(items: Sequence[Judged], k: int) -> float | None:
    """Fraction of the k highest-scored candidates the user accepted; None if no data."""
    top = sorted(items, key=lambda j: -j.score)[:k]
    return sum(j.accepted for j in top) / len(top) if top else None


def boundary_error(system: tuple[float, float], reference: tuple[float, float]) -> float:
    """Mean absolute start/end error in seconds against a user-corrected range."""
    return (abs(system[0] - reference[0]) + abs(system[1] - reference[1])) / 2


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Word-level edit distance divided by reference length (caption accuracy)."""
    ref, hyp = reference.lower().split(), hypothesis.lower().split()
    if not ref:
        raise ValueError("reference must not be empty")
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1] / len(ref)


def compare_configs(results: dict[str, Sequence[Judged]], k: int = 5) -> dict[str, float | None]:
    """precision@k per configuration name, for the same videos."""
    return {name: precision_at_k(items, k) for name, items in results.items()}
