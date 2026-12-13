"""SQLite persistence for videos, clip candidates and user feedback."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import cast

from iftyedits.core.clips import ClipCandidate

SCHEMA_VERSION = 5
_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
    duration REAL NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos(id),
    config_name TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL, text TEXT NOT NULL,
    total REAL NOT NULL, score_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','accepted','rejected')),
    rating INTEGER CHECK (rating BETWEEN 1 AND 5));
"""
_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS renders (
    id INTEGER PRIMARY KEY, candidate_id INTEGER NOT NULL REFERENCES candidates(id),
    preset TEXT NOT NULL, path TEXT NOT NULL, passed INTEGER NOT NULL,
    report_json TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""
_SCHEMA_V3 = "ALTER TABLE videos ADD COLUMN original_path TEXT;"
_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos(id),
    config_name TEXT NOT NULL, seconds REAL NOT NULL, candidate_count INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""
_SCHEMA_V5 = """
ALTER TABLE renders ADD COLUMN seconds REAL;
ALTER TABLE candidates ADD COLUMN auto_start REAL;
ALTER TABLE candidates ADD COLUMN auto_end REAL;
UPDATE candidates SET auto_start = start, auto_end = end;
CREATE TABLE IF NOT EXISTS evaluations (
    candidate_id INTEGER PRIMARY KEY REFERENCES candidates(id),
    ref_start REAL, ref_end REAL, caption_reference TEXT,
    framing_rating INTEGER CHECK (framing_rating BETWEEN 1 AND 5),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""
_MIGRATIONS = {1: _SCHEMA_V1, 2: _SCHEMA_V2, 3: _SCHEMA_V3, 4: _SCHEMA_V4, 5: _SCHEMA_V5}


class Database:
    """Thin wrapper owning one SQLite connection."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"Database schema {version} is newer than supported")
        for target in range(version + 1, SCHEMA_VERSION + 1):
            with self._conn:
                self._conn.executescript(_MIGRATIONS[target])
                self._conn.execute(f"PRAGMA user_version = {target}")

    def close(self) -> None:
        """Close the connection."""
        self._conn.close()

    def add_video(
        self, sha256: str, title: str, duration: float, original_path: Path | None = None
    ) -> int:
        """Insert a video (idempotent on hash) and return its id."""
        with self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO videos (sha256, title, duration, original_path)"
                " VALUES (?, ?, ?, ?)",
                (sha256, title, duration, str(original_path) if original_path else None),
            )
        row = self._conn.execute("SELECT id FROM videos WHERE sha256 = ?", (sha256,)).fetchone()
        return int(row["id"])

    def save_candidates(
        self, video_id: int, config_name: str, candidates: list[ClipCandidate]
    ) -> list[int]:
        """Store candidates for one configuration and return their ids."""
        ids: list[int] = []
        with self._conn:
            for c in candidates:
                payload = json.dumps({"dimensions": c.score.dimensions, "reasons": c.score.reasons})
                cur = self._conn.execute(
                    "INSERT INTO candidates (video_id, config_name, start, end, text, total,"
                    " score_json, auto_start, auto_end) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        video_id,
                        config_name,
                        c.start,
                        c.end,
                        c.text,
                        c.score.total,
                        payload,
                        c.start,
                        c.end,
                    ),
                )
                ids.append(int(cur.lastrowid or 0))
        return ids

    def set_feedback(self, candidate_id: int, status: str, rating: int | None = None) -> None:
        """Record accept/reject and an optional 1-5 rating for a candidate."""
        with self._conn:
            cur = self._conn.execute(
                "UPDATE candidates SET status = ?, rating = ? WHERE id = ?",
                (status, rating, candidate_id),
            )
        if cur.rowcount == 0:
            raise KeyError(f"No candidate {candidate_id}")

    def list_candidates(self, video_id: int, config_name: str) -> list[sqlite3.Row]:
        """Candidates for a video and configuration, best first."""
        return self._conn.execute(
            "SELECT * FROM candidates WHERE video_id = ? AND config_name = ?"
            " ORDER BY total DESC, start",
            (video_id, config_name),
        ).fetchall()

    def get_candidate(self, candidate_id: int) -> sqlite3.Row:
        """Return one candidate row or raise KeyError."""
        row = self._conn.execute(
            "SELECT * FROM candidates WHERE id = ?", (candidate_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"No candidate {candidate_id}")
        return cast(sqlite3.Row, row)

    def update_bounds(self, candidate_id: int, start: float, end: float) -> None:
        """Store a user-edited start/end for a candidate."""
        if end <= start:
            raise ValueError("end must be after start")
        with self._conn:
            cur = self._conn.execute(
                "UPDATE candidates SET start = ?, end = ? WHERE id = ?", (start, end, candidate_id)
            )
        if cur.rowcount == 0:
            raise KeyError(f"No candidate {candidate_id}")

    def add_render(
        self,
        candidate_id: int,
        preset: str,
        path: Path,
        passed: bool,
        report: dict[str, str],
        seconds: float | None = None,
    ) -> int:
        """Record a render and its quality report."""
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO renders (candidate_id, preset, path, passed, report_json, seconds)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (candidate_id, preset, str(path), int(passed), json.dumps(report), seconds),
            )
        return int(cur.lastrowid or 0)

    def list_renders(self, candidate_id: int) -> list[sqlite3.Row]:
        """Renders of a candidate, newest first."""
        return self._conn.execute(
            "SELECT * FROM renders WHERE candidate_id = ? ORDER BY id DESC", (candidate_id,)
        ).fetchall()

    def video_for_candidate(self, candidate_id: int) -> sqlite3.Row:
        """The video row a candidate belongs to."""
        row: sqlite3.Row | None = self._conn.execute(
            "SELECT v.* FROM videos v JOIN candidates c ON c.video_id = v.id WHERE c.id = ?",
            (candidate_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"No candidate {candidate_id}")
        return row

    def list_videos(self) -> list[sqlite3.Row]:
        """All imported videos, newest first."""
        return self._conn.execute("SELECT * FROM videos ORDER BY id DESC").fetchall()

    def add_run(self, video_id: int, config_name: str, seconds: float, count: int) -> None:
        """Record how long an analysis configuration took and how many candidates it made."""
        with self._conn:
            self._conn.execute(
                "INSERT INTO runs (video_id, config_name, seconds, candidate_count)"
                " VALUES (?, ?, ?, ?)",
                (video_id, config_name, seconds, count),
            )

    def latest_run_seconds(self, video_id: int, config_name: str) -> float | None:
        """Processing time of the latest analysis for a configuration, if recorded."""
        row = self._conn.execute(
            "SELECT seconds FROM runs WHERE video_id = ? AND config_name = ? ORDER BY id DESC",
            (video_id, config_name),
        ).fetchone()
        return float(row["seconds"]) if row else None

    def config_names(self, video_id: int) -> list[str]:
        """Configurations that have candidates for a video."""
        rows = self._conn.execute(
            "SELECT DISTINCT config_name FROM candidates WHERE video_id = ? ORDER BY config_name",
            (video_id,),
        ).fetchall()
        return [str(r["config_name"]) for r in rows]

    def save_evaluation(
        self,
        candidate_id: int,
        ref_start: float | None = None,
        ref_end: float | None = None,
        caption_reference: str | None = None,
        framing_rating: int | None = None,
    ) -> None:
        """Store (or update) the user's reference boundaries, caption text and framing rating.

        Only fields passed as non-None change; others keep their stored value.
        """
        if (ref_start is None) != (ref_end is None):
            raise ValueError("Give both reference start and end, or neither")
        if ref_start is not None and ref_end is not None and ref_end <= ref_start:
            raise ValueError("Reference end must be after start")
        self.get_candidate(candidate_id)
        with self._conn:
            self._conn.execute(
                "INSERT INTO evaluations (candidate_id, ref_start, ref_end, caption_reference,"
                " framing_rating) VALUES (?, ?, ?, ?, ?) ON CONFLICT(candidate_id) DO UPDATE SET"
                " ref_start = COALESCE(excluded.ref_start, ref_start),"
                " ref_end = COALESCE(excluded.ref_end, ref_end),"
                " caption_reference = COALESCE(excluded.caption_reference, caption_reference),"
                " framing_rating = COALESCE(excluded.framing_rating, framing_rating),"
                " updated_at = CURRENT_TIMESTAMP",
                (candidate_id, ref_start, ref_end, caption_reference, framing_rating),
            )

    def get_evaluation(self, candidate_id: int) -> sqlite3.Row | None:
        """The stored evaluation of a candidate, if any."""
        row: sqlite3.Row | None = self._conn.execute(
            "SELECT * FROM evaluations WHERE candidate_id = ?", (candidate_id,)
        ).fetchone()
        return row

    def latest_render_seconds(self, candidate_id: int) -> float | None:
        """Render time of the newest render with a recorded duration."""
        row = self._conn.execute(
            "SELECT seconds FROM renders WHERE candidate_id = ? AND seconds IS NOT NULL"
            " ORDER BY id DESC",
            (candidate_id,),
        ).fetchone()
        return float(row["seconds"]) if row else None
