"""Tests for the SQLite store."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from iftyedits.core.clips import ClipCandidate, ClipScore
from iftyedits.storage.db import Database


def cand(start: float, total: float) -> ClipCandidate:
    return ClipCandidate(start, start + 10, "text", ClipScore({"hook": 1.0}, {"hook": "r"}, total))


def test_roundtrip_and_feedback(tmp_path: Path) -> None:
    db = Database(tmp_path / "db" / "x.sqlite")
    vid = db.add_video("abc", "t", 100.0)
    assert db.add_video("abc", "t", 100.0) == vid
    ids = db.save_candidates(vid, "default", [cand(0, 0.2), cand(20, 0.9)])
    rows = db.list_candidates(vid, "default")
    assert [r["total"] for r in rows] == [0.9, 0.2]
    db.set_feedback(ids[0], "accepted", 5)
    assert db.list_candidates(vid, "default")[1]["rating"] == 5
    with pytest.raises(KeyError):
        db.set_feedback(999, "rejected")
    with pytest.raises(sqlite3.IntegrityError):
        db.set_feedback(ids[0], "bogus")
    db.close()


def test_reopen_keeps_data(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite"
    Database(path).add_video("h", "t", 1.0)
    assert Database(path).add_video("h", "t", 1.0) == 1


def test_migrates_v1_database_and_stores_renders(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE videos (id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE,"
        " title TEXT NOT NULL, duration REAL NOT NULL, created_at TEXT NOT NULL DEFAULT"
        " CURRENT_TIMESTAMP);"
        "CREATE TABLE candidates (id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL,"
        " config_name TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL, text TEXT NOT NULL,"
        " total REAL NOT NULL, score_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',"
        " rating INTEGER);"
        "INSERT INTO videos (sha256, title, duration) VALUES ('h', 't', 1.0);"
        "INSERT INTO candidates (video_id, config_name, start, end, text, total, score_json)"
        " VALUES (1, 'c', 0, 5, 'x', 0.5, '{}');"
        "PRAGMA user_version = 1;"
    )
    conn.commit()
    conn.close()
    db = Database(path)
    assert db.get_candidate(1)["text"] == "x"
    db.update_bounds(1, 1.0, 6.0)
    assert (db.get_candidate(1)["start"], db.get_candidate(1)["end"]) == (1.0, 6.0)
    with pytest.raises(ValueError):
        db.update_bounds(1, 5.0, 5.0)
    db.add_render(1, "default", tmp_path / "o.mp4", True, {"duration": "pass"})
    assert db.list_renders(1)[0]["passed"] == 1


def test_v4_database_upgrades_to_v5_keeping_boundaries(tmp_path: Path) -> None:
    path = tmp_path / "v4.sqlite"
    db = Database(path)
    vid = db.add_video("h", "t", 9.0)
    (cid,) = db.save_candidates(vid, "c", [cand(3.0, 0.5)])
    db.close()
    raw = sqlite3.connect(path)
    raw.executescript(
        "ALTER TABLE candidates DROP COLUMN auto_start;"
        "ALTER TABLE candidates DROP COLUMN auto_end;"
        "DROP TABLE evaluations; ALTER TABLE renders DROP COLUMN seconds;"
        "PRAGMA user_version = 4;"
    )
    raw.commit()
    raw.close()
    upgraded = Database(path)
    row = upgraded.get_candidate(cid)
    assert (row["auto_start"], row["auto_end"]) == (3.0, 13.0)
    assert upgraded.get_evaluation(cid) is None
