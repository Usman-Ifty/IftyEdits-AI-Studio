"""Rows of the 14-day growth experiment log."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from iftyedits.core.experiment import Entry
from iftyedits.storage.db import utc_now

_COLUMNS = (
    "id, upload_date, video_id, topic, hook_type, language, duration_s, shown_in_feed, views, "
    "viewed_percent, avg_view_seconds, avg_percent_viewed, traffic_sources, notes"
)


@dataclass(frozen=True, slots=True)
class Metrics:
    """Numbers read from YouTube Studio. ``None`` means not recorded."""

    shown_in_feed: int | None = None
    views: int | None = None
    viewed_percent: float | None = None
    avg_view_seconds: float | None = None
    avg_percent_viewed: float | None = None
    traffic_sources: str = ""
    notes: str = ""


class ExperimentRepository:
    """Reads and writes ``experiment_entries``."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def add(
        self,
        upload_date: str,
        video_id: str,
        *,
        topic: str = "",
        hook_type: str = "",
        language: str = "",
        duration_s: float | None = None,
    ) -> int:
        """Log a published Short. Logging the same video twice raises ``IntegrityError``."""
        now = utc_now()
        cursor = self.conn.execute(
            "INSERT INTO experiment_entries (upload_date, video_id, topic, hook_type, language, "
            "duration_s, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (upload_date, video_id.strip(), topic, hook_type, language, duration_s, now, now),
        )
        return int(cursor.lastrowid or 0)

    def record(self, entry_id: int, metrics: Metrics) -> None:
        """Save numbers copied from YouTube Studio."""
        self.conn.execute(
            "UPDATE experiment_entries SET shown_in_feed = ?, views = ?, viewed_percent = ?, "
            "avg_view_seconds = ?, avg_percent_viewed = ?, traffic_sources = ?, notes = ?, "
            "updated_at = ? WHERE id = ?",
            (
                metrics.shown_in_feed,
                metrics.views,
                metrics.viewed_percent,
                metrics.avg_view_seconds,
                metrics.avg_percent_viewed,
                metrics.traffic_sources,
                metrics.notes,
                utc_now(),
                entry_id,
            ),
        )

    def entries(self) -> list[Entry]:
        """Every logged Short, oldest first."""
        rows = self.conn.execute(
            f"SELECT {_COLUMNS} FROM experiment_entries ORDER BY upload_date, id"  # noqa: S608
        ).fetchall()
        return [Entry(**dict(zip(row.keys(), tuple(row), strict=True))) for row in rows]
