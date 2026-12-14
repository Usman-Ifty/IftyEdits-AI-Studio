"""Rows of the daily production queue and persisted app settings."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from iftyedits.storage.db import transaction, utc_now


@dataclass(frozen=True, slots=True)
class QueueItem:
    """One proposed Short."""

    id: int
    plan_date: str
    video_id: int
    candidate_key: str
    project_id: int | None
    render_id: int | None
    title: str
    score: float
    why: str
    status: str
    attempts: int
    error: str
    created_at: str
    decided_at: str | None


_COLUMNS = (
    "id, plan_date, video_id, candidate_key, project_id, render_id, title, score, why, status, "
    "attempts, error, created_at, decided_at"
)


def _item(row: sqlite3.Row) -> QueueItem:
    return QueueItem(**{k: row[k] for k in row.keys()})  # noqa: SIM118 - sqlite3.Row


class DailyRepository:
    """Queue rows. Never touches media or uploads."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def add(
        self,
        plan_date: str,
        video_id: int,
        key: str,
        title: str,
        score: float,
        why: str,
        project_id: int,
    ) -> QueueItem | None:
        """Add a proposal; None when this suggestion was proposed before."""
        now = utc_now()
        try:
            with transaction(self.conn):
                cur = self.conn.execute(
                    "INSERT INTO daily_queue (plan_date, video_id, candidate_key, project_id, "
                    "title, score, why, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (plan_date, video_id, key, project_id, title, score, why, now, now),
                )
        except sqlite3.IntegrityError:
            return None
        return self.get(int(cur.lastrowid or 0))

    def get(self, item_id: int) -> QueueItem | None:
        """One item by id."""
        row = self.conn.execute(
            f"SELECT {_COLUMNS} FROM daily_queue WHERE id = ?",  # noqa: S608
            (item_id,),
        ).fetchone()
        return _item(row) if row else None

    def on_date(self, plan_date: str) -> list[QueueItem]:
        """Items planned for one day, oldest first."""
        rows = self.conn.execute(
            f"SELECT {_COLUMNS} FROM daily_queue WHERE plan_date = ? ORDER BY id",  # noqa: S608
            (plan_date,),
        ).fetchall()
        return [_item(r) for r in rows]

    def recent(self, limit: int = 30) -> list[QueueItem]:
        """Newest first."""
        rows = self.conn.execute(
            f"SELECT {_COLUMNS} FROM daily_queue ORDER BY id DESC LIMIT ?",  # noqa: S608
            (limit,),
        ).fetchall()
        return [_item(r) for r in rows]

    def with_status(self, *statuses: str) -> list[QueueItem]:
        """Items in any of ``statuses``."""
        marks = ",".join("?" for _ in statuses)
        rows = self.conn.execute(
            f"SELECT {_COLUMNS} FROM daily_queue WHERE status IN ({marks}) ORDER BY id",  # noqa: S608
            statuses,
        ).fetchall()
        return [_item(r) for r in rows]

    def known(self, video_id: int, key: str) -> bool:
        """Was this suggestion ever proposed?"""
        return (
            self.conn.execute(
                "SELECT 1 FROM daily_queue WHERE video_id = ? AND candidate_key = ?",
                (video_id, key),
            ).fetchone()
            is not None
        )

    def attach_render(self, item_id: int, render_id: int) -> None:
        """Remember which export render serves the item."""
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE daily_queue SET render_id = ?, updated_at = ? WHERE id = ?",
                (render_id, utc_now(), item_id),
            )

    def update(self, item_id: int, status: str, attempts: int, error: str = "") -> None:
        """Set status, attempts and the last error."""
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE daily_queue SET status = ?, attempts = ?, error = ?, updated_at = ? "
                "WHERE id = ?",
                (status, attempts, error, utc_now(), item_id),
            )

    def decide(self, item_id: int, status: str) -> None:
        """Record the owner's approval or rejection."""
        now = utc_now()
        with transaction(self.conn):
            self.conn.execute(
                "UPDATE daily_queue SET status = ?, decided_at = ?, updated_at = ? WHERE id = ?",
                (status, now, now, item_id),
            )


class SettingsRepository:
    """Small persisted key/value settings edited from the Settings page."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def get(self, key: str, default: str = "") -> str:
        """The saved value, or ``default``."""
        row = self.conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def set(self, key: str, value: str) -> None:
        """Save a value."""
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO app_settings (key, value, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at",
                (key, value, utc_now()),
            )

    def all(self) -> dict[str, str]:
        """Every saved setting."""
        rows = self.conn.execute("SELECT key, value FROM app_settings").fetchall()
        return {r["key"]: r["value"] for r in rows}


class QualityRepository:
    """Saved audio and picture reviews, one of each kind per render."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def save(self, render_id: int, kind: str, ok: bool, result: dict[str, object]) -> None:
        """Keep (or replace) the review of one kind for a render."""
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO quality_reviews (render_id, kind, ok, result_json, created_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(render_id, kind) DO UPDATE SET "
                "ok = excluded.ok, result_json = excluded.result_json, "
                "created_at = excluded.created_at",
                (render_id, kind, int(ok), json.dumps(result), utc_now()),
            )

    def get(self, render_id: int, kind: str) -> dict[str, object] | None:
        """The saved review (with ``ok``), or None if it was never run."""
        row = self.conn.execute(
            "SELECT ok, result_json, created_at FROM quality_reviews "
            "WHERE render_id = ? AND kind = ?",
            (render_id, kind),
        ).fetchone()
        if row is None:
            return None
        data: dict[str, object] = json.loads(row["result_json"])
        data["ok"] = bool(row["ok"])
        data["reviewed_at"] = row["created_at"]
        return data

    def missing(self, render_id: int, kinds: tuple[str, ...] = ("audio", "picture")) -> list[str]:
        """Which required reviews have not been saved for this render."""
        return [k for k in kinds if self.get(render_id, k) is None]


@dataclass(frozen=True, slots=True)
class Event:
    """One persistent background message."""

    id: int
    source: str
    level: str
    message: str
    created_at: str


class EventRepository:
    """A small persistent log of background problems, shown on the pages."""

    KEEP = 200

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def add(self, source: str, level: str, message: str) -> None:
        """Record a message and trim the log."""
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO system_events (source, level, message, created_at) VALUES (?,?,?,?)",
                (source, level, message[:1000], utc_now()),
            )
            self.conn.execute(
                "DELETE FROM system_events WHERE id <= "
                "(SELECT id FROM system_events ORDER BY id DESC LIMIT 1 OFFSET ?)",
                (self.KEEP,),
            )

    def recent(self, limit: int = 20, source: str = "") -> list[Event]:
        """Newest first."""
        rows = self.conn.execute(
            "SELECT id, source, level, message, created_at FROM system_events "
            "WHERE ? = '' OR source = ? ORDER BY id DESC LIMIT ?",
            (source, source, limit),
        ).fetchall()
        return [Event(**{k: r[k] for k in r.keys()}) for r in rows]  # noqa: SIM118
