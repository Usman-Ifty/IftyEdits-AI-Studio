# ruff: noqa: F811
"""The Upload screen: nothing preselected, and one click approves exactly what was shown."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.element_tree import Selectbox

from iftyedits.adapters.youtube import TokenStore
from iftyedits.config import Settings
from iftyedits.core import rights as rt
from iftyedits.core import youtube as yt
from iftyedits.storage.db import open_database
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


def _approve(app: AppTest) -> object:
    return next(b for b in app.button if b.label == "Approve and upload")


def _box(app: AppTest, label: str) -> Selectbox[Any]:
    return next(b for b in app.selectbox if b.label == label)


def _records(settings: Settings, project_id: int) -> list[str]:
    conn = open_database(settings.db_path)
    try:
        return [r.status for r in YouTubeRepository(conn).list_for_project(project_id)]
    finally:
        conn.close()


def _answer(app: AppTest) -> None:
    _box(app, "May you use this video?").set_value(rt.ORIGINAL).run()
    next(t for t in app.text_input if t.label == "Creator / channel").set_value("me").run()
    next(c for c in app.checkbox if c.label.startswith("These rights details")).check().run()
    next(r for r in app.radio if r.label == "Is this video made for kids?").set_value(
        "not_for_kids"
    ).run()
    next(c for c in app.checkbox if c.label.startswith("I watched this whole video")).check().run()


def test_empty_state_without_exports(app_env: None) -> None:
    app = _page("upload.py").run()
    assert not app.exception
    assert any("Nothing to upload yet" in m.value for m in app.markdown)


def test_without_a_connection_it_offers_setup_only(seeded: int) -> None:
    app = _page("upload.py").run()
    assert not app.exception
    assert any("Not set up" in m.value for m in app.markdown)
    assert not any(b.label == "Approve and upload" for b in app.button)


def test_nothing_is_answered_for_the_owner(seeded: int, signed_in: Google) -> None:
    app = _page("upload.py").run()
    assert not app.exception
    assert next(r for r in app.radio if r.label.startswith("Is this video")).value is None
    assert next(r for r in app.radio if r.label == "Visibility").value == "private"
    assert _box(app, "May you use this video?").value is None
    assert not any(c.value for c in app.checkbox)
    assert _approve(app).disabled  # type: ignore[attr-defined]
    assert any("My Channel" in m.value for m in app.markdown)
    assert any("Still needed" in i.value for i in app.info)


def test_one_click_queues_one_private_upload(
    seeded: int, signed_in: Google, settings: Settings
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
    seeded: int, signed_in: Google, settings: Settings
) -> None:
    app = _page("upload.py").run()
    _answer(app)
    next(t for t in app.text_input if t.label == "Title").set_value("Edited at the last moment")
    _approve(app).click().run()  # type: ignore[attr-defined]
    assert any("changed" in e.value for e in app.toast)
    assert _records(settings, seeded) == []
    _approve(app).click().run()  # type: ignore[attr-defined]
    assert _records(settings, seeded) == [yt.APPROVED]
