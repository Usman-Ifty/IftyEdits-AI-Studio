"""The channel as a whole: whether YouTube is showing the Shorts, and when to upload.

Everything here is read from Google's reports; nothing is estimated or filled in. YouTube
publishes no "pushed" flag, no hour-by-hour viewer numbers and no "swiped away" figure through
its APIs, so the verdicts below are plain rules over the numbers that do exist, and each one
says what it rests on. Pure functions: no I/O.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from iftyedits.core.analytics import MIN_GROUP, traffic_label

REPORT_ZONE = "America/Los_Angeles"
"""YouTube Analytics counts days in Pacific time."""
RECOMMENDED_SOURCES = ("SHORTS", "SUBSCRIBER", "RELATED_VIDEO")
"""Views YouTube brought by showing the video: the Shorts feed, home and suggested videos."""
FEED_SOURCE = "SHORTS"
PERIOD_DAYS = 7
MIN_VIEWS = 20
"""Fewer views than this in a period and no verdict is given about their sources."""
PUSHED_SHARE = 0.5
SOME_SHARE = 0.15
EARLY_DAYS = 2
"""A video's early views: its publish day and the day after, so old and new videos compare."""
SLOT_HOURS = 4
MAX_UPLOADS = 50
MAX_DEEP_UPLOADS = 25
"""Newest uploads that get their own daily and source reports (two requests each)."""
EVENING_HOUR = 19
COUNTRIES = {
    "AE": ("United Arab Emirates", "Asia/Dubai"),
    "AU": ("Australia", "Australia/Sydney"),
    "BD": ("Bangladesh", "Asia/Dhaka"),
    "BR": ("Brazil", "America/Sao_Paulo"),
    "CA": ("Canada", "America/Toronto"),
    "DE": ("Germany", "Europe/Berlin"),
    "EG": ("Egypt", "Africa/Cairo"),
    "FR": ("France", "Europe/Paris"),
    "GB": ("United Kingdom", "Europe/London"),
    "ID": ("Indonesia", "Asia/Jakarta"),
    "IN": ("India", "Asia/Kolkata"),
    "MX": ("Mexico", "America/Mexico_City"),
    "NG": ("Nigeria", "Africa/Lagos"),
    "NP": ("Nepal", "Asia/Kathmandu"),
    "PH": ("Philippines", "Asia/Manila"),
    "PK": ("Pakistan", "Asia/Karachi"),
    "SA": ("Saudi Arabia", "Asia/Riyadh"),
    "TR": ("Turkey", "Europe/Istanbul"),
    "US": ("United States (New York time)", "America/New_York"),
    "VN": ("Vietnam", "Asia/Ho_Chi_Minh"),
}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass(frozen=True, slots=True)
class Day:
    """One day of the whole channel."""

    day: str
    views: int
    engaged_views: int
    watch_minutes: float
    subscribers_gained: int
    feed_views: int = 0
    recommended_views: int = 0


@dataclass(frozen=True, slots=True)
class Upload:
    """One of the channel's videos."""

    video_id: str
    title: str
    published_at: str
    privacy: str
    views: int | None
    early_views: int | None = None
    """Views on the publish day and the next one; None until both are reported."""
    sources: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, slots=True)
class ChannelReport:
    """What one refresh of the channel learned."""

    channel_id: str
    channel_title: str
    window_start: str
    window_end: str
    days: tuple[Day, ...] = ()
    sources: tuple[tuple[str, int], ...] = ()
    audience: tuple[tuple[str, int], ...] = ()
    """Views by subscribed status."""
    countries: tuple[tuple[str, int], ...] = ()
    search_terms: tuple[tuple[str, int], ...] = ()
    uploads: tuple[Upload, ...] = ()
    detailed: bool = False
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ChannelReport:
        """Rebuild from :meth:`to_dict` output. Raises ``KeyError``/``TypeError``/``ValueError``."""

        def pairs(name: str) -> tuple[tuple[str, int], ...]:
            return tuple((str(a), int(b)) for a, b in data.get(name, ()))

        uploads = tuple(
            Upload(**{**u, "sources": tuple((str(a), int(b)) for a, b in u.get("sources", ()))})
            for u in data.get("uploads", ())
        )
        return cls(
            channel_id=str(data["channel_id"]),
            channel_title=str(data["channel_title"]),
            window_start=str(data["window_start"]),
            window_end=str(data["window_end"]),
            days=tuple(Day(**d) for d in data.get("days", ())),
            sources=pairs("sources"),
            audience=pairs("audience"),
            countries=pairs("countries"),
            search_terms=pairs("search_terms"),
            uploads=uploads,
            detailed=bool(data.get("detailed")),
            notes=tuple(str(n) for n in data.get("notes", ())),
        )


