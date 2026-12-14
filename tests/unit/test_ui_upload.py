# ruff: noqa: F811
"""The Upload screen: only what YouTube asks, and one click approves exactly what was shown."""

from __future__ import annotations

import io
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.element_tree import Button

from iftyedits.adapters.youtube import TokenStore
from iftyedits.config import Settings
from iftyedits.core import readiness as rd
from iftyedits.core import rights as rt
from iftyedits.core import youtube as yt
from iftyedits.services.publishing import PublishingService
from iftyedits.services.quick_upload import CONFIRMATION
from iftyedits.services.shorts import ShortService, SourceInfo
from iftyedits.storage.db import open_database
from iftyedits.storage.shorts import KIND_EXPORT, ShortRepository
from iftyedits.storage.youtube import YouTubeRepository
from tests.unit.test_ui_publish import _page, app_env, seeded  # noqa: F401
from tests.unit.test_youtube import Google, google  # noqa: F401


@pytest.fixture
def signed_in(
    app_env: None, google: Google, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Google:
    client = tmp_path / "client.json"
    client.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "id",
                    "client_secret": "sec",
                    "auth_uri": f"{google.base}/auth",
                    "token_uri": f"{google.base}/token",
                }
            }
        )
    )
    token = tmp_path / "elsewhere" / "token.json"
    TokenStore(token).save(
        {"refresh_token": "r", "access_token": "a", "expires_at": 9e12, "scope": ""}
    )
    monkeypatch.setenv("IFTYEDITS_YOUTUBE_CLIENT_SECRETS", str(client))
    monkeypatch.setenv("IFTYEDITS_YOUTUBE_TOKEN_PATH", str(token))
    monkeypatch.setenv("IFTYEDITS_YOUTUBE_API_BASE", f"{google.base}/youtube/v3")
    monkeypatch.setenv("IFTYEDITS_YOUTUBE_UPLOAD_BASE", f"{google.base}/upload/youtube/v3")
    return google


@pytest.fixture
def named_source(seeded: int, settings: Settings) -> None:
    """The imported file gets a title and creator, as a downloaded link would have."""
    conn = open_database(settings.db_path)
    try:
        publishing = PublishingService(settings, conn, None)
        publishing.save_rights(
            publishing.project(seeded).video_id,
            rt.Rights(source_title="Show", creator="someone"),
            confirmed=False,
        )
        _save_checks(conn, seeded)
    finally:
        conn.close()


def _save_checks(conn: sqlite3.Connection, project_id: int) -> None:
    from iftyedits.storage.daily import QualityRepository
    from iftyedits.storage.shorts import KIND_EXPORT, ShortRepository

    render = ShortRepository(conn).list_renders(project_id, KIND_EXPORT)[0]
    quality = QualityRepository(conn)
    quality.save(render.id, "audio", True, {})
    quality.save(render.id, "picture", True, {})


def _approve(app: AppTest) -> object:
    return next(b for b in app.button if b.label == "Approve and upload")


def _records(settings: Settings, project_id: int) -> list[str]:
    conn = open_database(settings.db_path)
    try:
        return [r.status for r in YouTubeRepository(conn).list_for_project(project_id)]
    finally:
        conn.close()


def _answer(app: AppTest) -> None:
    next(r for r in app.radio if r.label == "Is this video made for kids?").set_value(
        "not_for_kids"
    ).run()
    _tick_quality_checks(app)


def _tick_quality_checks(app: AppTest) -> None:
    for label in rd.QC_CHECKS.values():
        next(c for c in app.checkbox if c.label == label).check()
    app.run()


def test_empty_state_without_exports(app_env: None) -> None:
    app = _page("upload.py").run()
    assert not app.exception
    assert any("Nothing to upload yet" in m.value for m in app.markdown)


def test_without_a_connection_it_offers_setup_only(seeded: int) -> None:
    app = _page("upload.py").run()
    assert not app.exception
    assert any("Not set up" in m.value for m in app.markdown)
    assert not any(b.label == "Approve and upload" for b in app.button)


