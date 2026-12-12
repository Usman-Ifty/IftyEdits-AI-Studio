"""Daily queue: rights gate, quota, dedupe, retries, approval, restart safety, worker tick."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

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
    assert service.approve(item_id).status == dq.APPROVED


def test_failed_render_retries_then_reports(
    service: DailyQueueService, db_conn: sqlite3.Connection, analysed: Video
) -> None:
    clear(db_conn, analysed)
    item_id = service.tick(NOW).proposed[0]
    for expected in (1, 2):
        render_id = service.repo.get(item_id).render_id  # type: ignore[union-attr]
        db_conn.execute(
            "UPDATE short_renders SET status='failed', error='boom' WHERE id=?", (render_id,)
        )
        service.tick(NOW)
        item = service.repo.get(item_id)
        assert item is not None and item.status == dq.PROPOSED and item.attempts == expected
    render_id = service.repo.get(item_id).render_id  # type: ignore[union-attr]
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
    assert dq.performance_boost([("story", 100), ("story", 90)]) == {}
    mixed = [("story", 1000)] * 3 + [("tip", 10)] * 3 + [("rare", 5000)]
    boost = dq.performance_boost(mixed)
    assert "rare" not in boost  # one video moves nothing
    assert boost["story"] > 0 > boost["tip"]
    assert all(abs(v) <= dq.MAX_BOOST for v in boost.values())
    assert dq.performance_boost([("a", 0)] * 5) == {}
