"""Rules of the daily queue: what may be proposed, how many a day, and when to give up.

Pure functions. The queue only prepares Shorts for the owner. It never uploads, schedules or
publishes: approving an item here means "worth sending to the Upload page", where the upload
itself still needs the quality ticks and the owner's confirmation.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from iftyedits.core import clock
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


def rights_problem(rights: rt.Rights | None, today: date | None = None) -> str:
    """Why a source may not be used automatically (empty when it is cleared)."""
    return rt.cleared_problem(rights, today)


def local_today(now: datetime, tz_name: str) -> date:
    """The calendar date of ``now`` in the owner's time zone (UTC if the name is unusable)."""
    return clock.local_today(now, tz_name)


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


CANCELLED_NOTE = "The export was cancelled. Press Retry to render it again."


def next_status(attempts: int, render_status: str) -> tuple[str, int]:
    """Status and attempts after looking at the render.

    Success makes the item ready; queued or running changes nothing; a failure retries until
    ``MAX_ATTEMPTS``. A cancelled render was stopped on purpose, so it is not retried behind the
    owner's back: the item fails at once with a note, and Retry starts over. An unknown render
    state also fails the item instead of leaving it waiting for something that cannot happen.
    """
    if render_status == "succeeded":
        return READY, attempts
    if render_status in ("queued", "running"):
        return PROPOSED, attempts
    if render_status == "failed":
        return (FAILED, attempts + 1) if attempts + 1 >= MAX_ATTEMPTS else (PROPOSED, attempts + 1)
    return FAILED, attempts


MIN_PER_CATEGORY = 3
"""Videos with real view counts a category needs before its results move any ranking."""
MAX_BOOST = 8.0
"""The most points a category's own results can add or remove."""


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return float(ordered[mid]) if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def performance_boost(results: Sequence[tuple[str, float]]) -> dict[str, float]:
    """Score adjustment per clip category from how your own published Shorts performed.

    ``results`` holds ``(category, views per day)`` for videos whose views were actually read
    (see :func:`views_per_day`, which removes the advantage of simply being older). A
    category needs ``MIN_PER_CATEGORY`` of them and so does the rest of your Shorts it is
    compared with: a better median earns up to ``MAX_BOOST`` points, a worse one loses as many.
    Small samples move nothing, so one lucky video cannot steer the queue.
    """
    groups: dict[str, list[float]] = {}
    for category, count in results:
        groups.setdefault(category, []).append(count)
    boost: dict[str, float] = {}
    for category, own in groups.items():
        rest = [count for name, count in results if name != category]
        if len(own) < MIN_PER_CATEGORY or len(rest) < MIN_PER_CATEGORY:
            continue
        baseline = _median(rest)
        if baseline <= 0:
            continue
        ratio = _median(own) / baseline
        boost[category] = round(max(-MAX_BOOST, min(MAX_BOOST, (ratio - 1.0) * MAX_BOOST)), 2)
    return boost


MIN_AGE_DAYS = 2.0
"""A Short must be this old before its views say anything about the clip type."""


def views_per_day(views: int, published_at: str, as_of: datetime) -> float | None:
    """Average views per day since publishing, or None if the date is unusable or too recent.

    Lifetime views grow with age, so older Shorts would always look better. Comparing per-day
    rates removes that bias; Shorts younger than ``MIN_AGE_DAYS`` are left out because their
    first hours say little.
    """
    try:
        published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    age = (as_of - published).total_seconds() / 86400
    return None if age < MIN_AGE_DAYS else views / age
