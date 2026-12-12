"""Display formatting for the Analytics page (no I/O)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from iftyedits.core.analytics import Comparison, traffic_label
from iftyedits.storage.analytics import TrackedVideo
from iftyedits.ui.formatting import utc_short


def _dash(value: object) -> object:
    return "-" if value is None or value == "" else value


def video_rows(videos: Sequence[TrackedVideo]) -> list[dict[str, Any]]:
    """One table row per followed video. Unknown numbers show a dash, never zero."""
    rows: list[dict[str, Any]] = []
    for v in videos:
        window = f"{v.window_start} to {v.window_end}" if v.window_start else None
        percent = None if v.avg_view_percent is None else f"{v.avg_view_percent:.0f}%"
        rows.append(
            {
                "Video": v.title or v.project_title or v.video_id,
                "Views": _dash(v.views),
                "Likes": _dash(v.likes),
                "Comments": _dash(v.comments),
                "Avg watched": _dash(percent),
                "Watch minutes": _dash(None if v.watch_minutes is None else round(v.watch_minutes)),
                "Subscribers gained": _dash(v.subscribers_gained),
                "Window": _dash(window),
                "Visibility": _dash(v.privacy),
                "Refreshed (UTC)": utc_short(v.fetched_at) if v.fetched_at else "never",
                "Link": f"https://www.youtube.com/watch?v={v.video_id}",
            }
        )
    # one type per column keeps the table renderer happy
    return [{key: str(value) for key, value in row.items()} for row in rows]


def traffic_rows(video: TrackedVideo) -> list[dict[str, str]]:
    """Where one video's views came from, with each source's share."""
    total = sum(views for _, views in video.traffic)
    return [
        {
            "Source": traffic_label(source),
            "Views": f"{views:,}",
            "Share": f"{views / total:.0%}" if total else "-",
        }
        for source, views in video.traffic
    ]


def comparison_rows(comparison: Comparison) -> list[dict[str, str]]:
    """Table rows of one comparison."""
    return [
        {
            "Group": g.group,
            "Videos": str(g.videos),
            "Median views": "-" if g.median_views is None else f"{g.median_views:,.0f}",
            "Median watched": (
                "-" if g.median_view_percent is None else f"{g.median_view_percent:.0f}%"
            ),
            "Likes per 100 views": (
                "-" if g.likes_per_100_views is None else f"{g.likes_per_100_views:g}"
            ),
        }
        for g in comparison.groups
    ]


def audience_summary(videos: Sequence[TrackedVideo]) -> list[dict[str, str]]:
    """Measured totals per audience, read from each video's title wording.

    Only videos with a refreshed view count are counted; the rest are named, not zeroed.
    """
    from iftyedits.core.research import ENGLISH, URDU_HINDI, Found, audience

    groups: dict[str, list[TrackedVideo]] = {ENGLISH: [], URDU_HINDI: []}
    for v in videos:
        found = Found(v.video_id, v.title or v.project_title, "", "", "", 0)
        groups[audience(found)].append(v)
    rows = []
    for name, items in groups.items():
        counted = [v for v in items if v.views is not None]
        percents = sorted(v.avg_view_percent for v in counted if v.avg_view_percent is not None)
        mid = len(percents) // 2
        median = (
            None
            if not percents
            else percents[mid]
            if len(percents) % 2
            else (percents[mid - 1] + percents[mid]) / 2
        )
        rows.append(
            {
                "Audience (from title wording)": name,
                "Videos": str(len(items)),
                "Not yet refreshed": str(len(items) - len(counted)),
                "Total views": f"{sum(v.views or 0 for v in counted):,}",
                "Median watched": "-" if median is None else f"{median:.0f}%",
            }
        )
    return rows