def test_only_what_youtube_asks_and_the_audience_is_left_to_the_owner(
    seeded: int, signed_in: Google, named_source: None
) -> None:
    app = _page("upload.py").run()
    assert not app.exception
    assert next(r for r in app.radio if r.label.startswith("Is this video")).value is None
    assert next(r for r in app.radio if r.label == "Visibility").value == "private"
    assert [c.label for c in app.checkbox] == list(rd.QC_CHECKS.values())
    assert not any(c.value for c in app.checkbox)  # nothing is ticked for the owner
    assert not any(b.label == "May you use this video?" for b in app.selectbox)
    assert any(m.value == CONFIRMATION for m in app.markdown)
    assert any("Permission unknown" in c.value for c in app.caption)
    assert _approve(app).disabled  # type: ignore[attr-defined]
    assert any("My Channel" in m.value for m in app.markdown)
    assert any("made for kids" in i.value for i in app.info)
    assert not any(b.label == "Export it now" for b in app.button)


def test_public_is_chosen_for_each_upload_and_never_preselected(
    seeded: int, signed_in: Google, named_source: None, settings: Settings
) -> None:
    conn = open_database(settings.db_path)
    try:
        PublishingService(settings, conn, None).set_setting(seeded, "visibility", "public")
    finally:
        conn.close()
    app = _page("upload.py").run()
    choice = next(r for r in app.radio if r.label == "Visibility")
    assert choice.value == "private"
    assert not any("anyone can watch it" in w.value for w in app.warning)
    choice.set_value("public").run()
    assert not app.exception
    assert any("anyone can watch it" in w.value for w in app.warning)
    _answer(app)
    _approve(app).click().run()  # type: ignore[attr-defined]
    assert not app.exception and not app.error, [e.value for e in app.error]
    conn = open_database(settings.db_path)
    try:
        record = YouTubeRepository(conn).list_for_project(seeded)[0]
    finally:
        conn.close()
    assert record.details["visibility"] == "public" and record.status == yt.APPROVED


