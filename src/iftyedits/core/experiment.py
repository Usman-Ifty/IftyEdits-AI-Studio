"""The 14-day growth experiment: its phases and a CSV export of what was recorded.

Pure data and formatting. Numbers are only what the owner copied from YouTube Studio, and an
empty cell means "not recorded", never zero.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

EXPERIMENT_DAYS = 14

PHASES: tuple[tuple[range, str, str], ...] = (
    (range(1, 3), "Diagnose", "Verify visibility and restrictions, record the baseline."),
    (range(3, 6), "Current workflow", "Publish one approved Short a day with today's editing."),
    (range(6, 9), "Opening hooks", "Test stronger opening hooks, keep everything else equal."),
    (
        range(9, 12),
        "Context and captions",
        "Test context-aware clip starts and caption placement.",
    ),
    (range(12, 15), "Repeat the best", "Repeat the approach that did best."),
)


@dataclass(frozen=True, slots=True)
class Entry:
    """One Short in the experiment."""

    id: int
    upload_date: str
    video_id: str
    topic: str
    hook_type: str
    language: str
    duration_s: float | None
    shown_in_feed: int | None
    views: int | None
    viewed_percent: float | None
    avg_view_seconds: float | None
    avg_percent_viewed: float | None
    traffic_sources: str
    notes: str


CSV_COLUMNS = (
    "day",
    "phase",
    "upload_date",
    "video_id",
    "topic",
    "hook_type",
    "language",
    "duration_s",
    "shown_in_feed",
    "views",
    "viewed_percent",
    "avg_view_seconds",
    "avg_percent_viewed",
    "traffic_sources",
    "notes",
)


def phase_for_day(day: int) -> tuple[str, str]:
    """``(name, instruction)`` for experiment day 1 to 14, else an "outside" placeholder."""
    for days, name, text in PHASES:
        if day in days:
            return name, text
    return "Outside the experiment", ""


def experiment_day(start: date, on: date) -> int:
    """Day number of ``on`` in an experiment that began on ``start`` (day 1)."""
    return (on - start).days + 1


def _cell(value: object) -> str:
    return "" if value is None else str(value)


def to_csv(entries: Sequence[Entry], start: date) -> str:
    """The recorded entries as CSV, oldest first, with the day and phase worked out."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for entry in sorted(entries, key=lambda e: (e.upload_date, e.id)):
        try:
            day = experiment_day(start, date.fromisoformat(entry.upload_date))
        except ValueError:
            day = 0
        writer.writerow(
            [
                day or "",
                phase_for_day(day)[0] if day else "",
                entry.upload_date,
                entry.video_id,
                entry.topic,
                entry.hook_type,
                entry.language,
                _cell(entry.duration_s),
                _cell(entry.shown_in_feed),
                _cell(entry.views),
                _cell(entry.viewed_percent),
                _cell(entry.avg_view_seconds),
                _cell(entry.avg_percent_viewed),
                entry.traffic_sources,
                entry.notes,
            ]
        )
    return out.getvalue()