def table(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The rows of a ``reports.query`` reply as column-name dicts; bad rows are skipped."""
    headers, rows = payload.get("columnHeaders"), payload.get("rows")
    if not isinstance(headers, list) or not isinstance(rows, list):
        return []
    names = [str(h.get("name", "")) if isinstance(h, dict) else "" for h in headers]
    return [
        dict(zip(names, row, strict=True))
        for row in rows
        if isinstance(row, list) and len(row) == len(names)
    ]


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return max(0, int(value))


def counts(payload: Mapping[str, Any], dimension: str) -> tuple[tuple[str, int], ...]:
    """``(name, views)`` by one dimension, most views first."""
    found: dict[str, int] = {}
    for row in table(payload):
        name = row.get(dimension)
        if isinstance(name, str) and name:
            found[name] = found.get(name, 0) + _int(row.get("views"))
    return tuple(sorted(found.items(), key=lambda item: (-item[1], item[0])))


def daily(totals: Mapping[str, Any], by_source: Mapping[str, Any]) -> tuple[Day, ...]:
    """One :class:`Day` per reported day, oldest first."""
    feed: dict[str, int] = {}
    recommended: dict[str, int] = {}
    for row in table(by_source):
        day, source = str(row.get("day", "")), str(row.get("insightTrafficSourceType", ""))
        if source == FEED_SOURCE:
            feed[day] = feed.get(day, 0) + _int(row.get("views"))
        if source in RECOMMENDED_SOURCES:
            recommended[day] = recommended.get(day, 0) + _int(row.get("views"))
    found = []
    for row in table(totals):
        day = str(row.get("day", ""))
        if not day:
            continue
        minutes = row.get("estimatedMinutesWatched")
        found.append(
            Day(
                day,
                _int(row.get("views")),
                _int(row.get("engagedViews")),
                float(minutes) if isinstance(minutes, int | float) else 0.0,
                _int(row.get("subscribersGained")),
                feed.get(day, 0),
                recommended.get(day, 0),
            )
        )
    return tuple(sorted(found, key=lambda d: d.day))


def publish_day(published_at: str) -> date | None:
    """The report day a video was published on."""
    moment = parse_time(published_at)
    return None if moment is None else moment.astimezone(ZoneInfo(REPORT_ZONE)).date()


def parse_time(text: str) -> datetime | None:
    """A time as YouTube writes it, with its zone; None when unreadable."""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def early_views(published_at: str, by_day: Mapping[str, Any], last_day: str) -> int | None:
    """Views on the publish day and the next. None when the reports do not reach that far."""
    first = publish_day(published_at)
    if first is None or not last_day:
        return None
    wanted = [(first + timedelta(days=n)).isoformat() for n in range(EARLY_DAYS)]
    if wanted[-1] > last_day:
        return None
    return sum(_int(r.get("views")) for r in table(by_day) if r.get("day") in wanted)


@dataclass(frozen=True, slots=True)
class Reach:
    """Whether YouTube is showing the Shorts to people, and what that rests on."""

    level: str
    """``"pushed"``, ``"some"``, ``"low"`` or ``"unknown"``."""
    headline: str
    facts: tuple[str, ...] = ()


def reach(report: ChannelReport) -> Reach:
    """The verdict over the last :data:`PERIOD_DAYS` reported days, compared with those before."""
    if not report.days:
        return Reach("unknown", "YouTube has sent no daily numbers yet.")
    recent, before = report.days[-PERIOD_DAYS:], report.days[-2 * PERIOD_DAYS : -PERIOD_DAYS]
    views = sum(d.views for d in recent)
    shown = sum(d.recommended_views for d in recent)
    feed = sum(d.feed_views for d in recent)
    span = f"{recent[0].day} to {recent[-1].day}"
    facts = [f"{views:,} views from {span}, the latest days YouTube has reported."]
    if len(before) == PERIOD_DAYS:
        old = sum(d.views for d in before)
        old_feed = sum(d.feed_views for d in before)
        facts.append(
            f"The {PERIOD_DAYS} days before had {old:,} views, {old_feed:,} from the Shorts "
            f"feed; now {views:,} and {feed:,}."
        )
    if views < MIN_VIEWS:
        return Reach(
            "low",
            "YouTube is hardly showing your videos right now: too few views to split by source.",
            tuple(facts),
        )
    share = shown / views
    facts.append(
        f"{shown:,} of them ({share:.0%}) came because YouTube showed the video: "
        f"{feed:,} from the Shorts feed, the rest from home and suggested videos."
    )
    if share >= PUSHED_SHARE:
        return Reach(
            "pushed", "Yes: most views come from YouTube showing your videos.", tuple(facts)
        )
    if share >= SOME_SHARE:
        return Reach(
            "some", "Partly: some views come from YouTube showing your videos.", tuple(facts)
        )
    return Reach("low", "No: few views come from YouTube showing your videos.", tuple(facts))


def video_reach(upload: Upload) -> str:
    """One video's own verdict, from where its views came."""
    total = sum(views for _, views in upload.sources)
    if total < MIN_VIEWS:
        return "Too few views to tell"
    shown = sum(views for source, views in upload.sources if source in RECOMMENDED_SOURCES)
    share = shown / total
    if share >= PUSHED_SHARE:
        return f"Shown by YouTube ({share:.0%})"
    if share >= SOME_SHARE:
        return f"Partly shown ({share:.0%})"
    top = traffic_label(upload.sources[0][0])
    return f"Barely shown ({share:.0%}; most from {top})"


@dataclass(frozen=True, slots=True)
class Slot:
    """Uploads made in one part of the day or on one weekday."""

    name: str
    videos: int
    median_early_views: float


@dataclass(frozen=True, slots=True)
class UploadTiming:
    """What the channel's own uploads say about when to upload."""

    hours: tuple[Slot, ...]
    weekdays: tuple[Slot, ...]
    measured: int
    """Videos with early views to learn from."""
    best_hours: str
    """The best part of the day, or empty when the evidence is too thin."""
    best_weekday: str
    advice: str


def _slot_name(hour: int) -> str:
    start = hour // SLOT_HOURS * SLOT_HOURS
    return f"{start:02d}:00-{(start + SLOT_HOURS) % 24:02d}:00"


def _slots(groups: Mapping[str, list[int]], order: Sequence[str]) -> tuple[Slot, ...]:
    return tuple(
        Slot(name, len(groups[name]), float(statistics.median(groups[name])))
        for name in order
        if name in groups
    )


def _best(slots: Sequence[Slot]) -> str:
    large = [s for s in slots if s.videos >= MIN_GROUP]
    if len(large) < 2:
        return ""
    first, second = sorted(large, key=lambda s: -s.median_early_views)[:2]
    return first.name if first.median_early_views > second.median_early_views else ""


def upload_timing(uploads: Sequence[Upload], zone: tzinfo) -> UploadTiming:
    """Early views grouped by the local time and weekday of publishing.

    A best time is named only when at least two groups hold :data:`MIN_GROUP` videos each.
    """
    hours: dict[str, list[int]] = {}
    days: dict[str, list[int]] = {}
    measured = 0
    for upload in uploads:
        moment = parse_time(upload.published_at)
        if moment is None or upload.early_views is None or upload.privacy != "public":
            continue
        local = moment.astimezone(zone)
        hours.setdefault(_slot_name(local.hour), []).append(upload.early_views)
        days.setdefault(WEEKDAYS[local.weekday()], []).append(upload.early_views)
        measured += 1
    by_hour = _slots(hours, [_slot_name(h) for h in range(0, 24, SLOT_HOURS)])
    by_day = _slots(days, WEEKDAYS)
    best_hours, best_day = _best(by_hour), _best(by_day)
    if best_hours:
        advice = (
            f"Your uploads between {best_hours} had the most early views. This is a pattern in "
            "your own videos, not proof that the time caused it: topic and quality matter more."
        )
    else:
        advice = (
            f"Not enough data to name a best time. {measured} public video(s) can be measured; "
            f"at least two parts of the day need {MIN_GROUP} each. Try the times below, "
            "keep rotating them, and refresh in a few weeks."
        )
    return UploadTiming(by_hour, by_day, measured, best_hours, best_day, advice)


@dataclass(frozen=True, slots=True)
class TrialTime:
    """A time worth trying, worked out from where the viewers are. Not a measured result."""

    country: str
    views: int
    local_time: str


def trial_times(
    countries: Sequence[tuple[str, int]], zone: tzinfo, today: date, count: int = 3
) -> tuple[TrialTime, ...]:
    """The owner's local time at 19:00 in each of the countries with the most views."""
    found: list[TrialTime] = []
    for code, views in countries:
        known = COUNTRIES.get(code)
        if known is None:
            continue
        name, place = known
        evening = datetime(today.year, today.month, today.day, EVENING_HOUR, tzinfo=ZoneInfo(place))
        found.append(TrialTime(name, views, f"{evening.astimezone(zone):%H:%M}"))
        if len(found) == count:
            break
    return tuple(found)
