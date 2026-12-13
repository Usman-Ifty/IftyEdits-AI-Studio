"""Which parts of a long video are worth fetching.

A multi-hour stream does not need to be processed second by second. A "curve" says how
interesting each stretch looks (YouTube's most-replayed graph, or loudness when there is none),
and the best non-overlapping windows are chosen from it. Pure functions: no I/O.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

Curve = Sequence[tuple[float, float, float]]
"""``(start_s, end_s, value)`` rows; a higher value means more interesting."""

INTRO_SHARE = 0.01
"""The very start is replayed because people start there, not because it is a highlight."""
LOUD_BIN_S = 30.0
PARTS_PER_HOUR = 8
"""Parts looked at per hour of a long video (20 minutes of every hour at 150 s each)."""
LOUD_SHARE = 0.25
"""Share of the parts chosen by loudness when the video also has a replay graph."""


@dataclass(frozen=True, slots=True)
class Part:
    """One chosen stretch: where it was in the source and where it sits in the joined file."""

    source_start_s: float
    source_end_s: float
    start_s: float
    end_s: float


def part_count(duration_s: float, fewest: int, most: int) -> int:
    """How many parts to take from a long video: more for a longer one, within bounds."""
    wanted = math.ceil(max(0.0, duration_s) / 3600.0 * PARTS_PER_HOUR)
    return min(max(fewest, wanted), max(fewest, most))


def pick_windows(
    duration_s: float,
    curve: Curve,
    count: int,
    length_s: float,
    taken: Sequence[tuple[float, float]] = (),
) -> list[tuple[float, float]]:
    """Up to ``count`` non-overlapping ``(start, end)`` windows around the highest values,
    returned in time order. Windows overlapping a ``taken`` one are skipped. Empty when the
    video or the curve cannot be used."""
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
        used = [*taken, *chosen]
        if any(begin < other_end and other_start < finish for other_start, other_end in used):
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


def merge_windows(windows: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """The same stretches in time order, with overlapping or touching ones made into one."""
    merged: list[tuple[float, float]] = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def file_range(
    parts: Sequence[Part], start_s: float, end_s: float, slack_s: float = 1.0
) -> tuple[float, float] | None:
    """Where a time range of the source video sits in the joined file; None when no single
    downloaded part holds it."""
    for part in parts:
        if part.source_start_s - slack_s <= start_s and end_s <= part.source_end_s + slack_s:
            shift = part.start_s - part.source_start_s
            return (
                round(max(part.start_s, start_s + shift), 3),
                round(min(part.end_s, end_s + shift), 3),
            )
    return None


def source_time(parts: Sequence[Part], file_s: float) -> float:
    """The time in the source video of a moment in the stored file (the same time when the
    file is not made of parts)."""
    for part in parts:
        if file_s < part.end_s or part is parts[-1]:
            return part.source_start_s + file_s - part.start_s
    return file_s


def heat_rows(parts: Sequence[Part], curve: Curve) -> list[tuple[float, float, float]]:
    """A source-time curve moved onto the joined file; unchanged when there are no parts."""
    if not parts:
        return list(curve)
    rows = []
    for part in parts:
        shift = part.start_s - part.source_start_s
        for start, end, value in curve:
            low, high = max(start, part.source_start_s), min(end, part.source_end_s)
            if high > low:
                rows.append((round(low + shift, 3), round(high + shift, 3), value))
    return rows


def heat_at(curve: Curve, start_s: float, end_s: float) -> float:
    """How replayed a range is, from 0 to 1 (the highest point of the curve)."""
    top = max((value for _, _, value in curve), default=0.0)
    if top <= 0 or end_s <= start_s:
        return 0.0
    total = sum(
        value * max(0.0, min(end, end_s) - max(start, start_s)) for start, end, value in curve
    )
    return min(1.0, max(0.0, total / (end_s - start_s) / top))


def crosses_join(
    joins: Sequence[float], start_s: float, end_s: float, slack_s: float = 0.5
) -> bool:
    """True when a range runs over a point where two separate parts were joined."""
    return any(start_s + slack_s < join < end_s - slack_s for join in joins)