def test_an_outdated_export_offers_a_new_one(
    seeded: int,
    signed_in: Google,
    named_source: None,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    info = SourceInfo(1280, 720, 30.0, True, 20.0)  # the imported test file is not a real video
    monkeypatch.setattr(ShortService, "source_info", lambda *_: info)
    conn = open_database(settings.db_path)
    try:
        repo = ShortRepository(conn)
        project = repo.get_project(seeded)
        assert project is not None
        repo.save_config(seeded, replace(project.config, end_s=15.0))
    finally:
        conn.close()
    app = _page("upload.py").run()
    _answer(app)
    assert not app.exception
    assert _approve(app).disabled  # type: ignore[attr-defined]
    _button(app, "Export it now").click().run()
    assert not app.exception and not app.error, [e.value for e in app.error]
    conn = open_database(settings.db_path)
    try:
        newest = ShortRepository(conn).list_renders(seeded, KIND_EXPORT)[0]
    finally:
        conn.close()
    assert newest.active and newest.config.end_s == 15.0
    assert any("Exporting" in i.value for i in app.info)


def test_one_click_queues_one_private_upload(
    seeded: int, signed_in: Google, settings: Settings, named_source: None
) -> None:
    app = _page("upload.py").run()
    _answer(app)
    assert not app.exception
    assert not _approve(app).disabled, [i.value for i in app.info]  # type: ignore[attr-defined]
    _approve(app).click().run()  # type: ignore[attr-defined]
    assert not app.exception and not app.error, [e.value for e in app.error]
    assert _records(settings, seeded) == [yt.APPROVED]
    assert signed_in.count("POST", "/upload") == 0
    assert not any(b.label == "Approve and upload" for b in app.button)


def test_a_change_made_in_the_same_click_is_shown_again_first(
    seeded: int, signed_in: Google, settings: Settings, named_source: None
) -> None:
    app = _page("upload.py").run()
    _answer(app)
    next(t for t in app.text_input if t.label == "Title").set_value("Edited at the last moment")
    _approve(app).click().run()  # type: ignore[attr-defined]
    assert any("changed" in e.value for e in app.toast)
    assert _records(settings, seeded) == []
    _approve(app).click().run()  # type: ignore[attr-defined]
    assert _records(settings, seeded) == [yt.APPROVED]


@pytest.fixture
def stills(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stands in for FFmpeg."""
    picture = settings.derived_dir / "still.png"
    picture.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1280, 720), "#224466").save(picture)
    monkeypatch.setattr(ShortService, "still", lambda *_: picture)


def _button(app: AppTest, label: str) -> Button:
    return next(b for b in app.button if b.label == label)


def test_the_paid_picture_button_is_off_without_a_key(seeded: int, signed_in: Google) -> None:
    app = _page("upload.py").run()
    assert not app.exception
    assert _button(app, "Draw with Gemini (paid)").disabled
    assert any("Gemini pictures are off" in c.value for c in app.caption)
    assert not any(r.label == "Thumbnail to send with the upload" for r in app.radio)


def test_a_made_thumbnail_is_shown_and_goes_with_the_approval(
    seeded: int, signed_in: Google, settings: Settings, stills: None, named_source: None
) -> None:
    app = _page("upload.py").run()
    _answer(app)
    next(t for t in app.text_input if t.label == "Headline (optional)").set_value("My words")
    _button(app, "Make free thumbnail").click().run()
    assert not app.exception and not app.error, [e.value for e in app.error]
    picked = next(r for r in app.radio if r.label == "Thumbnail to send with the upload")
    assert str(picked.value).startswith("design-")
    _approve(app).click().run()  # type: ignore[attr-defined]
    assert not app.exception and not app.error, [e.value for e in app.error]
    conn = open_database(settings.db_path)
    try:
        details = YouTubeRepository(conn).list_for_project(seeded)[0].details
    finally:
        conn.close()
    assert details["thumbnail_name"] == picked.value and len(details["thumbnail_sha256"]) == 64
    assert signed_in.count("POST", "/upload") == 0


def _png(colour: str = "#aa2200") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (720, 1280), colour).save(buffer, "PNG")
    return buffer.getvalue()


def _picked(app: AppTest) -> str:
    return str(next(r for r in app.radio if r.label == "Thumbnail to send with the upload").value)


def test_an_own_picture_can_be_uploaded_and_goes_with_the_approval(
    seeded: int, signed_in: Google, settings: Settings, named_source: None
) -> None:
    app = _page("upload.py").run()
    _answer(app)
    app.file_uploader[0].set_value(("mine.png", _png(), "image/png")).run()
    assert not app.exception and not app.error, [e.value for e in app.error]
    first = _picked(app)
    assert first.startswith("own-")
    app.run()  # the same file is not added twice
    assert _picked(app) == first
    assert len(list((settings.derived_dir / "thumbnails").rglob("*.jpg"))) == 1
    _approve(app).click().run()  # type: ignore[attr-defined]
    assert not app.exception and not app.error, [e.value for e in app.error]
    conn = open_database(settings.db_path)
    try:
        details = YouTubeRepository(conn).list_for_project(seeded)[0].details
    finally:
        conn.close()
    assert details["thumbnail_name"] == first


def test_a_pasted_picture_is_kept_and_selected(
    seeded: int, signed_in: Google, settings: Settings
) -> None:
    app = _page("upload.py").run()
    app.chat_input[0].upload("image.png", _png(), "image/png").run()
    assert not app.exception and not app.error, [e.value for e in app.error]
    assert _picked(app).startswith("own-")
    app.chat_input[0].upload("image.png", _png("#0022aa"), "image/png").run()
    assert len(list((settings.derived_dir / "thumbnails").rglob("*.jpg"))) == 2
    assert _picked(app).startswith("own-")


def test_a_broken_picture_is_refused_with_a_message(
    seeded: int, signed_in: Google, settings: Settings
) -> None:
    app = _page("upload.py").run()
    app.file_uploader[0].set_value(("mine.png", b"not a picture", "image/png")).run()
    assert not app.exception
    assert any("opens correctly" in e.value for e in app.toast)
    assert not list((settings.derived_dir / "thumbnails").rglob("*.jpg"))


def _tiktok(app: AppTest) -> AppTest:
    return next(r for r in app.radio if r.label == "Upload to").set_value("TikTok").run()


def test_tiktok_needs_no_youtube_sign_in_and_offers_no_upload(seeded: int) -> None:
    app = _tiktok(_page("upload.py").run())
    assert not app.exception
    caption = next(a for a in app.text_area if a.label.startswith("Caption"))
    assert caption.value and "#Shorts" not in caption.value
    assert any(c.value == caption.value for c in app.code)
    assert any("press **Post** there" in m.value for m in app.markdown)
    assert not any(b.label == "Approve and upload" for b in app.button)


def test_tiktok_refuses_a_too_long_caption(seeded: int) -> None:
    app = _tiktok(_page("upload.py").run())
    caption = next(a for a in app.text_area if a.label.startswith("Caption"))
    caption.input("x" * 2201).run()
    assert any("too long" in e.value for e in app.error)


def test_tiktok_blocks_a_restricted_source(seeded: int, settings: Settings) -> None:
    conn = open_database(settings.db_path)
    try:
        publishing = PublishingService(settings, conn, None)
        publishing.save_rights(
            publishing.project(seeded).video_id,
            rt.Rights(status=rt.RESTRICTED, source_title="Show", creator="someone"),
            confirmed=False,
        )
    finally:
        conn.close()
    app = _tiktok(_page("upload.py").run())
    assert any("Do not post" in e.value for e in app.error)
    assert not any(a.label.startswith("Caption") for a in app.text_area)


def test_tiktok_names_the_account_to_post_to(seeded: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IFTYEDITS_TIKTOK_HANDLE", "@some.name")
    app = _tiktok(_page("upload.py").run())
    assert any("https://www.tiktok.com/@some.name" in m.value for m in app.markdown)


def test_approve_stays_off_until_every_quality_check_is_ticked(
    seeded: int, signed_in: Google, settings: Settings, named_source: None
) -> None:
    app = _page("upload.py").run()
    next(r for r in app.radio if r.label == "Is this video made for kids?").set_value(
        "not_for_kids"
    ).run()
    assert _approve(app).disabled  # type: ignore[attr-defined]
    labels = list(rd.QC_CHECKS.values())
    for label in labels[:-1]:
        next(c for c in app.checkbox if c.label == label).check()
    app.run()
    assert _approve(app).disabled  # type: ignore[attr-defined]
    next(c for c in app.checkbox if c.label == labels[-1]).check().run()
    assert not _approve(app).disabled  # type: ignore[attr-defined]


def test_upload_page_shows_and_saves_the_same_checks_as_the_daily_queue(
    seeded: int, signed_in: Google, settings: Settings
) -> None:
    from iftyedits.storage.daily import QualityRepository
    from iftyedits.storage.shorts import KIND_EXPORT, ShortRepository

    conn = open_database(settings.db_path)
    try:
        render_id = ShortRepository(conn).list_renders(seeded, KIND_EXPORT)[0].id
        app: AppTest = _page("upload.py").run()
        assert not app.exception
        assert any("has not been checked yet" in c.value for c in app.caption)
        # A result saved elsewhere (the Daily page, or before a restart) shows up here.
        QualityRepository(conn).save(
            render_id,
            "audio",
            False,
            {
                "has_audio": True,
                "mean_db": -40.0,
                "peak_db": -3.0,
                "silence_s": 6.0,
                "leading_silence_s": 1.5,
                "duration_s": 10.0,
                "problems": ["Very quiet: shared result."],
            },
        )
    finally:
        conn.close()
    app = _page("upload.py").run()
    assert any("Very quiet: shared result." in w.value for w in app.warning)
