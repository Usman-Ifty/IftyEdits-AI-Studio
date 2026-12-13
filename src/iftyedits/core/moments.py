"""Where a Short really begins and ends: a little build-up first, then the whole payoff.

The suggestions are cut tightly around sentences. A Short works better when the viewer sees the
situation for a few seconds before the moment, and when the reaction after it is not cut off.
Boundaries stay on sentence edges and never cross a join between parts of a long video.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass

from iftyedits.core.models import StoredSegment

LEAD_IN_S = 4.0
"""Build-up shown before the moment."""
TAIL_S = 3.0
"""Time kept after the moment."""
MAX_LEAD_S = 9.0
"""Furthest back a start moves to include the whole sentence being spoken."""
MAX_TAIL_S = 12.0
"""Furthest forward an end moves to let the conversation finish."""
CONTINUES_S = 1.5
"""Speech starting this soon after the last line is part of the same reaction."""
EDGE_S = 0.2


@dataclass(frozen=True, slots=True)
class Limits:
    """What a widened range must respect."""

    duration_s: float
    max_length_s: float
    joins: tuple[float, ...] = ()


def part_around(start_s: float, end_s: float, limits: Limits) -> tuple[float, float]:
    """The stretch of the video, between two joins, that holds this range."""
    middle = (start_s + end_s) / 2
    low = max((j for j in limits.joins if j <= middle), default=0.0)
    high = min((j for j in limits.joins if j > middle), default=limits.duration_s)
    return low, high


def widen(
    start_s: float,
    end_s: float,
    segments: Sequence[StoredSegment],
    limits: Limits,
    *,
    lead_s: float = LEAD_IN_S,
    tail_s: float = TAIL_S,
) -> tuple[float, float]:
    """The range with build-up before it and room for the payoff after it.

    It never gets shorter than the range given, unless that range itself crosses a join.
    """
    low, high = part_around(start_s, end_s, limits)
    start_s, end_s = max(start_s, low), min(end_s, high)

    wanted = max(low, start_s - lead_s)
    earliest = max(low, start_s - max(lead_s, MAX_LEAD_S))
    new_start = wanted
    for s in segments:  # do not start in the middle of a sentence
        if s.start_s < new_start < s.end_s:
            new_start = s.start_s - EDGE_S if s.start_s - EDGE_S >= earliest else s.end_s
    new_start = max(low, min(new_start, start_s))

    furthest = min(high, end_s + max(tail_s, MAX_TAIL_S))
    spoken_to = end_s
    for s in sorted(segments, key=lambda item: item.start_s):
        if s.end_s <= spoken_to or s.start_s > spoken_to + CONTINUES_S:
            continue
        if s.end_s > furthest:
            break
        spoken_to = s.end_s
    new_end = min(furthest, max(end_s + tail_s, spoken_to + EDGE_S))
    for s in segments:  # nor stop in the middle of one
        if s.start_s < new_end < s.end_s:
            new_end = s.end_s + EDGE_S if s.end_s + EDGE_S <= furthest else s.start_s
    new_end = min(high, max(new_end, end_s))

    # too long: give up the tail first, then the build-up, never the moment itself
    if new_end - new_start > limits.max_length_s:
        new_end = max(end_s, new_start + limits.max_length_s)
    if new_end - new_start > limits.max_length_s:
        new_start = min(start_s, new_end - limits.max_length_s)
    return round(new_start, 3), round(new_end, 3)


def separate(
    ranges: Sequence[tuple[str, float, float]], cores: dict[str, tuple[float, float]]
) -> dict[str, tuple[float, float]]:
    """Widened ranges that do not run into each other's moment.

    ``ranges`` holds ``(key, start, end)``; ``cores`` the untouched range of each key. Two
    neighbours meet in the middle of whatever overlaps, without cutting into either moment.
    """
    ordered = sorted(ranges, key=lambda r: cores[r[0]])
    found = {key: (start, end) for key, start, end in ordered}
    for (first, _, _), (second, _, _) in itertools.pairwise(ordered):
        first_start, first_end = found[first]
        second_start, second_end = found[second]
        if first_end <= second_start:
            continue
        middle = (first_end + second_start) / 2
        cut = min(max(middle, cores[first][1]), max(cores[second][0], cores[first][1]))
        found[first] = (first_start, round(cut, 3))
        found[second] = (round(max(second_start, cut), 3), second_end)
    return found


def joined_order(
    parts: Sequence[tuple[int, float, float, float]],
    max_total_s: float,
    max_parts: int,
) -> list[int]:
    """Which ``(id, score, start, end)`` moments to join, in playing order.

    The highest scores are taken while they fit ``max_total_s`` and do not overlap. The best
    one plays first, as the hook; the others follow in the order they happened. Empty when
    fewer than two fit.
    """
    chosen: list[tuple[int, float, float, float]] = []
    total = 0.0
    for part in sorted(parts, key=lambda p: (-p[1], p[2])):
        _, _, start, end = part
        if len(chosen) >= max_parts or total + end - start > max_total_s:
            continue
        if any(start < other[3] and other[2] < end for other in chosen):
            continue
        chosen.append(part)
        total += end - start
    if len(chosen) < 2:
        return []
    return [chosen[0][0], *(p[0] for p in sorted(chosen[1:], key=lambda p: p[2]))]
