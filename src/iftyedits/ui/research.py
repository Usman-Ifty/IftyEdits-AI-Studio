"""Display formatting for the What to Clip page (no I/O)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from iftyedits.core import research as rs

CHART_ROWS = 10


def _watch(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def creator_bars(creators: Sequence[rs.Creator]) -> dict[str, list[Any]]:
    """The leading channels and their views."""
    top = creators[:CHART_ROWS]
    return {"Creator": [c.channel for c in top], "Views": [c.views for c in top]}


def creator_rows(creators: Sequence[rs.Creator]) -> list[dict[str, Any]]:
    """One row per channel."""
    return [
        {
            "Creator": c.channel,
            "Videos": c.videos,
            "Views": c.views,
            "Creative Commons videos": c.reusable,
            "Most viewed": c.top_title,
            "Top video": _watch(c.top_video_id),
        }
        for c in creators
    ]


def video_rows(videos: Sequence[rs.Found], now: datetime) -> list[dict[str, Any]]:
    """Videos, fastest rising first."""
    ranked = sorted(videos, key=lambda v: -rs.views_per_day(v, now))
    return [
        {
            "Title": v.title,
            "Creator": v.channel,
            "Views per day": round(rs.views_per_day(v, now)),
            "Views": v.views,
            "Published": v.published_at[:10],
            "Licence": "Creative Commons" if v.license == rs.CREATIVE_COMMONS else "Standard",
            "Link": _watch(v.video_id),
        }
        for v in ranked
    ]


def topic_bars(topics: Sequence[rs.Topic]) -> dict[str, list[Any]]:
    """The most shared words."""
    top = topics[:CHART_ROWS]
    return {"Word": [t.word for t in top], "Videos": [t.videos for t in top]}


def audience_rows(videos: Sequence[rs.Found], now: datetime) -> list[dict[str, Any]]:
    """Per-video table with audience, freshness, relative speed and rights."""
    rel = rs.momentum(videos, now)
    rows = []
    for v in sorted(videos, key=lambda x: -rel.get(x.video_id, 0.0)):
        age = rs.age_days(v, now)
        speed = rel.get(v.video_id)
        rows.append(
            {
                "Title": v.title,
                "Audience (from wording)": rs.audience(v),
                "Age (days)": None if age is None else round(age, 1),
                "Speed vs typical result": None if speed is None else round(speed, 2),
                "Rights": rs.rights_label(v),
                "Link": _watch(v.video_id),
            }
        )
    return rows


def gap_rows(found: Sequence[rs.Gap]) -> list[dict[str, Any]]:
    """Content-gap table."""
    return [
        {
            "Topic word": g.word,
            "Videos": g.videos,
            "Channels covering it": g.channels,
            "Typical speed vs results": g.median_momentum,
        }
        for g in found
    ]
