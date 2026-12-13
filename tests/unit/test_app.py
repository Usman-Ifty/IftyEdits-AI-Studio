"""Smoke test of the Streamlit dashboard with seeded data."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from iftyedits.config import Settings
from iftyedits.core.clips import ClipCandidate, ClipScore
from iftyedits.storage.db import Database

APP = Path(__file__).resolve().parents[2] / "app" / "Home.py"


def test_dashboard_lists_candidates_and_records_feedback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IFTYEDITS_DATA_DIR", str(tmp_path / "data"))
    settings = Settings.from_env()
    db = Database(settings.db_path)
    vid = db.add_video("h" * 64, "talk.mp4", 90.0)
    score = ClipScore({"hook": 0.9}, {"hook": "opens with a question"}, 0.77)
    (cid,) = db.save_candidates(vid, "default", [ClipCandidate(5, 35, "Why quit?", score)])

    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    assert any("0.77" in e.label for e in at.expander)
    next(b for b in at.button if b.label == "Accept").click()
    at.run()
    assert db.get_candidate(cid)["status"] == "accepted"
    next(b for b in at.button if b.label == "Export approved clip").click()
    at.run()
    assert any("rendered" in e.value for e in at.error)


def test_cancel_button_cancels_the_running_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from iftyedits.core.errors import PipelineCancelledError
    from iftyedits.services.pipeline.jobs import MANAGER, JobState

    monkeypatch.setenv("IFTYEDITS_DATA_DIR", str(tmp_path / "data"))
    started, release = threading.Event(), threading.Event()

    def work(progress, cancelled):  # type: ignore[no-untyped-def]
        progress("transcribe", 0.3)
        started.set()
        release.wait(10)
        if cancelled():
            raise PipelineCancelledError("cancelled")

    assert MANAGER.start("analysis", work)
    assert started.wait(5)
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    cancel = next(b for b in at.button if b.label == "Cancel analysis")
    cancel.click()
    at.run()
    job = MANAGER.get("analysis")
    assert job is not None and job.status().cancel_requested
    release.set()
    job.join(5)
    assert job.status().state is JobState.CANCELLED
    at.run()
    assert any("cancelled" in w.value.lower() for w in at.warning)


def test_reference_form_persists_benchmark_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IFTYEDITS_DATA_DIR", str(tmp_path / "data"))
    db = Database(Settings.from_env().db_path)
    vid = db.add_video("h" * 64, "talk.mp4", 90.0)
    score = ClipScore({"hook": 0.5}, {"hook": "r"}, 0.5)
    (cid,) = db.save_candidates(vid, "default", [ClipCandidate(5, 35, "Why quit?", score)])
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    next(n for n in at.number_input if n.label == "Reference start (s)").set_value(6.0)
    next(n for n in at.number_input if n.label == "Reference end (s)").set_value(34.0)
    next(t for t in at.text_area if t.label == "Reference caption text").set_value("Why quit")
    next(b for b in at.button if b.label == "Save reference").click()
    at.run()
    saved = db.get_evaluation(cid)
    assert saved is not None and (saved["ref_start"], saved["ref_end"]) == (6.0, 34.0)
    assert saved["caption_reference"] == "Why quit"
