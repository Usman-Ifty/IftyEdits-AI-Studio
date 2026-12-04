"""Display formatting for the reach and upload-time views (no I/O)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from iftyedits.core import reach as rc
from iftyedits.core.analytics import traffic_label
from iftyedits.ui.formatting import utc_short

AUDIENCE = {"SUBSCRIBED": "Your subscribers", "UNSUBSCRIBED": "Not subscribed"}
Series = dict[str, list[Any]]


def fetched_line(fetched_at: str, report: rc.ChannelReport) -> str:
    """When and for whom the numbers were read, and how far they reach."""
    latest = f" Latest day reported: {report.days[-1].day}." if report.days else ""
    late = " YouTube reports run a few days late." if report.days else ""
    return f"{report.channel_title}, read {utc_short(fetched_at)} UTC.{latest}{late}"


def totals(report: rc.ChannelReport) -> list[tuple[str, str]]:
    """Headline numbers of the whole window."""
    days = report.days
    return [
        ("Views", f"{sum(d.views for d in days):,}"),
        ("Engaged views", f"{sum(d.engaged_views for d in days):,}"),
        ("Watch hours", f"{sum(d.watch_minutes for d in days) / 60:,.1f}"),
        ("Subscribers gained", f"{sum(d.subscribers_gained for d in days):,}"),
    ]


def view_series(report: rc.ChannelReport) -> Series:
    """All views and Shorts feed views by day."""
    return {
        "Day": [d.day for d in report.days],
        "All views": [d.views for d in report.days],
        "From the Shorts feed": [d.feed_views for d in report.days],
    }


def watch_series(report: rc.ChannelReport) -> Series:
    """Watch hours by day."""
    return {
        "Day": [d.day for d in report.days],
        "Watch hours": [round(d.watch_minutes / 60, 2) for d in report.days],
    }


def subscriber_series(report: rc.ChannelReport) -> Series:
    """Subscribers gained by day."""
    return {
        "Day": [d.day for d in report.days],
        "Subscribers gained": [d.subscribers_gained for d in report.days],
    }


def day_rows(report: rc.ChannelReport) -> list[dict[str, Any]]:
    """The daily numbers, newest first."""
    return [
        {
            "Day": d.day,
            "Views": d.views,
            "Engaged views": d.engaged_views,
            "From the Shorts feed": d.feed_views,
            "Watch hours": round(d.watch_minutes / 60, 2),
            "Subscribers gained": d.subscribers_gained,
        }
        for d in reversed(report.days)
    ]


def _bars(rows: Sequence[tuple[str, int]]) -> Series:
    return {"Name": [name for name, _ in rows], "Views": [views for _, views in rows]}


def source_bars(report: rc.ChannelReport) -> Series:
    """Views by traffic source, with plain names."""
    return _bars([(traffic_label(source), views) for source, views in report.sources])


def audience_bars(report: rc.ChannelReport) -> Series:
    """Views by subscribers and by everyone else."""
    return _bars([(AUDIENCE.get(name, name), views) for name, views in report.audience])


def country_bars(report: rc.ChannelReport) -> Series:
    """Views by country."""
    return _bars(
        [(rc.COUNTRIES.get(code, (code, ""))[0], views) for code, views in report.countries]
    )


def search_rows(report: rc.ChannelReport) -> list[dict[str, Any]]:
    """What people typed into YouTube search before watching this channel."""
    return [{"Searched words": words, "Views": views} for words, views in report.search_terms]


def upload_rows(report: rc.ChannelReport) -> list[dict[str, str]]:
    """One row per video. Unknown numbers show a dash, never zero."""
    rows = []
    for index, upload in enumerate(report.uploads):
        checked = report.detailed and index < rc.MAX_DEEP_UPLOADS
        rows.append(
            {
                "Video": upload.title or upload.video_id,
                "Published (UTC)": utc_short(upload.published_at),
                "Visibility": upload.privacy,
                "Views": "-" if upload.views is None else f"{upload.views:,}",
                "Early views": "-" if upload.early_views is None else f"{upload.early_views:,}",
                "Reach": rc.video_reach(upload) if checked else "-",
                "Link": f"https://www.youtube.com/watch?v={upload.video_id}",
            }
        )
    return rows


def slot_bars(slots: Sequence[rc.Slot]) -> Series:
    """Median early views per group, with the number of videos in its name."""
    return {
        "Group": [f"{s.name} (n={s.videos})" for s in slots],
        "Median early views": [s.median_early_views for s in slots],
    }


def trial_rows(times: Sequence[rc.TrialTime]) -> list[dict[str, str]]:
    """Times worth trying and why."""
    return [
        {
            "Upload at (your time)": t.local_time,
            f"It is {rc.EVENING_HOUR}:00 in": t.country,
            "Your views from there": f"{t.views:,}",
        }
        for t in times
    ]
