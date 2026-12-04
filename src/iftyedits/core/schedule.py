"""When scheduled Shorts go public. Pure functions only.

YouTube takes a schedule on a private video (``status.publishAt``) and makes it public at that
moment; a time in the past publishes at once, so a past or very close time is refused here.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo

STAMP = "%Y-%m-%dT%H:%M:%SZ"
APPROVAL_LEAD = timedelta(minutes=30)
"""How far ahead a time must be when the owner approves it (the upload happens first)."""
UPLOAD_LEAD = timedelta(minutes=5)
"""How far ahead it must still be when the worker starts sending the file."""
HORIZON = timedelta(days=180)
MAX_TIMES_A_DAY = 6


def format_utc(moment: datetime) -> str:
    """The stored and sent form of an aware time."""
    return moment.astimezone(UTC).strftime(STAMP)


def parse_utc(text: str) -> datetime | None:
    """The aware time of a stored stamp, or None when it is not one."""
    try:
        return datetime.strptime(text, STAMP).replace(tzinfo=UTC)
    except ValueError:
        return None


def problem(text: str, now: datetime, lead: timedelta = APPROVAL_LEAD) -> str:
    """Why this publish time cannot be used (empty when it can)."""
    moment = parse_utc(text)
    if moment is None:
        return "The publish time is not valid."
    if moment < now + lead:
        minutes = int(lead.total_seconds() // 60)
        return (
            f"The publish time must be at least {minutes} minutes from now, because YouTube "
            "publishes a past time at once. Choose a later time."
        )
    if moment > now + HORIZON:
        return f"Schedule at most {HORIZON.days} days ahead."
    return ""


def parse_times(text: str) -> tuple[time, ...]:
    """Times of day from "18:00, 21:30", sorted and without repeats."""
    found: set[time] = set()
    for part in text.replace("\n", ",").split(","):
        word = part.strip()
        if not word:
            continue
        try:
            found.add(datetime.strptime(word, "%H:%M").time())
        except ValueError as exc:
            raise ValueError(f"Write times like 18:00 or 21:30, not “{word}”.") from exc
    if not found:
        raise ValueError("Write at least one time of day, for example 18:00.")
    if len(found) > MAX_TIMES_A_DAY:
        raise ValueError(f"Use at most {MAX_TIMES_A_DAY} times a day.")
    return tuple(sorted(found))


def slots(
    first_day: date,
    times: Sequence[time],
    count: int,
    zone: tzinfo,
    now: datetime,
    taken: Collection[str] = (),
) -> tuple[datetime, ...]:
    """The next ``count`` free times from ``first_day``, skipping past and taken ones."""
    found: list[datetime] = []
    day = first_day
    last = (now + HORIZON).astimezone(zone).date()
    while times and len(found) < count and day <= last:
        for clock in times:
            moment = datetime.combine(day, clock, tzinfo=zone)
            if problem(format_utc(moment), now) or format_utc(moment) in taken:
                continue
            found.append(moment)
            if len(found) == count:
                break
        day += timedelta(days=1)
    return tuple(found)
