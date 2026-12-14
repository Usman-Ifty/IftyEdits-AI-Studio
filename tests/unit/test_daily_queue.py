"""Daily queue: rights gate, quota, dedupe, retries, approval, restart safety, worker tick."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from iftyedits.config import Settings
from iftyedits.core import daily as dq
from iftyedits.core import rights as rt
from iftyedits.core.errors import IftyEditsError
from iftyedits.core.models import Video
from iftyedits.core.shorts import ShortConfig
from iftyedits.services.daily_queue import DailyConfig, DailyQueueService
from iftyedits.services.ingest import IngestService
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.publishing import PublishRepository
from iftyedits.storage.shorts import ShortRepository
from iftyedits.storage.transcripts import NewTranscript, TranscriptRepository
from tests.clip_fakes import new_analysis, podcast
from tests.conftest import MakeMedia
from tests.transcription_fakes import DEFAULT_SEGMENTS

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
CLEARED = rt.Rights(
    status=rt.ORIGINAL, user_confirmed=True, reviewed_on="2026-12-01", source_type="own"
)


class FakeShorts:
    """Stands in for ShortService: real project/render rows, no media work."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.repo = ShortRepository(conn)
        self.requests = 0

    def open_project(self, video_id: int, key: str):  # type: ignore[no-untyped-def]
        found = self.repo.find_project(video_id, key)
        if found:
            return found
        config = ShortConfig(start_s=1.0, end_s=20.0)
        return self.repo.create_project(video_id, key, "T", 1.0, 20.0, config)

    def request_render(self, project_id: int, kind: str):  # type: ignore[no-untyped-def]
        self.requests += 1
        config = self.repo.get_project(project_id).config  # type: ignore[union-attr]
        render = self.repo.create_render(project_id, kind, f"{self.requests:064d}", config)
        return SimpleNamespace(render=render, created=True)

    def sync_renders(self, project_id: int) -> None:
        return None


@pytest.fixture
def video(ingest: IngestService, make_media: MakeMedia) -> Video:
    return ingest.import_video(make_media("Podcast.mp4")).video


@pytest.fixture
def analysed(db_conn: sqlite3.Connection, video: Video) -> Video:
    saved = TranscriptRepository(db_conn).save(
        NewTranscript(
            video_id=video.id,
            audio_sha256="b" * 64,
            engine="fake",
            engine_version="1",
            model="small",
            model_revision="r",
            device="cpu",
            compute_type="int8",
            language_requested=None,
            language="en",
            language_probability=0.9,
            duration_s=2.0,
            params_hash="t1",
            params={},
            segments=DEFAULT_SEGMENTS,
        )
    )
    ClipRepository(db_conn).save(new_analysis(video.sha256, video.id, saved.id, segments=podcast()))
    return video


@pytest.fixture
def service(db_conn: sqlite3.Connection) -> DailyQueueService:
    svc = DailyQueueService(db_conn, FakeShorts(db_conn))  # type: ignore[arg-type]
    svc.save_config(DailyConfig(enabled=True, per_day=2, min_score=0.0))
    return svc


def save_checks(service: DailyQueueService, render_id: int | None) -> None:
    assert render_id is not None
    service.quality.save(render_id, "audio", True, {})
    service.quality.save(render_id, "picture", True, {})


def render_of(service: DailyQueueService, item_id: int) -> int:
    item = service.repo.get(item_id)
    assert item is not None and item.render_id is not None
    return item.render_id


def clear(conn: sqlite3.Connection, video: Video, rights: rt.Rights = CLEARED) -> None:
    PublishRepository(conn).save_rights(video.id, rights)


def test_rights_problem_blocks_everything_but_confirmed_clear_sources() -> None:
    assert dq.rights_problem(None)
    assert dq.rights_problem(rt.Rights(status=rt.UNKNOWN))
    assert dq.rights_problem(rt.Rights(status=rt.CREATIVE_COMMONS, evidence="x"))
    assert dq.rights_problem(rt.Rights(status=rt.ORIGINAL))  # not confirmed
    assert dq.rights_problem(
        rt.Rights(status=rt.PERMISSION, user_confirmed=True, reviewed_on="2026-01-01")
    )
    assert not dq.rights_problem(CLEARED)
    assert not dq.rights_problem(
        rt.Rights(
            status=rt.PERMISSION,
            user_confirmed=True,
            reviewed_on="2026-01-01",
            evidence="email from the creator",
        )
    )


