"""Benchmark evaluation over stored feedback."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from iftyedits.core.clips import ClipCandidate, ClipScore
from iftyedits.services.benchmark.evaluate import evaluate_configs
from iftyedits.storage.db import Database


def cand(start: float, total: float) -> ClipCandidate:
    return ClipCandidate(start, start + 10, "t", ClipScore({}, {}, total))


def test_configs_compared_on_judged_candidates_only(tmp_path: Path) -> None:
    db = Database(tmp_path / "d.sqlite")
    vid = db.add_video("h", "t", 100.0)
    a = db.save_candidates(vid, "A", [cand(0, 0.9), cand(20, 0.8), cand(40, 0.1)])
    b = db.save_candidates(vid, "B", [cand(0, 0.9), cand(20, 0.2)])
    db.add_run(vid, "A", 12.5, 3)
    db.set_feedback(a[0], "accepted", 5)
    db.set_feedback(a[1], "rejected", 2)
    db.set_feedback(b[0], "rejected")
    reports = {r.config_name: r for r in evaluate_configs(db, vid, k=1)}
    assert reports["A"].precision_at_k == 1.0 and reports["A"].judged == 2
    assert reports["A"].mean_rating == 3.5 and reports["A"].seconds == 12.5
    assert reports["B"].precision_at_k == 0.0 and reports["B"].seconds is None
    assert evaluate_configs(db, 999) == []


def test_unjudged_config_reports_none(tmp_path: Path) -> None:
    db = Database(tmp_path / "d.sqlite")
    vid = db.add_video("h", "t", 1.0)
    db.save_candidates(vid, "A", [cand(0, 0.5)])
    (r,) = evaluate_configs(db, vid)
    assert r.precision_at_k is None and r.judged == 0


def test_references_drive_boundary_caption_and_framing_metrics(tmp_path: Path) -> None:
    db = Database(tmp_path / "e.sqlite")
    vid = db.add_video("h", "t", 100.0)
    clip = ClipCandidate(10, 40, "the quick brown fox", ClipScore({}, {}, 0.5))
    (a,) = db.save_candidates(vid, "A", [clip])
    (b,) = db.save_candidates(vid, "B", [ClipCandidate(0, 5, "x", ClipScore({}, {}, 0.1))])
    db.update_bounds(a, 12, 38)  # user edits must not change what the system originally chose
    db.save_evaluation(a, ref_start=11, ref_end=41, caption_reference="the quick brown dog",
                       framing_rating=4)  # fmt: skip
    db.save_evaluation(a, framing_rating=5)  # partial update keeps the other fields
    db.add_render(a, "default", tmp_path / "r.mp4", True, {}, seconds=7.5)
    reports = {r.config_name: r for r in evaluate_configs(db, vid)}
    assert reports["A"].boundary_error == 1.0 and reports["A"].boundary_references == 1
    assert reports["A"].caption_wer == 0.25 and reports["A"].framing_rating == 5.0
    assert reports["A"].render_seconds == 7.5
    assert reports["B"].boundary_error is None and reports["B"].caption_wer is None
    assert reports["B"].framing_rating is None and reports["B"].render_seconds is None
    assert db.get_evaluation(b) is None


def test_evaluation_validation(tmp_path: Path) -> None:
    db = Database(tmp_path / "e.sqlite")
    vid = db.add_video("h", "t", 1.0)
    (cid,) = db.save_candidates(vid, "A", [cand(0, 0.5)])
    import pytest

    with pytest.raises(ValueError):
        db.save_evaluation(cid, ref_start=5.0)
    with pytest.raises(ValueError):
        db.save_evaluation(cid, ref_start=5.0, ref_end=5.0)
    with pytest.raises(KeyError):
        db.save_evaluation(999, framing_rating=3)
    with pytest.raises(sqlite3.IntegrityError):
        db.save_evaluation(cid, framing_rating=9)
