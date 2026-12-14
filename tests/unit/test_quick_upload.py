# ruff: noqa: F811
"""The one-screen upload: same gate, same approval, and one button that states what it confirms."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

from iftyedits.config import Settings
from iftyedits.core import metadata as md
from iftyedits.core import readiness as rd
from iftyedits.core import rights as rt
from iftyedits.core import safety as sf
from iftyedits.core import youtube as yt
from iftyedits.core.errors import PublishError, UploadNotApprovedError
from iftyedits.core.metadata_draft import FALLBACK_TITLE, draft_upload_text
from iftyedits.core.models import Video
from iftyedits.pipeline.jobs import UPLOAD_YOUTUBE
from iftyedits.services.publishing import PublishingService
from iftyedits.services.quick_upload import CONFIRMATION, Choices, QuickUploadService
from iftyedits.services.youtube_upload import YouTubeUploadService
from iftyedits.storage.shorts import ShortProject, ShortRepository
from tests.unit.test_phase69_validation import export, project, video  # noqa: F401
from tests.unit.test_youtube import Google, google, make_client  # noqa: F401

CHANNEL = ("UC123", "My Channel")
OWN = rt.Rights(status=rt.ORIGINAL, source_title="Talk", creator="me")
NAMED = rt.Rights(source_title="Talk", creator="someone")


# ------------------------------------------------------------------ draft text


def test_draft_uses_only_the_names_it_was_given() -> None:
    draft = draft_upload_text("The money glitch", "I-Busted-22-MYTHS-In-GTA-6.mp4")
    assert draft.title == "The money glitch"
    assert draft.description == "The money glitch\n\nClip from: I Busted 22 MYTHS In GTA 6"
    assert draft.hashtags[0] == "#Shorts" and len(draft.hashtags) <= 3
    assert "I Busted 22 MYTHS In GTA 6" in draft.tags and "shorts" in draft.tags


def test_draft_is_always_acceptable_to_youtube() -> None:
    draft = draft_upload_text("<b>" + "very long words " * 30, "x" * 400)
    assert not md.title_issues(draft.title)[0]
    assert "<" not in draft.title + draft.description
    assert len(draft.title) <= md.TITLE_LONG
    assert md.tags_length(draft.tags) <= md.TAGS_TOTAL_MAX
    assert draft_upload_text("", "").title == FALLBACK_TITLE


# ------------------------------------------------------------------ service


@pytest.fixture
def exported(
    settings: Settings, db_conn: sqlite3.Connection, video: Video, project: ShortProject
) -> ShortProject:
    export(settings, db_conn, video, project)
    return project


@pytest.fixture
def named(quick: QuickUploadService, exported: ShortProject) -> None:
    """The source is named, but its owner has confirmed nothing yet."""
    quick.publishing.save_rights(exported.video_id, NAMED, confirmed=False)


@pytest.fixture
def quick(
    settings: Settings, db_conn: sqlite3.Connection, google: Google, tmp_path: Path
) -> QuickUploadService:
    client = make_client(google, tmp_path)
    publishing = PublishingService(settings, db_conn, None)
    return QuickUploadService(YouTubeUploadService(settings, db_conn, publishing, lambda: client))


def answers(quick: QuickUploadService, project_id: int, **over: object) -> Choices:
    draft = quick.defaults(project_id)
    base = Choices(
        title=draft.title,
        description=draft.description,
        hashtags=draft.hashtags,
        tags=draft.tags,
        audience="not_for_kids",
        visibility="private",
        qc_confirmed=tuple(rd.QC_CHECKS),
    )
    return replace(base, **over)  # type: ignore[arg-type]


def submit(quick: QuickUploadService, project_id: int, choices: Choices) -> int:
    plan = quick.plan(project_id, choices, CHANNEL)
    assert plan.problems == ()
    return quick.submit(project_id, choices, CHANNEL, plan.fingerprint)


def own_the_source(quick: QuickUploadService, project: ShortProject) -> None:
    """A source with a title and creator; an imported file alone has no creator."""
    quick.publishing.save_rights(project.video_id, OWN, confirmed=True)


def upload_jobs(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM jobs WHERE kind = ?", (UPLOAD_YOUTUBE,)).fetchone()
    return int(row[0])


def assert_nothing_saved(quick: QuickUploadService, project: ShortProject) -> None:
    publishing = quick.publishing
    assert publishing.metadata(project.id) is None
    assert not publishing.rights(project.video_id).user_confirmed
    assert publishing.repo.get_readiness(project.id) is None
    assert publishing.repo.latest_review(project.id) is None


def test_opening_the_screen_saves_and_chooses_nothing(
    quick: QuickUploadService, exported: ShortProject, named: None, google: Google
) -> None:
    draft = quick.defaults(exported.id)
    plan = quick.plan(
        exported.id,
        Choices(title=draft.title, description=draft.description, visibility="private"),
        CHANNEL,
    )
    assert plan.problems == ("Choose whether the video is made for kids.",)
    assert plan.details is not None and plan.details.channel_title == "My Channel"
    assert len(plan.details.file_sha256) == 64
    assert not plan.export_outdated
    assert_nothing_saved(quick, exported)
    assert google.requests == []


@pytest.mark.parametrize(
    ("over", "expected"),
    [
        ({"audience": ""}, "made for kids"),
        ({"visibility": "scheduled"}, "Choose Private, Unlisted or Public"),
        ({"visibility": ""}, "Choose Private, Unlisted or Public"),
        ({"title": ""}, "title is empty"),
        ({"title": "a <b> title"}, "< or >"),
        ({"description": ""}, "description is empty"),
    ],
)
def test_every_missing_answer_blocks_the_upload(
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    db_conn: sqlite3.Connection,
    google: Google,
    over: dict[str, object],
    expected: str,
) -> None:
    choices = answers(quick, exported.id, **over)
    plan = quick.plan(exported.id, choices, CHANNEL)
    assert expected in " ".join(plan.problems)
    with pytest.raises(PublishError):
        quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert upload_jobs(db_conn) == 0 and google.requests == []
    assert_nothing_saved(quick, exported)


@pytest.mark.parametrize(
    ("rights", "expected"),
    [
        (replace(NAMED, status=rt.RESTRICTED), "restricted"),
        (replace(NAMED, status=rt.CREATIVE_COMMONS), "evidence"),
        (rt.Rights(status=rt.ORIGINAL), "Name the source"),
        (replace(NAMED, attribution_required="yes"), "Credit is required"),
        (replace(NAMED, expires_on="2020-01-31"), "expired on 2020-01-31"),
        (replace(NAMED, expires_on="2026-13-45"), "not a valid date"),
    ],
)
def test_a_problem_in_the_saved_rights_still_blocks(
    quick: QuickUploadService,
    exported: ShortProject,
    db_conn: sqlite3.Connection,
    google: Google,
    rights: rt.Rights,
    expected: str,
) -> None:
    quick.publishing.save_rights(exported.video_id, rights, confirmed=True)
    choices = answers(quick, exported.id)
    plan = quick.plan(exported.id, choices, CHANNEL)
    assert expected in " ".join(plan.problems)
    with pytest.raises(PublishError):
        quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert upload_jobs(db_conn) == 0 and google.requests == []
    assert quick.publishing.metadata(exported.id) is None


def test_approval_confirms_unknown_rights_without_upgrading_them(
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    db_conn: sqlite3.Connection,
) -> None:
    submit(quick, exported.id, answers(quick, exported.id))
    saved = quick.publishing.rights(exported.video_id)
    assert saved.status == rt.UNKNOWN and saved.user_confirmed and saved.reviewed_on
    assert saved.creator == "someone" and not saved.evidence
    assert quick.publishing.choices(exported.id)[1]  # recorded as unverified and accepted
    review = quick.publishing.repo.latest_review(exported.id)
    assert review is not None and CONFIRMATION[:80] in review.note
    assert upload_jobs(db_conn) == 1


def test_confirmed_rights_are_left_as_the_owner_saved_them(
    quick: QuickUploadService, exported: ShortProject
) -> None:
    own_the_source(quick, exported)
    before = quick.publishing.rights(exported.video_id)
    submit(quick, exported.id, answers(quick, exported.id))
    assert quick.publishing.rights(exported.video_id) == before
    assert not quick.publishing.choices(exported.id)[1]


def test_a_changed_clip_is_reported_as_an_outdated_export(
    quick: QuickUploadService, exported: ShortProject, named: None
) -> None:
    ShortRepository(quick.youtube.conn).save_config(
        exported.id, replace(exported.config, end_s=exported.config.end_s - 1)
    )
    plan = quick.plan(exported.id, answers(quick, exported.id), CHANNEL)
    assert plan.export_outdated and "Export it again" in " ".join(plan.problems)


def test_no_channel_or_no_export_blocks_the_upload(
    quick: QuickUploadService, project: ShortProject, settings: Settings,
    db_conn: sqlite3.Connection, video: Video,
) -> None:  # fmt: skip
    missing = quick.plan(project.id, Choices(), CHANNEL)
    assert missing.details is None and "Export" in missing.problems[0]
    export(settings, db_conn, video, project)
    unknown = quick.plan(project.id, answers(quick, project.id), None)
    assert "channel is not known" in " ".join(unknown.problems)


def test_one_approval_uploads_exactly_what_was_shown_as_private(
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    db_conn: sqlite3.Connection,
    google: Google,
) -> None:
    choices = answers(quick, exported.id, title="  My   chosen title ")
    shown = quick.plan(exported.id, choices, CHANNEL).details
    assert shown is not None and shown.title == "My chosen title"
    job_id = submit(quick, exported.id, choices)
    assert job_id > 0 and upload_jobs(db_conn) == 1
    record = quick.youtube.records(exported.id)[0]
    assert record.status == yt.APPROVED and record.fingerprint == shown.fingerprint()
    assert google.count("POST", "/upload") == 0  # the worker sends, not the button
    assert quick.publishing.readiness(exported.id).status == rd.READY
    review = quick.publishing.repo.latest_review(exported.id)
    assert review is not None and review.status == sf.STATUS_MANUAL
    finished = quick.youtube.run_upload(record.id)
    assert finished.status == yt.UPLOADED
    body = json.loads(next(b for m, p, _, b in google.requests if p.startswith("/upload")))
    assert body["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
    assert body["snippet"]["title"] == shown.title
    assert body["snippet"]["description"] == shown.description
    assert body["snippet"]["tags"] == list(shown.tags)


def test_a_chosen_public_upload_is_sent_as_public(
    quick: QuickUploadService, exported: ShortProject, named: None, google: Google
) -> None:
    choices = answers(quick, exported.id, visibility="public")
    shown = quick.plan(exported.id, choices, CHANNEL).details
    assert shown is not None and shown.visibility == "public"
    submit(quick, exported.id, choices)
    finished = quick.youtube.run_upload(quick.youtube.records(exported.id)[0].id)
    assert finished.status == yt.UPLOADED
    body = json.loads(next(b for m, p, _, b in google.requests if p.startswith("/upload")))
    assert body["status"]["privacyStatus"] == "public"


MINE = "UC" + "m" * 22


def test_only_the_owners_channel_may_receive_the_upload(
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    db_conn: sqlite3.Connection,
    google: Google,
) -> None:
    choices = answers(quick, exported.id)
    quick.youtube.settings = quick.youtube.settings.model_copy(update={"youtube_channel_id": MINE})
    plan = quick.plan(exported.id, choices, CHANNEL)
    assert "not your channel" in " ".join(plan.problems)
    with pytest.raises(PublishError, match="not your channel"):
        quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert upload_jobs(db_conn) == 0 and google.requests == []
    google.channel = {"id": MINE, "snippet": {"title": "Mine"}}
    own = quick.plan(exported.id, choices, (MINE, "Mine"))
    assert own.problems == ()
    quick.submit(exported.id, choices, (MINE, "Mine"), own.fingerprint)
    assert upload_jobs(db_conn) == 1


def test_the_worker_sends_nothing_to_another_channel(
    quick: QuickUploadService, exported: ShortProject, named: None, google: Google
) -> None:
    submit(quick, exported.id, answers(quick, exported.id))  # approved before the limit was set
    quick.youtube.settings = quick.youtube.settings.model_copy(update={"youtube_channel_id": MINE})
    record = quick.youtube.records(exported.id)[0]
    with pytest.raises(UploadNotApprovedError, match="not your channel"):
        quick.youtube.run_upload(record.id)
    assert google.count("POST", "/upload") == 0


@pytest.mark.parametrize("value", ["IftyEdits", "UC123", "UC" + "a" * 23])
def test_a_mistyped_channel_id_is_rejected(value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(youtube_channel_id=value)


def test_details_that_differ_from_the_screen_are_refused(
    quick: QuickUploadService, exported: ShortProject, named: None, db_conn: sqlite3.Connection
) -> None:
    before = answers(quick, exported.id)
    shown = quick.plan(exported.id, before, CHANNEL).fingerprint
    after = replace(before, description="Changed in the same click")
    with pytest.raises(UploadNotApprovedError, match="changed"):
        quick.submit(exported.id, after, CHANNEL, shown)
    with pytest.raises(UploadNotApprovedError):
        quick.submit(exported.id, before, CHANNEL, "")
    assert upload_jobs(db_conn) == 0
    assert_nothing_saved(quick, exported)


def test_a_rewritten_export_file_is_refused(
    quick: QuickUploadService, exported: ShortProject, named: None, db_conn: sqlite3.Connection
) -> None:
    choices = answers(quick, exported.id)
    plan = quick.plan(exported.id, choices, CHANNEL)
    render = quick.publishing.latest_export(exported.id)
    assert render is not None and render.output_path is not None
    render.output_path.write_bytes(b"y" * 100)  # same size, different content
    with pytest.raises(UploadNotApprovedError, match="changed"):
        quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert upload_jobs(db_conn) == 0


def test_a_different_connected_channel_is_refused(
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    db_conn: sqlite3.Connection,
    google: Google,
) -> None:
    choices = answers(quick, exported.id)
    plan = quick.plan(exported.id, choices, CHANNEL)
    google.channel = {"id": "UCother", "snippet": {"title": "Someone else"}}
    with pytest.raises(UploadNotApprovedError, match="differ"):
        quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert upload_jobs(db_conn) == 0 and google.count("POST", "/upload") == 0
    assert [r.status for r in quick.youtube.records(exported.id)] == [yt.CANCELLED]


def test_open_content_flags_are_never_replaced_silently(
    quick: QuickUploadService, exported: ShortProject, named: None, db_conn: sqlite3.Connection
) -> None:
    flag = sf.SafetyFlag(
        key="k1",
        category="harassment",
        severity="high",
        certainty=sf.EVIDENCE,
        explanation="Insult.",
        excerpt="idiot",
        start_s=1.0,
        end_s=2.0,
    )
    quick.publishing.repo.add_review(
        exported.id,
        status=sf.STATUS_OK,
        risk_level=sf.risk_level((flag,)),
        model="m",
        context_hash="an-older-version-of-the-clip",
        flags=(flag,),
        summary="One insult.",
        notes=(),
        note="",
    )
    choices = answers(quick, exported.id)
    plan = quick.plan(exported.id, choices, CHANNEL)
    assert "open flag" in " ".join(plan.problems)
    with pytest.raises(PublishError):
        quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert upload_jobs(db_conn) == 0
    assert len(quick.publishing.repo.reviews(exported.id)) == 1


def test_queued_and_repeated_uploads_need_care(
    quick: QuickUploadService, exported: ShortProject, named: None, db_conn: sqlite3.Connection
) -> None:
    again = answers(quick, exported.id)
    submit(quick, exported.id, again)
    queued = quick.plan(exported.id, again, CHANNEL)
    assert "already queued" in " ".join(queued.problems)
    quick.youtube.run_upload(quick.youtube.records(exported.id)[0].id)
    repeat = quick.plan(exported.id, again, CHANNEL)
    assert repeat.uploaded_before and "already uploaded" in " ".join(repeat.problems)
    submit(quick, exported.id, replace(again, upload_again=True))
    assert upload_jobs(db_conn) == 2


def test_daily_limit_blocks_before_anything_is_saved(
    quick: QuickUploadService, exported: ShortProject, named: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(quick.youtube, "limit_problem", lambda: "Daily limit reached.")
    choices = answers(quick, exported.id)
    plan = quick.plan(exported.id, choices, CHANNEL)
    assert "Daily limit reached." in plan.problems
    with pytest.raises(PublishError):
        quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert_nothing_saved(quick, exported)


def test_confirmed_rights_cover_the_next_short_of_the_same_video(
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    settings: Settings,
    db_conn: sqlite3.Connection,
    video: Video,
) -> None:
    submit(quick, exported.id, answers(quick, exported.id))
    second = ShortRepository(db_conn).create_project(
        video.id, "k2", "Second part", 0.0, 20.0, exported.config
    )
    export(settings, db_conn, video, second)
    first = quick.publishing.rights(video.id)
    submit(quick, second.id, answers(quick, second.id))
    assert quick.publishing.rights(video.id) == first
    assert upload_jobs(db_conn) == 2


def test_saved_text_is_offered_instead_of_a_draft(
    quick: QuickUploadService, exported: ShortProject
) -> None:
    quick.publishing.edit_metadata(exported.id, selected_title="Saved title")
    assert quick.defaults(exported.id).title == "Saved title"
    assert quick.defaults(exported.id).description  # filled from the draft


def test_approval_is_refused_until_every_quality_check_is_ticked(
    quick: QuickUploadService, exported: ShortProject, named: None, google: Google
) -> None:
    for ticked in ((), tuple(rd.QC_CHECKS)[:-1]):
        choices = answers(quick, exported.id, qc_confirmed=ticked)
        plan = quick.plan(exported.id, choices, CHANNEL)
        with pytest.raises(PublishError, match="Tick every quality check"):
            quick.submit(exported.id, choices, CHANNEL, plan.fingerprint)
    assert quick.youtube.records(exported.id) == []


# ------------------------------------------------ quality checks and the day boundary


def test_upload_is_refused_until_both_saved_checks_exist_and_survive_a_restart(
    quick: QuickUploadService,
    settings: Settings,
    db_conn: sqlite3.Connection,
    video: Video,
    project: ShortProject,
    google: Google,
) -> None:
    from iftyedits.services.quality_review import QualityReviewService
    from iftyedits.storage.db import open_database

    render_id = export(settings, db_conn, video, project, checked=False)
    quick.publishing.save_rights(project.video_id, NAMED, confirmed=True)
    choices = answers(quick, project.id)
    plan = quick.plan(project.id, choices, CHANNEL)
    assert "audio, picture" in " ".join(plan.problems)
    with pytest.raises(PublishError):
        quick.submit(project.id, choices, CHANNEL, plan.fingerprint)
    reviews = QualityReviewService(db_conn, settings)
    reviews.repo.save(render_id, "audio", True, {})
    assert "not done yet: picture" in " ".join(quick.plan(project.id, choices, CHANNEL).problems)
    reviews.repo.save(render_id, "picture", False, {"problems": ["soft"]})  # measured, still saved
    assert not any("checks" in p for p in quick.plan(project.id, choices, CHANNEL).problems)
    reopened = open_database(settings.db_path)  # a restart: new connection, same file
    try:
        assert QualityReviewService(reopened, settings).missing(render_id) == []
    finally:
        reopened.close()
    assert upload_jobs(db_conn) == 0 and google.requests == []


def test_a_new_export_needs_its_own_checks(
    quick: QuickUploadService,
    settings: Settings,
    db_conn: sqlite3.Connection,
    video: Video,
    project: ShortProject,
) -> None:
    export(settings, db_conn, video, project)  # checked
    quick.publishing.save_rights(project.video_id, NAMED, confirmed=True)
    assert not any(
        "checks" in p for p in quick.plan(project.id, answers(quick, project.id), CHANNEL).problems
    )
    export(settings, db_conn, video, project, checked=False)  # a newer export
    assert any(
        "checks" in p for p in quick.plan(project.id, answers(quick, project.id), CHANNEL).problems
    )


def test_rights_expiry_uses_the_owners_local_day(
    quick: QuickUploadService,
    settings: Settings,
    db_conn: sqlite3.Connection,
    video: Video,
    project: ShortProject,
) -> None:
    from datetime import UTC, datetime

    export(settings, db_conn, video, project)
    quick.publishing.save_rights(
        project.video_id, replace(NAMED, expires_on="2026-12-14"), confirmed=True
    )
    # 22:30 UTC on the 14th is already the 15th in Karachi, where the permission has lapsed.
    quick.youtube._now = lambda: datetime(2026, 12, 14, 22, 30, tzinfo=UTC)
    quick.youtube.settings = settings.model_copy(update={"timezone": "Asia/Karachi"})
    assert "expired on 2026-12-14" in " ".join(
        quick.plan(project.id, answers(quick, project.id), CHANNEL).problems
    )
    quick.youtube.settings = settings.model_copy(update={"timezone": "UTC"})
    assert "expired" not in " ".join(
        quick.plan(project.id, answers(quick, project.id), CHANNEL).problems
    )