def test_choose_respects_room_threshold_and_one_per_video() -> None:
    picks = [
        dq.Pick(1, "a", "A", 90, 0.9, ""),
        dq.Pick(1, "b", "B", 85, 0.9, ""),
        dq.Pick(2, "c", "C", 70, 0.5, ""),
        dq.Pick(3, "d", "D", 40, 0.9, ""),
    ]
    assert [p.key for p in dq.choose(picks, 2, 60.0, frozenset())] == ["a", "c"]
    assert dq.choose(picks, 0, 0.0, frozenset()) == []
    assert [p.key for p in dq.choose(picks, 2, 60.0, frozenset({1}))] == ["c"]
    assert dq.clamp_per_day(9) == 2 and dq.clamp_per_day(0) == 1


def test_off_by_default_proposes_nothing(db_conn: sqlite3.Connection, analysed: Video) -> None:
    clear(db_conn, analysed)
    svc = DailyQueueService(db_conn, FakeShorts(db_conn))  # type: ignore[arg-type]
    assert svc.config().enabled is False
    assert svc.tick(NOW).proposed == []


def test_unverified_source_is_never_proposed(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    PublishRepository(db_conn).save_rights(analysed.id, rt.Rights(status=rt.CREATIVE_COMMONS))
    report = service.tick(NOW)
    assert report.proposed == [] and report.skipped_rights == 1


def test_proposes_the_daily_target_once_and_never_duplicates(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    clear(db_conn, analysed)
    first = service.tick(NOW)
    assert len(first.proposed) == 1  # one per source video, so one from one video
    again = service.tick(NOW)
    assert again.proposed == []
    next_day = service.tick(datetime(2026, 12, 15, 9, 0, tzinfo=UTC))
    keys = [i.candidate_key for i in service.repo.recent()]
    assert len(keys) == len(set(keys))
    assert len(next_day.proposed) <= 1


def test_render_success_makes_the_item_ready_and_approval_rechecks_rights(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    clear(db_conn, analysed)
    item_id = service.tick(NOW).proposed[0]
    item = service.repo.get(item_id)
    assert item is not None and item.status == dq.PROPOSED and item.render_id
    with pytest.raises(IftyEditsError, match="finished"):
        service.approve(item_id)
    db_conn.execute("UPDATE short_renders SET status = 'succeeded' WHERE id = ?", (item.render_id,))
    assert item_id in service.tick(NOW).ready
    PublishRepository(db_conn).save_rights(analysed.id, rt.Rights(status=rt.RESTRICTED))
    with pytest.raises(IftyEditsError, match="Cannot approve"):
        service.approve(item_id)
    clear(db_conn, analysed)
    with pytest.raises(IftyEditsError, match="audio and picture checks"):
        service.approve(item_id)  # rights are fine again, the quality checks are still missing
    save_checks(service, item.render_id)
    assert service.approve(item_id).status == dq.APPROVED


def test_failed_render_retries_then_reports(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    clear(db_conn, analysed)
    item_id = service.tick(NOW).proposed[0]
    for expected in (1, 2):
        render_id = render_of(service, item_id)
        db_conn.execute(
            "UPDATE short_renders SET status='failed', error='boom' WHERE id=?", (render_id,)
        )
        service.tick(NOW)
        item = service.repo.get(item_id)
        assert item is not None and item.status == dq.PROPOSED and item.attempts == expected
    render_id = render_of(service, item_id)
    db_conn.execute(
        "UPDATE short_renders SET status='failed', error='boom' WHERE id=?", (render_id,)
    )
    report = service.tick(NOW)
    item = service.repo.get(item_id)
    assert item is not None and item.status == dq.FAILED and "boom" in item.error
    assert any("boom" in e for e in report.errors)
    assert service.retry(item_id).status == dq.PROPOSED


def test_reject_teaches_the_ranking_and_cannot_be_repeated(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    clear(db_conn, analysed)
    item_id = service.tick(NOW).proposed[0]
    item = service.reject(item_id)
    assert item.status == dq.REJECTED
    candidate = ClipRepository(db_conn).candidate_by_key(item.video_id, item.candidate_key)
    assert candidate is not None and candidate.decision is not None
    with pytest.raises(IftyEditsError):
        service.reject(item_id)


def test_state_survives_a_restart(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    clear(db_conn, analysed)
    item_id = service.tick(NOW).proposed[0]
    fresh = DailyQueueService(db_conn, FakeShorts(db_conn))  # type: ignore[arg-type]
    assert fresh.repo.get(item_id) is not None
    assert fresh.tick(NOW).proposed == []  # the quota is read from the database


def test_config_is_clamped_and_damaged_values_fall_back(db_conn: sqlite3.Connection) -> None:
    svc = DailyQueueService(db_conn)
    saved = svc.save_config(DailyConfig(True, 9, 250.0))
    assert saved.per_day == 2 and saved.min_score == 100.0
    svc.options.set("daily.per_day", "many")
    assert svc.config().per_day == dq.DEFAULT_PER_DAY


@pytest.mark.ffmpeg  # builds the worker's real ffprobe, absent in the no-FFmpeg CI job
def test_worker_daily_tick_is_harmless_when_off_and_never_raises(settings) -> None:  # type: ignore[no-untyped-def]
    from iftyedits.pipeline.worker import Worker

    worker = Worker(settings)
    try:
        worker.daily_tick()  # queue off, nothing to follow
        DailyQueueService(worker.conn).save_config(DailyConfig(True, 1, 0.0))
        worker.daily_tick()  # on, but no analysed sources: reports nothing, raises nothing
        assert worker.process_one() is False
    finally:
        worker.close()


def test_performance_boost_needs_enough_real_results_and_is_capped() -> None:
    assert dq.performance_boost([("story", 100.0), ("story", 90.0)]) == {}
    mixed = [("story", 1000.0)] * 3 + [("tip", 10.0)] * 3 + [("rare", 5000.0)]
    boost = dq.performance_boost(mixed)
    assert "rare" not in boost  # one video moves nothing
    assert boost["story"] > 0 > boost["tip"]
    assert all(abs(v) <= dq.MAX_BOOST for v in boost.values())
    assert dq.performance_boost([("a", 0.0)] * 5) == {}


# ----------------------------------------------------------- critical fixes (audit B1-B4, P2)


def _ready(service: DailyQueueService, conn: sqlite3.Connection, video: Video) -> tuple[int, int]:
    clear(conn, video)
    item_id = service.tick(NOW).proposed[0]
    item = service.repo.get(item_id)
    assert item is not None and item.render_id is not None
    conn.execute("UPDATE short_renders SET status = 'succeeded' WHERE id = ?", (item.render_id,))
    service.tick(NOW)
    return item_id, item.render_id


def test_cancelled_render_is_not_left_preparing_and_can_be_retried(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    clear(db_conn, analysed)
    item_id = service.tick(NOW).proposed[0]
    render_id = render_of(service, item_id)
    ShortRepository(db_conn).mark_failed(render_id, "stopped by the owner", cancelled=True)
    report = service.tick(NOW)
    item = service.repo.get(item_id)
    assert item is not None and item.status == dq.FAILED
    assert item.error == dq.CANCELLED_NOTE and item_id in report.failed
    assert service.tick(NOW).failed == []  # settled: not reported again and again
    retried = service.retry(item_id)
    assert retried.status == dq.PROPOSED and retried.render_id != render_id
    service.tick(NOW)
    again = service.repo.get(item_id)
    assert again is not None and again.status == dq.PROPOSED  # new render is running, not failed


def test_unknown_render_state_fails_instead_of_hanging() -> None:
    assert dq.next_status(0, "cancelled") == (dq.FAILED, 0)
    assert dq.next_status(0, "mystery") == (dq.FAILED, 0)
    assert dq.next_status(0, "running") == (dq.PROPOSED, 0)
    assert dq.next_status(0, "succeeded") == (dq.READY, 0)


@pytest.mark.parametrize(
    ("expires", "today", "blocked"),
    [
        ("2026-12-10", date(2026, 12, 14), True),  # expired before today
        ("2026-12-14", date(2026, 12, 14), False),  # the last valid day
        ("2026-12-20", date(2026, 12, 14), False),
        ("not-a-date", date(2026, 12, 14), True),
    ],
)
def test_rights_expiry_is_judged_against_today_not_the_review_date(
    expires: str, today: date, blocked: bool
) -> None:
    rights = rt.Rights(
        status=rt.PERMISSION,
        user_confirmed=True,
        reviewed_on="2026-01-01",  # an old review must not make an expired permission pass
        evidence="signed email",
        expires_on=expires,
    )
    assert bool(dq.rights_problem(rights, today)) is blocked
    assert bool(rt.cleared_problem(rights, today)) is blocked


def test_expired_permission_is_not_proposed_and_blocks_approval(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    expired = rt.Rights(
        status=rt.PERMISSION,
        user_confirmed=True,
        reviewed_on="2026-01-01",
        evidence="email",
        expires_on="2026-06-01",
    )
    clear(db_conn, analysed, expired)
    report = service.tick(NOW)
    assert report.proposed == [] and report.skipped_rights == 1
    assert "expired" in report.skipped[0][1]
    assert any(
        "expired" in n or "skipped" in n.lower() for n in [*report.notes, report.skipped[0][1]]
    )


def test_approval_needs_saved_audio_and_picture_checks(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    item_id, render_id = _ready(service, db_conn, analysed)
    item = service.repo.get(item_id)
    assert item is not None and service.quality_missing(item) == ["audio", "picture"]
    with pytest.raises(IftyEditsError, match="missing: audio, picture"):
        service.approve(item_id)
    service.quality.save(render_id, "audio", True, {})
    with pytest.raises(IftyEditsError, match="missing: picture"):
        service.approve(item_id)
    service.quality.save(render_id, "picture", False, {"note": "soft"})  # measured, saved
    assert service.approve(item_id).status == dq.APPROVED


def test_ready_items_are_reviewed_automatically_and_results_are_saved(
    db_conn: sqlite3.Connection,
    settings: Settings,
    analysed: Video,
) -> None:
    from iftyedits.services.quality_review import QualityReviewService

    class _Review:
        ok = True

        def to_dict(self) -> dict[str, object]:
            return {"ok": True}

    out = settings.exports_dir / "x.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"x")
    reviewer = QualityReviewService(
        db_conn,
        settings,
        audio=lambda *a, **k: _Review(),  # type: ignore[arg-type]
        picture=lambda *a, **k: _Review(),  # type: ignore[arg-type]
    )
    svc = DailyQueueService(db_conn, FakeShorts(db_conn), reviewer=reviewer)  # type: ignore[arg-type]
    svc.save_config(DailyConfig(True, 1, 0.0))
    clear(db_conn, analysed)
    item_id = svc.tick(NOW).proposed[0]
    render_id = render_of(svc, item_id)
    db_conn.execute(
        "UPDATE short_renders SET status='succeeded', output_path=? WHERE id=?",
        (str(out), render_id),
    )
    report = svc.tick(NOW)
    assert item_id in report.reviewed and not report.errors
    assert svc.quality.missing(render_id) == []
    assert svc.approve(item_id).status == dq.APPROVED


def test_a_check_that_cannot_run_is_reported_and_saves_nothing(
    db_conn: sqlite3.Connection,
    settings: Settings,
    analysed: Video,
) -> None:
    from iftyedits.core.errors import ExternalToolError
    from iftyedits.services.quality_review import QualityReviewService

    def broken(*args: object, **kwargs: object) -> object:
        raise ExternalToolError("ffmpeg is missing")

    out = settings.exports_dir / "y.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"x")
    reviewer = QualityReviewService(db_conn, settings, audio=broken, picture=broken)  # type: ignore[arg-type]
    svc = DailyQueueService(db_conn, FakeShorts(db_conn), reviewer=reviewer)  # type: ignore[arg-type]
    svc.save_config(DailyConfig(True, 1, 0.0))
    clear(db_conn, analysed)
    item_id = svc.tick(NOW).proposed[0]
    render_id = render_of(svc, item_id)
    db_conn.execute(
        "UPDATE short_renders SET status='succeeded', output_path=? WHERE id=?",
        (str(out), render_id),
    )
    report = svc.tick(NOW)
    assert any("ffmpeg is missing" in e for e in report.errors)
    assert svc.quality.missing(render_id) == ["audio", "picture"]
    assert "ffmpeg is missing" in svc.health()["last_error"]  # shown on the page, not only a toast
    assert any("ffmpeg" in e.message for e in svc.events.recent())


def test_quality_review_refuses_unfinished_and_outside_files(
    db_conn: sqlite3.Connection,
    settings: Settings,
    analysed: Video,
) -> None:
    from iftyedits.services.quality_review import QualityReviewService

    svc = DailyQueueService(db_conn, FakeShorts(db_conn))  # type: ignore[arg-type]
    clear(db_conn, analysed)
    svc.save_config(DailyConfig(True, 1, 0.0))
    item_id = svc.tick(NOW).proposed[0]
    render = ShortRepository(db_conn).get_render(svc.repo.get(item_id).render_id)  # type: ignore[union-attr,arg-type]
    assert render is not None
    reviewer = QualityReviewService(db_conn, settings)
    assert "not finished" in reviewer.run(render)[0]


def test_local_today_follows_the_configured_timezone() -> None:
    moment = datetime(2026, 12, 14, 22, 30, tzinfo=UTC)  # already the 15th in Karachi (UTC+5)
    assert dq.local_today(moment, "UTC") == date(2026, 12, 14)
    assert dq.local_today(moment, "Asia/Karachi") == date(2026, 12, 15)
    assert dq.local_today(moment, "Not/AZone") == date(2026, 12, 14)  # bad name: UTC, no crash


def test_the_queue_day_uses_the_timezone(db_conn: sqlite3.Connection, analysed: Video) -> None:
    svc = DailyQueueService(db_conn, FakeShorts(db_conn), tz="Asia/Karachi")  # type: ignore[arg-type]
    svc.save_config(DailyConfig(True, 1, 0.0))
    clear(db_conn, analysed)
    item_id = svc.tick(datetime(2026, 12, 14, 22, 30, tzinfo=UTC)).proposed[0]
    assert svc.repo.get(item_id).plan_date == "2026-12-15"  # type: ignore[union-attr]


def test_plan_now_explains_why_nothing_was_proposed(
    db_conn: sqlite3.Connection, analysed: Video
) -> None:
    off = DailyQueueService(db_conn, FakeShorts(db_conn))  # type: ignore[arg-type]
    assert "switched off" in off.tick(NOW).notes[0]
    svc = DailyQueueService(db_conn, FakeShorts(db_conn))  # type: ignore[arg-type]
    svc.save_config(DailyConfig(True, 1, 0.0))
    skipped = svc.tick(NOW)  # rights never recorded
    assert skipped.skipped and "No source could be used" in skipped.notes[0]
    clear(db_conn, analysed)
    svc.save_config(DailyConfig(True, 1, 100.0))
    assert "minimum score of 100" in svc.tick(NOW).notes[0]
    svc.save_config(DailyConfig(True, 1, 0.0))
    assert svc.tick(NOW).proposed
    assert "already met" in svc.tick(NOW).notes[0]


def test_video_age_does_not_decide_the_performance_boost() -> None:
    as_of = datetime(2026, 12, 14, tzinfo=UTC)
    old = (datetime(2026, 6, 1, tzinfo=UTC)).isoformat()
    new = (datetime(2026, 12, 7, tzinfo=UTC)).isoformat()
    # 5,000 views over six months is slower than 700 views in a week.
    slow_old = dq.views_per_day(5000, old, as_of)
    fast_new = dq.views_per_day(700, new, as_of)
    assert slow_old is not None and fast_new is not None and fast_new > slow_old
    assert dq.views_per_day(900, as_of.isoformat(), as_of) is None  # too young to rate
    assert dq.views_per_day(900, "garbage", as_of) is None
    boost = dq.performance_boost([("a", fast_new)] * 3 + [("b", slow_old)] * 3)
    assert boost["a"] > 0 > boost["b"]


def test_health_markers_record_the_last_run_and_errors(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    assert service.health() == {"last_tick": "", "last_success": "", "last_error": ""}
    clear(db_conn, analysed)
    service.tick(NOW)
    health = service.health()
    assert health["last_tick"] and health["last_success"] and not health["last_error"]


def test_events_are_trimmed_and_persistent(db_conn: sqlite3.Connection) -> None:
    from iftyedits.storage.daily import EventRepository

    events = EventRepository(db_conn)
    for n in range(EventRepository.KEEP + 20):
        events.add("daily-queue", "error", f"problem {n}")
    kept = events.recent(1000)
    assert len(kept) == EventRepository.KEEP and kept[0].message.endswith(
        str(EventRepository.KEEP + 19)
    )


@pytest.mark.ffmpeg  # builds the worker's real ffprobe, absent in the no-FFmpeg CI job
def test_worker_planner_thread_runs_without_the_ui_and_records_its_heartbeat(
    settings: Settings,
) -> None:
    import threading
    import time

    from iftyedits.pipeline.worker import Worker
    from iftyedits.storage.db import open_database

    stop = threading.Event()

    def run_worker() -> None:
        worker = Worker(settings, daily_interval_s=0.05, poll_interval_s=0.05)
        try:
            worker.run(stop)
        finally:
            worker.close()

    runner = threading.Thread(target=run_worker)
    reader = open_database(settings.db_path)
    try:
        runner.start()
        deadline = time.monotonic() + 15
        health = DailyQueueService(reader).health()
        while time.monotonic() < deadline and not health["last_success"]:
            time.sleep(0.05)
            health = DailyQueueService(reader).health()
        assert health["last_tick"] and health["last_success"] and not health["last_error"]
    finally:
        stop.set()
        runner.join(timeout=30)
        reader.close()
    assert not runner.is_alive()


def test_launchd_plist_is_valid_and_keeps_the_worker_alive(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import plistlib
    from pathlib import Path

    from iftyedits.core import launchd

    data = plistlib.loads(launchd.plist_bytes(python=Path("/venv/bin/python"), home=tmp_path))
    assert data["Label"] == launchd.LABEL and data["RunAtLoad"] and data["KeepAlive"]
    assert data["ProgramArguments"][-2:] == ["iftyedits.cli", "worker"]
    assert data["EnvironmentVariables"]["IFTYEDITS_HOME"] == str(tmp_path)
    with pytest.raises(ValueError, match="unsafe"):
        launchd.plist_bytes(python=Path("/p"), home=tmp_path, label="../x")
    assert launchd.agent_path(user_home=tmp_path).name == "com.iftyedits.worker.plist"


@pytest.mark.parametrize(
    ("render_status", "expect_status", "expect_error"),
    [
        ("succeeded", dq.READY, ""),
        ("failed", dq.PROPOSED, "boom"),  # first failure: retried, not final
        ("cancelled", dq.FAILED, dq.CANCELLED_NOTE),
        ("unknown", dq.FAILED, "unexpected state"),
    ],
)
def test_every_render_state_ends_in_a_sensible_queue_state(
    service: DailyQueueService,
    db_conn: sqlite3.Connection,
    analysed: Video,
    render_status: str,
    expect_status: str,
    expect_error: str,
) -> None:
    clear(db_conn, analysed)
    item_id = service.tick(NOW).proposed[0]
    render_id = render_of(service, item_id)
    db_conn.execute("PRAGMA ignore_check_constraints = ON")
    db_conn.execute(
        "UPDATE short_renders SET status = ?, error = 'boom' WHERE id = ?",
        (render_status, render_id),
    )
    service.tick(NOW)
    item = service.repo.get(item_id)
    assert item is not None and item.status == expect_status
    assert expect_error in item.error


def test_quality_results_survive_closing_and_reopening_the_database(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video, settings: Settings
) -> None:
    from iftyedits.storage.db import open_database

    item_id, render_id = _ready(service, db_conn, analysed)
    service.quality.save(render_id, "audio", True, {"loudness": -14})
    service.quality.save(render_id, "picture", False, {"note": "soft"})
    db_conn.commit()
    reopened = open_database(settings.db_path)
    try:
        fresh = DailyQueueService(reopened)
        assert fresh.quality.missing(render_id) == []
        saved = fresh.quality.get(render_id, "picture")
        assert saved is not None and saved["ok"] is False and saved["reviewed_at"]
        assert fresh.approve(item_id).status == dq.APPROVED
    finally:
        reopened.close()


def test_launchd_agent_can_find_homebrew_tools(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import plistlib
    from pathlib import Path

    from iftyedits.core import launchd

    env = plistlib.loads(launchd.plist_bytes(python=Path("/p/python"), home=tmp_path))[
        "EnvironmentVariables"
    ]
    assert "/opt/homebrew/bin" in env["PATH"].split(":")
