"""Zoom shots and jump cuts: alternating punch-in levels with a slow push inside each shot."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

Shot = tuple[float, float]


def zoom_shots(
    segment_lengths: Sequence[float], sentence_ends: Sequence[float], max_shot: float = 7.0
) -> list[Shot]:
    """Shots on the edited timeline: one per kept segment, long ones split at sentence ends.

    Joints between kept segments are the natural jump-cut points, so zoom level changes there
    hide the removed pause. A long continuous segment is split only at a sentence end.
    """
    shots: list[Shot] = []
    offset = 0.0
    for length in segment_lengths:
        pending = [(offset, offset + length)]
        while pending:
            a, b = pending.pop(0)
            inside = [e for e in sentence_ends if a + 1.5 < e < b - 1.5]
            if b - a > max_shot and inside:
                cut = min(inside, key=lambda e: abs(e - (a + b) / 2))
                pending = [(a, cut), (cut, b), *pending]
            else:
                shots.append((a, b))
        offset += length
    return shots


def zoom_expression(shots: Sequence[Shot], level: float = 1.08, push: float = 0.03) -> str:
    """FFmpeg expression of ``t`` giving the zoom factor (1.0 = none)."""
    parts = []
    for index, (a, b) in enumerate(shots):
        base = 1.0 if index % 2 == 0 else level
        parts.append(f"gte(t,{a:.3f})*lt(t,{b:.3f})*({base}+{push}*(t-{a:.3f})/{b - a:.3f})")
    if not parts:
        return "1"
    end = shots[-1][1]
    parts.append(f"gte(t,{end:.3f})*{1.0 if (len(shots) - 1) % 2 == 0 else level}")
    return "+".join(parts)


def pan_expression(keyframes: Sequence[tuple[float, float]]) -> str:
    """Piecewise-linear centre-x as an FFmpeg expression of ``t`` (time must increase)."""
    if len(keyframes) == 1:
        return f"{keyframes[0][1]:.1f}"
    first_t, first_x = keyframes[0]
    last_t, last_x = keyframes[-1]
    parts = [f"lt(t,{first_t:.3f})*{first_x:.1f}", f"gte(t,{last_t:.3f})*{last_x:.1f}"]
    for (t0, x0), (t1, x1) in pairwise(keyframes):
        parts.append(
            f"gte(t,{t0:.3f})*lt(t,{t1:.3f})*({x0:.1f}+({x1 - x0:.1f})*(t-{t0:.3f})/{t1 - t0:.3f})"
        )
    return "+".join(parts)
