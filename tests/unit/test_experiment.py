"""The experiment log keeps only what was recorded and exports it faithfully."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date

import pytest

from iftyedits.core import experiment as ex
from iftyedits.storage.experiment import ExperimentRepository, Metrics


def test_each_day_belongs_to_one_phase() -> None:
    names = [ex.phase_for_day(d)[0] for d in range(1, 15)]
    assert names[0] == names[1] == "Diagnose"
    assert names[2] == "Current workflow" and names[5] == "Opening hooks"
    assert names[8] == "Context and captions" and names[13] == "Repeat the best"
    assert ex.phase_for_day(15)[0] == "Outside the experiment"


def test_unrecorded_numbers_stay_empty_not_zero(db_conn: sqlite3.Connection) -> None:
    repo = ExperimentRepository(db_conn)
    repo.add("2026-12-10", "VID1", topic="gta", hook_type="question", language="en", duration_s=24)
    [entry] = repo.entries()
    assert entry.views is None and entry.shown_in_feed is None
    rows = list(csv.reader(io.StringIO(ex.to_csv([entry], date(2026, 12, 8)))))
    assert rows[0] == list(ex.CSV_COLUMNS)
    row = dict(zip(rows[0], rows[1], strict=True))
    assert row["views"] == "" and row["day"] == "3" and row["phase"] == "Current workflow"


def test_recorded_numbers_round_trip_through_csv(db_conn: sqlite3.Connection) -> None:
    repo = ExperimentRepository(db_conn)
    entry_id = repo.add("2026-12-09", "VID2")
    repo.record(entry_id, Metrics(views=0, shown_in_feed=12, avg_percent_viewed=41.5, notes="a, b"))
    [entry] = repo.entries()
    assert entry.views == 0  # a recorded zero stays zero
    rows = list(csv.reader(io.StringIO(ex.to_csv([entry], date(2026, 12, 8)))))
    row = dict(zip(rows[0], rows[1], strict=True))
    assert row["views"] == "0" and row["shown_in_feed"] == "12" and row["notes"] == "a, b"


def test_a_video_cannot_be_logged_twice(db_conn: sqlite3.Connection) -> None:
    repo = ExperimentRepository(db_conn)
    repo.add("2026-12-09", "VID3")
    with pytest.raises(sqlite3.IntegrityError):
        repo.add("2026-12-10", "VID3")
