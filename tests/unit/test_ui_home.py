"""The Home page: paste a link, then see finished Shorts with an Upload button."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from iftyedits.config import Settings
from iftyedits.pipeline.jobs import PRODUCE_VIDEO, JobQueue
from iftyedits.storage.db import open_database
from tests.unit.test_ui_publish import _page, app_env, seeded  # noqa: F401

LINK = "https://www.youtube.com/live/abcdefghijk"


def _jobs(settings: Settings) -> list[str]:
    conn = open_database(settings.db_path)
    try:
        return [j.kind for j in JobQueue(conn).list_recent()]
    finally:
        conn.close()


def _failed_run(settings: Settings) -> None:
    conn = open_database(settings.db_path)
    try:
        queue = JobQueue(conn)
        job_id, _ = queue.enqueue_production({}, url=LINK)
        queue.claim("w")
        assert queue.fail(job_id, "This video is too long", worker_id="w")
    finally:
        conn.close()


def _get(app: AppTest, label: str) -> AppTest:
    return next(b for b in app.button if b.label == label).click().run()


@pytest.mark.usefixtures("app_env")
def test_an_empty_studio_offers_a_link_box_and_explains_ai() -> None:
    app = _page("home.py").run()
    assert not app.exception
    assert any("No Shorts yet" in m.value for m in app.markdown)
    assert any(e.label.startswith("Connect AI") for e in app.expander)
    assert any("ANTHROPIC_API_KEY=your-key" in c.value for c in app.code)
    assert any("generativelanguage.googleapis.com" in c.value for c in app.code)
    assert any("improve its products" in w.value for w in app.warning)


@pytest.mark.usefixtures("app_env")
def test_permission_is_required_before_anything_starts(settings: Settings) -> None:
    app = _page("home.py").run()
    app.text_input[0].set_value(LINK)
    _get(app, "Get Shorts")
    assert any("permission" in e.value and "#ie-toast-error" in e.value for e in app.toast)
    assert _jobs(settings) == []


@pytest.mark.usefixtures("app_env")
def test_a_stream_link_is_queued(settings: Settings) -> None:
    app = _page("home.py").run()
    app.text_input[0].set_value(LINK)
    app.checkbox[0].check()
    _get(app, "Get Shorts")
    assert not app.exception and not app.error
    assert _jobs(settings) == [PRODUCE_VIDEO]
    assert any("#ie-toast-success" in t.value for t in app.toast)


def test_finished_shorts_are_cards_with_actions(seeded: int) -> None:  # noqa: F811
    app = _page("home.py").run()
    assert not app.exception
    labels = [b.label for b in app.button]
    assert {"Watch", "Upload", "Edit"} <= set(labels)


@pytest.mark.usefixtures("app_env")
def test_an_older_failed_run_is_not_reported(settings: Settings) -> None:
    _failed_run(settings)
    app = _page("home.py").run()
    assert not app.exception and not app.error and not app.toast


@pytest.mark.usefixtures("app_env")
def test_a_failure_of_the_run_just_started_is_a_toast(settings: Settings) -> None:
    app = _page("home.py").run()
    app.text_input[0].set_value(LINK)
    app.checkbox[0].check()
    _get(app, "Get Shorts")
    conn = open_database(settings.db_path)
    try:
        queue = JobQueue(conn)
        job_id = queue.list_recent()[0].id
        queue.claim("w")
        assert queue.fail(job_id, "the stream is private", worker_id="w")
    finally:
        conn.close()
    app.run()
    assert not app.error
    assert any("the stream is private" in t.value for t in app.toast)
    app.run()
    assert not app.toast  # told once, not on every redraw


@pytest.mark.usefixtures("app_env")
def test_every_choice_has_a_preview_and_the_picked_ones_are_used(settings: Settings) -> None:
    app = _page("home.py").run()
    assert not app.exception
    assert any("drawn sample" in c.value for c in app.caption)
    _get(app, "Whole picture")
    _get(app, "Punchy")
    app.text_input[0].set_value(LINK)
    app.checkbox[0].check()
    _get(app, "Get Shorts")
    assert not app.exception and not any("Tick" in t.value for t in app.toast)
    conn = open_database(settings.db_path)
    try:
        payload = JobQueue(conn).list_recent()[0].payload
    finally:
        conn.close()
    assert "'full'" in str(payload) and "'punchy'" in str(payload)
