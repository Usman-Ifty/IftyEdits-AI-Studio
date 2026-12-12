"""Rules of the daily queue: what may be proposed, how many a day, and when to give up.

Pure functions. The queue only prepares Shorts for the owner. It never uploads, schedules or
publishes: approving an item here means "worth sending to the Upload page", where the upload
itself still needs the quality ticks and the owner's confirmation.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from iftyedits.core import rights as rt

PROPOSED = "proposed"
READY = "ready"
APPROVED = "approved"
REJECTED = "rejected"
FAILED = "failed"
STATUSES = (PROPOSED, READY, APPROVED, REJECTED, FAILED)
OPEN = (PROPOSED, READY)
"""Items that still count toward the day's quota."""

MAX_PER_DAY = 2
DEFAULT_PER_DAY = 1
DEFAULT_MIN_SCORE = 60.0
MAX_ATTEMPTS = 3
"""Render attempts before an item is marked failed and reported."""


@dataclass(frozen=True, slots=True)
class Pick:
    """A suggestion the planner may propose."""

    video_id: int
    key: str
    title: str
    score: float
    confidence: float
    why: str


def clamp_per_day(value: int) -> int:
    """The daily target, kept between 1 and the maximum of two."""
    return max(1, min(MAX_PER_DAY, value))


def rights_problem(rights: rt.Rights | None) -> str:
    """Why a source may not be used automatically (empty when it is cleared)."""
    return rt.cleared_problem(rights)


def room_left(open_today: int, per_day: int) -> int:
    """How many more Shorts may be proposed today."""
    return max(0, clamp_per_day(per_day) - open_today)


def choose(
    picks: Sequence[Pick], room: int, min_score: float, taken_videos: frozenset[int]
) -> list[Pick]:
    """The best ``room`` picks at or above ``min_score``, at most one per source video.

    One per video keeps a day's Shorts varied. Ties go to higher confidence, then to the
    shorter key, so the choice is reproducible.
    """
    chosen: list[Pick] = []
    used = set(taken_videos)
    for pick in sorted(picks, key=lambda p: (-p.score, -p.confidence, p.key)):
        if len(chosen) >= room:
            break
        if pick.score < min_score or pick.video_id in used:
            continue
        chosen.append(pick)
        used.add(pick.video_id)
    return chosen


def next_status(attempts: int, render_status: str) -> tuple[str, int]:
    """Status and attempts after looking at the render: success, still going, or failed."""
    if render_status == "succeeded":
        return READY, attempts
    if render_status == "failed":
        return (FAILED, attempts + 1) if attempts + 1 >= MAX_ATTEMPTS else (PROPOSED, attempts + 1)
    return PROPOSED, attempts
