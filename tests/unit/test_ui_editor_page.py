"""Short editor page (headless AppTest): selection, state isolation, queueing, errors."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from iftyedits.config import Settings
from iftyedits.core.models import Video
from iftyedits.pipeline.jobs import RENDER_SHORT
from iftyedits.services.ingest import IngestService
from iftyedits.services.shorts import ShortService
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.shorts import KIND_EXPORT, KIND_PREVIEW, ShortRepository
from tests.clip_db_fakes import save_transcript
from tests.clip_fakes import new_analysis, podcast
from tests.conftest import MakeMedia

APP = Path(__file__).resolve().parents[2] / "app"


@pytest.fixture
def app_env(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("IFTYEDITS_HOME", str(home))
    monkeypatch.setenv("IFTYEDITS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("IFTYEDITS_MODELS_DIR", str(settings.models_dir))
    yield


@pytest.fixture
def video(ingest: IngestService, make_media: MakeMedia) -> Video:
    return ingest.import_video(make_media("Show.mp4")).video


def _analyse(conn: sqlite3.Connection, video: Video) -> None:
    conn.execute("UPDATE videos SET duration_s = 400 WHERE id = ?", (video.id,))
    conn.commit()
    transcript_id = save_transcript(conn, video, podcast())
    ClipRepository(conn).save(new_analysis(video.sha256, video.id, transcript_id))


def _run() -> AppTest:
    app = AppTest.from_file(str(APP / "views" / "editor.py"), default_timeout=60)
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    return app


def _button(app: AppTest, label: str) -> Any:
    return next(b for b in app.button if b.label == label)


def test_no_suggestions_shows_guidance(app_env: None) -> None:
    app = _run()
    assert any("No clips yet" in i.value for i in app.info)


def test_page_opens_a_project_and_leaves_the_suggestion_unchanged(
    app_env: None, db_conn: sqlite3.Connection, video: Video
) -> None:
    _analyse(db_conn, video)
    candidates = ClipRepository(db_conn).candidates(
        ClipRepository(db_conn).current(video.id).id  # type: ignore[union-attr]
    )
    before = [(c.start_s, c.end_s) for c in candidates]
    app = _run()
    projects = ShortRepository(db_conn).list_projects(video.id)
    assert len(projects) == 1 and projects[0].candidate_key == candidates[0].key
    assert [b.label for b in app.button if b.label == "Export Short"]
    after = ClipRepository(db_conn).candidates(candidates[0].analysis_id)
    assert [(c.start_s, c.end_s) for c in after] == before


def test_export_button_queues_exactly_one_job_even_when_pressed_twice(
    app_env: None, db_conn: sqlite3.Connection, video: Video
) -> None:
    _analyse(db_conn, video)
    app = _run()
    _button(app, "Export Short").click()
    app.run()
    _button(app, "Export Short").click()
    app.run()
    jobs = db_conn.execute("SELECT count(*) FROM jobs WHERE kind = ?", (RENDER_SHORT,)).fetchone()
    assert jobs[0] == 1
    renders = db_conn.execute("SELECT status, kind FROM short_renders").fetchall()
    assert [tuple(r) for r in renders] == [("queued", "export")]


def test_other_pages_still_render_after_editor_added(app_env: None, video: Video) -> None:
    for page in ("overview.py", "library.py", "clips.py", "jobs.py"):
        app = AppTest.from_file(str(APP / "views" / page), default_timeout=60)
        app.run()
        assert not app.exception, (page, [e.value for e in app.exception])


def test_split_layout_is_saved_and_a_hidden_crop_survives(
    app_env: None, db_conn: sqlite3.Connection, video: Video
) -> None:
    _analyse(db_conn, video)
    app = _run()
    next(s for s in app.slider if s.label == "Left to right").set_value(80)
    app.run()
    next(r for r in app.radio if r.label == "View").set_value("split")
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    assert not [s for s in app.slider if s.label == "Left to right"]
    next(s for s in app.selectbox if s.label == "Language").set_value("english")
    app.run()
    _button(app, "Save").click()
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    saved = ShortRepository(db_conn).list_projects(video.id)[0].config
    assert saved.layout == "split" and saved.facecam == (0.7, 0.0, 0.3, 0.35)
    assert saved.crop_position == 0.8 and saved.caption_language == "english"
    assert saved.captions.position == 0.5
    next(r for r in app.radio if r.label == "View").set_value("crop")
    app.run()
    assert next(s for s in app.slider if s.label == "Left to right").value == 80
    _button(app, "Save").click()
    app.run()
    back = ShortRepository(db_conn).list_projects(video.id)[0].config
    assert back.layout == "crop" and back.crop_position == 0.8 and back.facecam is None
    assert back.captions.position == 0.68


def test_a_part_of_the_short_gets_its_own_view_and_is_saved(
    app_env: None, db_conn: sqlite3.Connection, video: Video
) -> None:
    _analyse(db_conn, video)
    app = _run()
    _button(app, "Change the view from the preview time").click()
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    next(s for s in app.slider if s.label == "Move left or right").set_value(90)
    app.run()
    next(n for n in app.number_input if n.label == "To (s)").set_value(4.0)
    app.run()
    next(s for s in app.slider if s.label == "Preview at (s)").set_value(10.0)
    app.run()
    _button(app, "Change the view from the preview time").click()
    app.run()
    [s for s in app.selectbox if s.label == "Show"][1].set_value("full")
    app.run()
    _button(app, "Save").click()
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    saved = ShortRepository(db_conn).list_projects(video.id)[0].config
    first, second = saved.view_changes
    assert (first.start_s - saved.start_s, first.end_s - saved.start_s) == (1.5, 4.0)
    assert (first.layout, first.position) == ("crop", 0.9)
    assert (second.start_s - saved.start_s, second.layout) == (10.0, "full")
    next(b for b in app.button if b.label == "Remove").click()
    app.run()
    _button(app, "Save").click()
    app.run()
    left = ShortRepository(db_conn).list_projects(video.id)[0].config.view_changes
    assert left == (second,)


def test_overlapping_view_changes_cannot_be_saved(
    app_env: None, db_conn: sqlite3.Connection, video: Video
) -> None:
    _analyse(db_conn, video)
    app = _run()
    add = "Change the view from the preview time"
    _button(app, add).click()
    app.run()
    next(s for s in app.slider if s.label == "Preview at (s)").set_value(10.0)
    app.run()
    _button(app, add).click()
    app.run()
    next(n for n in app.number_input if n.label == "To (s)").set_value(12.0)
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    assert _button(app, "Save").disabled and _button(app, "Export Short").disabled


def _preview_at(app: AppTest) -> object:
    return next(s for s in app.slider if s.label == "Preview at (s)").value


def test_the_preview_follows_the_view_being_changed(
    app_env: None,
    db_conn: sqlite3.Connection,
    video: Video,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picture = tmp_path / "still.png"
    Image.new("RGB", (1280, 720), "#224466").save(picture)
    monkeypatch.setattr(ShortService, "still", lambda *_: picture)  # stands in for FFmpeg
    _analyse(db_conn, video)
    app = _run()
    _button(app, "Change the view from the preview time").click()
    app.run()
    next(s for s in app.slider if s.label == "Preview at (s)").set_value(10.0)
    app.run()
    assert any("usual view" in m.value for m in app.markdown)
    # editing the stretch (1.5s to 6.5s) brings the preview back inside it
    next(s for s in app.slider if s.label == "Move left or right").set_value(20)
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    assert _preview_at(app) == 1.5
    assert any("changed view" in m.value for m in app.markdown)
    # a moment already inside the stretch is left alone
    next(s for s in app.slider if s.label == "Preview at (s)").set_value(4.0)
    app.run()
    next(s for s in app.slider if s.label == "Move left or right").set_value(30)
    app.run()
    assert _preview_at(app) == 4.0
    next(n for n in app.number_input if n.label == "From (s)").set_value(5.0)
    app.run()
    assert _preview_at(app) == 5.0
    # editing the usual view moves the preview to the nearest moment outside every stretch
    next(s for s in app.slider if s.label == "Left to right").set_value(70)
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    assert _preview_at(app) == 4.5
    assert any("usual view" in m.value for m in app.markdown)


def test_the_preview_video_sits_above_the_export_and_says_when_it_is_old(
    app_env: None, db_conn: sqlite3.Connection, video: Video, tmp_path: Path
) -> None:
    _analyse(db_conn, video)
    app = _run()
    repo = ShortRepository(db_conn)
    project = repo.list_projects(video.id)[0]
    for kind in (KIND_EXPORT, KIND_PREVIEW):
        config = project.config
        digest = config.config_hash(video_sha256=video.sha256, kind=kind, has_audio=True)
        render = repo.create_render(project.id, kind, digest, config)
        repo.mark_running(render.id)
        out = tmp_path / f"{kind}.mp4"
        out.write_bytes(b"not really a video")
        repo.mark_succeeded(
            render.id,
            output_path=out,
            width=1080,
            height=1920,
            duration_s=20.0,
            size_bytes=18,
            has_audio=True,
            encoder="libx264",
        )
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    headings = [m.value for m in app.markdown if m.value in ("**Preview video**", "**Your Short**")]
    assert headings == ["**Preview video**", "**Your Short**"]
    assert not any("earlier settings" in c.value for c in app.caption)
    next(s for s in app.slider if s.label == "Left to right").set_value(80)
    app.run()
    old = [c.value for c in app.caption if "earlier settings" in c.value]
    assert len(old) == 2 and "Press Preview video" in old[0] and "Press Export Short" in old[1]


def test_the_time_frame_slider_sets_the_seconds_and_the_preview_follows(
    app_env: None,
    db_conn: sqlite3.Connection,
    video: Video,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picture = tmp_path / "still.png"
    Image.new("RGB", (1280, 720), "#224466").save(picture)
    monkeypatch.setattr(ShortService, "still", lambda *_: picture)  # stands in for FFmpeg
    _analyse(db_conn, video)
    app = _run()
    _button(app, "Change the view from the preview time").click()
    app.run()

    def frame() -> Any:
        return next(s for s in app.slider if s.label == "Time frame (s)")

    def seconds(label: str) -> object:
        return next(n for n in app.number_input if n.label == label).value

    assert tuple(frame().value) == (1.5, 6.5)
    frame().set_range(8.0, 12.3)
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    assert (seconds("From (s)"), seconds("To (s)")) == (8.0, 12.3)
    assert _preview_at(app) == 8.0
    frame().set_range(8.0, 15.0)  # the end moved: its last moment is shown
    app.run()
    assert _preview_at(app) == 14.5
    frame().set_range(15.0, 15.0)  # handles together: the shortest stretch is kept
    app.run()
    assert tuple(frame().value) == (15.0, 15.5)
    next(n for n in app.number_input if n.label == "From (s)").set_value(10.0)
    app.run()
    assert tuple(frame().value) == (10.0, 15.5)
    _button(app, "Save").click()
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    saved = ShortRepository(db_conn).list_projects(video.id)[0].config
    (change,) = saved.view_changes
    assert (change.start_s - saved.start_s, change.end_s - saved.start_s) == (10.0, 15.5)


def test_play_video_makes_a_video_of_unsaved_changes_and_replaces_a_stale_one(
    app_env: None,
    db_conn: sqlite3.Connection,
    video: Video,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picture = tmp_path / "still.png"
    Image.new("RGB", (1280, 720), "#224466").save(picture)
    monkeypatch.setattr(ShortService, "still", lambda *_: picture)  # stands in for FFmpeg
    _analyse(db_conn, video)
    app = _run()
    repo = ShortRepository(db_conn)
    project = repo.list_projects(video.id)[0]

    def renders() -> list[str]:
        return [r.status for r in repo.list_renders(project.id, KIND_PREVIEW)]

    assert renders() == []  # nothing is made while only the picture is shown
    next(c for c in app.segmented_control if c.label == "Preview as").set_value("Play video")
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    assert renders() == ["queued"]
    app.run()
    assert renders() == ["queued"]  # the same settings are asked for once
    next(s for s in app.slider if s.label == "Left to right").set_value(80)
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    assert renders() == ["queued", "cancelled"]  # newest first
    newest = repo.list_renders(project.id, KIND_PREVIEW)[0]
    assert newest.config.crop_position == 0.8
    assert repo.list_projects(video.id)[0].config == project.config  # nothing was saved

    repo.mark_running(newest.id)
    out = tmp_path / "preview.mp4"
    out.write_bytes(b"not really a video")
    repo.mark_succeeded(
        newest.id,
        output_path=out,
        width=540,
        height=960,
        duration_s=20.0,
        size_bytes=18,
        has_audio=True,
        encoder="libx264",
    )
    app.run()
    assert renders() == ["succeeded", "cancelled"]
    assert any(c.value.startswith("Your changes.") for c in app.caption)


def test_a_failed_video_is_not_remade_until_asked(
    app_env: None,
    db_conn: sqlite3.Connection,
    video: Video,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picture = tmp_path / "still.png"
    Image.new("RGB", (1280, 720), "#224466").save(picture)
    monkeypatch.setattr(ShortService, "still", lambda *_: picture)
    _analyse(db_conn, video)
    app = _run()
    repo = ShortRepository(db_conn)
    project = repo.list_projects(video.id)[0]
    next(c for c in app.segmented_control if c.label == "Preview as").set_value("Play video")
    app.run()
    repo.mark_failed(repo.list_renders(project.id)[0].id, "encoder broke")
    app.run()
    assert [r.status for r in repo.list_renders(project.id)] == ["failed"]
    _button(app, "Try again").click()
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    assert [r.status for r in repo.list_renders(project.id)] == ["queued", "failed"]
