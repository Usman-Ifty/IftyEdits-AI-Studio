"""The owner's calendar day. One place decides what "today" means (``IFTYEDITS_TIMEZONE``).

A name that is not a known time zone never stops the app: the day falls back to UTC and
``timezone_problem`` says so in plain words so pages can show it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _load(name: str) -> tzinfo | None:
    try:
        return ZoneInfo(name.strip() or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def zone(name: str) -> tzinfo:
    """The named zone, or UTC when the name is unusable."""
    return _load(name) or UTC


def timezone_problem(name: str) -> str:
    """Empty when ``name`` is a real zone, otherwise what happens instead."""
    if _load(name) is not None:
        return ""
    return (
        f"The time zone “{name}” is not known, so days are counted in UTC instead. "
        "Use a name like Asia/Karachi in Settings (IFTYEDITS_TIMEZONE)."
    )


def local_today(now: datetime, name: str) -> date:
    """The calendar date of ``now`` in the owner's zone."""
    return now.astimezone(zone(name)).date()


def day_start_utc(now: datetime, name: str) -> datetime:
    """Local midnight of ``now``'s day, as a UTC moment (counts "since today began")."""
    tz = zone(name)
    local_midnight = datetime.combine(now.astimezone(tz).date(), time.min, tzinfo=tz)
    return local_midnight.astimezone(UTC)
