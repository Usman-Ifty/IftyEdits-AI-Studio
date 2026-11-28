"""Which parts of a long video are worth fetching.

A multi-hour stream does not need to be processed second by second. A "curve" says how
interesting each stretch looks (YouTube's most-replayed graph, or loudness when there is none),
and the best non-overlapping windows are chosen from it. Pure functions: no I/O.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

Curve = Sequence[tuple[float, float, float]]
"""``(start_s, end_s, value)`` rows; a higher value means more interesting."""

INTRO_SHARE = 0.01
"""The very start is replayed because people start there, not because it is a highlight."""
LOUD_BIN_S = 30.0


@dataclass(frozen=True, slots=True)
class Part:
    """One chosen stretch: where it was in the source and where it sits in the joined file."""

    source_start_s: float
    source_end_s: float
    start_s: float
    end_s: float


def pick_windows(
    duration_s: float, curve: Curve, count: int, length_s: float
) -> list[tuple[float, float]]:
    """Up to ``count`` non-overlapping ``(start, end)`` windows around the highest values,
    returned in time order. Empty when the video or the curve cannot be used."""
    if duration_s <= 0 or length_s <= 0 or count <= 0:
        return []
    intro = duration_s * INTRO_SHARE
    ranked = sorted(
        (row for row in curve if row[1] > row[0] and intro <= (row[0] + row[1]) / 2 < duration_s),
        key=lambda row: (-row[2], row[0]),
    )
    chosen: list[tuple[float, float]] = []
    for start, end, _ in ranked:
        if len(chosen) >= count:
            break
        begin = max(0.0, min((start + end - length_s) / 2, duration_s - length_s))
        finish = min(duration_s, begin + length_s)
        if any(begin < other_end and other_start < finish for other_start, other_end in chosen):
            continue
        chosen.append((round(begin, 1), round(finish, 1)))
    return sorted(chosen)


def loudness_curve(db: Sequence[float], frame_s: float) -> list[tuple[float, float, float]]:
    """A curve from a loudness envelope: each 30 s bin scores its loud moments (90th
    percentile), so shouting and reactions stand out from steady talk."""
    per_bin = max(1, round(LOUD_BIN_S / frame_s))
    rows: list[tuple[float, float, float]] = []
    for first in range(0, len(db), per_bin):
        block = sorted(db[first : first + per_bin])
        loud = block[min(len(block) - 1, int(len(block) * 0.9))]
        rows.append((first * frame_s, (first + len(block)) * frame_s, loud))
    return rows


def crosses_join(
    joins: Sequence[float], start_s: float, end_s: float, slack_s: float = 0.5
) -> bool:
    """True when a range runs over a point where two separate parts were joined."""
    return any(start_s + slack_s < join < end_s - slack_s for join in joins)
