# ruff: noqa: F811
"""Scheduled uploads: the time rules, the approval and what is sent. YouTube is a local stub."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from streamlit.testing.v1 import AppTest

from iftyedits.config import Settings
from iftyedits.core import readiness as rd
from iftyedits.core import schedule as sc
from iftyedits.core import youtube as yt
from iftyedits.core.errors import PublishError, UploadNotApprovedError
from iftyedits.services.batch import candidates
from iftyedits.services.quick_upload import QuickUploadService
from iftyedits.services.youtube_upload import (
    SCHEDULE_KEPT,
    SCHEDULE_MISSING,
    YouTubeUploadService,
)
from iftyedits.storage.shorts import ShortProject
from iftyedits.storage.youtube import YouTubeRepository
from tests.unit.test_phase69_validation import export, project, video  # noqa: F401
from tests.unit.test_quick_upload import (  # noqa: F401
    CHANNEL,
    answers,
    exported,
    named,
    quick,
    submit,
    upload_jobs,
)
from tests.unit.test_ui_publish import _page, app_env, seeded  # noqa: F401
from tests.unit.test_ui_upload import _records, named_source, signed_in  # noqa: F401
from tests.unit.test_youtube import Google, details, google  # noqa: F401

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
ZONE = ZoneInfo("Asia/Karachi")


def stamp(delta: timedelta) -> str:
    return sc.format_utc(datetime.now(UTC) + delta)


# ------------------------------------------------------------------ rules


@pytest.mark.parametrize(
    ("when", "word"),
    [
        (NOW - timedelta(hours=1), "at least 30 minutes"),
        (NOW + timedelta(minutes=29), "at least 30 minutes"),
        (NOW + timedelta(days=181), "180 days"),
    ],
)
def test_a_past_close_or_far_time_is_refused(when: datetime, word: str) -> None:
    assert word in sc.problem(sc.format_utc(when), NOW)


def test_a_good_time_and_a_bad_text() -> None:
    assert sc.problem(sc.format_utc(NOW + timedelta(hours=2)), NOW) == ""
    assert sc.problem("tomorrow", NOW) == "The publish time is not valid."


def test_times_are_read_sorted_and_checked() -> None:
    assert sc.parse_times("21:30, 18:00,18:00") == (time(18, 0), time(21, 30))
    for bad in ("", "25:00", "6pm", ",".join(f"0{i}:00" for i in range(7))):
        with pytest.raises(ValueError, match=r"time|Use at most"):
            sc.parse_times(bad)


def test_slots_skip_past_and_taken_times() -> None:
    # 12:00 UTC is 17:00 in Karachi, so 09:00 today has passed
    first = sc.slots(date(2026, 12, 4), (time(9), time(18)), 3, ZONE, NOW)
    assert [f"{m:%d %H:%M}" for m in first] == ["04 18:00", "05 09:00", "05 18:00"]
    again = sc.slots(
        date(2026, 12, 4), (time(9), time(18)), 1, ZONE, NOW, {sc.format_utc(first[0])}
    )
    assert f"{again[0]:%d %H:%M}" == "05 09:00"


def test_only_a_private_upload_can_carry_a_time() -> None:
    when = "2027-01-01T10:00:00Z"
    assert yt.validate(details(publish_at=when)) == []
    status = yt.video_resource(details(publish_at=when))["status"]
    assert status == {
        "privacyStatus": "private",
        "selfDeclaredMadeForKids": False,
        "publishAt": when,
    }
    assert yt.validate(details(publish_at=when, visibility="public"))
    assert yt.validate(details(publish_at="soon"))


def test_the_time_is_part_of_the_approval_and_old_approvals_keep_theirs() -> None:
    assert "publish_at" not in details().to_dict()
    assert details(publish_at="2027-01-01T10:00:00Z").fingerprint() != details().fingerprint()


# ------------------------------------------------------------------ service


def test_a_scheduled_upload_sends_the_time_and_checks_it_arrived(
    quick: QuickUploadService, exported: ShortProject, named: None, google: Google
) -> None:
    when = stamp(timedelta(days=1))
    google.videos = [
        {"id": "VID_abc123", "status": {"privacyStatus": "private", "publishAt": when}}
    ]
    choices = answers(quick, exported.id, publish_at=when)
    submit(quick, exported.id, choices)
    record = quick.youtube.records(exported.id)[0]
    assert record.details["publish_at"] == when

    done = quick.youtube.run_upload(record.id)

    sent = next(b for m, p, _, b in google.requests if m == "POST" and "uploadType" in p)
    assert json.loads(sent)["status"]["publishAt"] == when
    assert done.schedule_note == SCHEDULE_KEPT
    assert [r.id for r in quick.youtube.repo.scheduled()] == [record.id]


def test_a_dropped_time_is_reported(
    quick: QuickUploadService, exported: ShortProject, named: None, google: Google
) -> None:
    google.videos = [{"id": "VID_abc123", "status": {"privacyStatus": "private"}}]
    submit(quick, exported.id, answers(quick, exported.id, publish_at=stamp(timedelta(days=1))))
    done = quick.youtube.run_upload(quick.youtube.records(exported.id)[0].id)
    assert (done.schedule_note or "").startswith(SCHEDULE_MISSING)


def test_a_past_time_cannot_be_approved(
    quick: QuickUploadService, exported: ShortProject, named: None, db_conn: sqlite3.Connection
) -> None:
    choices = answers(quick, exported.id, publish_at=stamp(timedelta(minutes=-5)))
    plan = quick.plan(exported.id, choices, CHANNEL)
    assert any("publishes a past time at once" in p for p in plan.problems)
    with pytest.raises(PublishError, match="Not ready"):
        quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert upload_jobs(db_conn) == 0


def test_nothing_is_sent_when_the_time_has_come_too_close(
    quick: QuickUploadService, exported: ShortProject, named: None, google: Google
) -> None:
    submit(quick, exported.id, answers(quick, exported.id, publish_at=stamp(timedelta(hours=1))))
    record = quick.youtube.records(exported.id)[0]
    real = quick.youtube
    late = YouTubeUploadService(
        real.settings,
        real.conn,
        real.publishing,
        real.client,
        now=lambda: datetime.now(UTC) + timedelta(hours=2),
    )
    with pytest.raises(UploadNotApprovedError, match="Nothing was uploaded"):
        late.run_upload(record.id)
    assert google.count("POST", "/upload/youtube/v3/videos") == 0


def test_a_later_plain_upload_clears_the_saved_time(
    quick: QuickUploadService, exported: ShortProject, named: None
) -> None:
    submit(quick, exported.id, answers(quick, exported.id, publish_at=stamp(timedelta(days=1))))
    quick.youtube.cancel(quick.youtube.records(exported.id)[0].id)
    submit(quick, exported.id, answers(quick, exported.id))
    assert "publish_at" not in quick.youtube.records(exported.id)[0].details


def test_waiting_approvals_count_against_the_daily_limit(
    quick: QuickUploadService, exported: ShortProject, named: None
) -> None:
    before = quick.youtube.remaining_today()
    assert before is not None
    submit(quick, exported.id, answers(quick, exported.id))
    assert quick.youtube.remaining_today() == before - 1


def test_candidates_leave_out_what_is_already_queued(
    quick: QuickUploadService, exported: ShortProject, named: None
) -> None:
    assert [c.project.id for c in candidates(quick.youtube)] == [exported.id]
    submit(quick, exported.id, answers(quick, exported.id))
    assert candidates(quick.youtube) == []


# ------------------------------------------------------------------ page


def test_the_schedule_page_approves_only_ticked_shorts_with_every_answer(
    seeded: int, named_source: None, signed_in: Google, settings: Settings
) -> None:
    app: AppTest = _page("schedule.py").run()
    assert not app.exception
    approve = next(b for b in app.button if b.label.startswith("Approve and schedule"))
    assert approve.disabled and "0" in approve.label
    next(c for c in app.checkbox if c.label.startswith("I watched")).check().run()
    for label in rd.QC_CHECKS.values():
        next(c for c in app.checkbox if c.label == label).check()
    app.run()
    approve = next(b for b in app.button if b.label.startswith("Approve and schedule"))
    assert approve.disabled  # the audience is never chosen for the owner
    next(r for r in app.radio if r.label == "Is this video made for kids?").set_value(
        "not_for_kids"
    ).run()
    next(b for b in app.button if b.label.startswith("Approve and schedule")).click().run()
    assert not app.exception
    assert _records(settings, seeded) == [yt.APPROVED]
    from iftyedits.storage.db import open_database

    conn = open_database(settings.db_path)
    try:
        record = YouTubeRepository(conn).scheduled()[0]
    finally:
        conn.close()
    assert record.details["visibility"] == "private"
    assert sc.problem(record.details["publish_at"], datetime.now(UTC)) == ""
