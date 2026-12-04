"""The delete controls: choose, confirm, and only then move to the Trash."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from iftyedits.config import Settings
from iftyedits.services.deletion import DeletionService
from iftyedits.storage.db import open_database
from iftyedits.storage.shorts import ShortRepository
from iftyedits.ui import chrome
from tests.unit.test_ui_publish import _page, app_env, seeded  # noqa: F401


def _shorts(settings: Settings) -> int:
    conn = open_database(settings.db_path)
    try:
        return len(ShortRepository(conn).list_projects(1))
    finally:
        conn.close()


def _button(app: AppTest, label: str) -> AppTest:
    return next(b for b in app.button if b.label == label).click().run()


def test_a_short_is_deleted_from_home_only_after_confirming(
    settings: Settings,
    seeded: int,  # noqa: F811
) -> None:
    app = _page("home.py").run()
    _button(app, "Delete")
    assert not app.exception
    move = next(b for b in app.button if b.label == "Move to Trash")
    assert move.disabled and _shorts(settings) == 1

    def with_dialog_open() -> None:
        # a test run redraws the whole page, so the dialog is opened again in the same run
        next(b for b in app.button if b.label == "Delete").click()
        app.run()

    next(c for c in app.checkbox if c.label == "Yes, delete these").check()
    with_dialog_open()
    next(b for b in app.button if b.label == "Move to Trash").click()
    with_dialog_open()
    assert not app.exception
    assert _shorts(settings) == 0
    assert (settings.trash_path).is_dir()


def test_my_shorts_can_select_all_videos(settings: Settings, seeded: int) -> None:  # noqa: F811
    app = _page("exports.py").run()
    assert not app.exception
    start = next(b for b in app.button if b.label == "Delete selected")
    assert start.disabled
    next(c for c in app.checkbox if c.label == "Select all 1").check()
    app.run()
    _button(app, "Delete selected")
    assert not app.exception
    assert any("1 video and 1 Short" in m.value for m in app.markdown)
    assert _shorts(settings) == 1  # nothing moves before the box is ticked


@pytest.mark.parametrize(
    "page",
    [
        "home.py",
        "exports.py",
        "upload.py",
        "publish.py",
        "clip_editor.py",
        "library.py",
        "transcripts.py",
        "jobs.py",
        "overview.py",
        "analytics.py",
    ],
)
def test_pages_still_open_after_everything_is_deleted(
    settings: Settings,
    seeded: int,  # noqa: F811
    page: str,
) -> None:
    conn = open_database(settings.db_path)
    try:
        DeletionService(settings, conn).delete([1])
    finally:
        conn.close()
    app = _page(page)
    # what an open browser tab may still remember about the deleted items
    app.session_state[chrome.UPLOAD_PROJECT_KEY] = seeded
    app.session_state[chrome.PUBLISH_PROJECT_KEY] = seeded
    app.session_state["editor-target"] = (1, "k")
    app.run()
    assert not app.exception
