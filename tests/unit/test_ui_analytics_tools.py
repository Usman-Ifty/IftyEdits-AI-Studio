"""The Zero Views Doctor and the experiment log render and behave honestly."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from tests.unit.test_ui_publish import _page, app_env, seeded  # noqa: F401


def test_doctor_without_data_asks_for_a_refresh_and_lists_what_it_cannot_see(
    app_env: None,  # noqa: F811
) -> None:
    app = _page("analytics.py").run()
    assert not app.exception
    text = " ".join(e.value for e in [*app.error, *app.warning, *app.info])
    assert "No channel data has been read yet" in text
    assert "Not available through this integration" in " ".join(m.value for m in app.markdown)


def test_experiment_log_starts_empty_and_logs_a_short(app_env: None) -> None:  # noqa: F811
    app: AppTest = _page("analytics.py").run()
    assert not app.exception
    assert any("Day 1 of 14" in m.value for m in app.markdown)
    next(t for t in app.text_input if t.label == "YouTube video ID").set_value("VID42")
    next(b for b in app.button if b.label == "Log this Short").click().run()
    assert not app.exception
    assert any(s.label == "Record numbers for" for s in app.selectbox)
    assert not any("already logged" in e.value for e in app.error)


def test_discover_shows_saved_results_split_by_audience(app_env: None) -> None:  # noqa: F811
    import json
    from contextlib import closing

    from iftyedits.config import Settings
    from iftyedits.core import research as rs
    from iftyedits.storage.analytics import AnalyticsRepository
    from iftyedits.storage.db import open_database

    def vid(i: str, title: str, views: int, ch: str) -> rs.Found:
        return rs.Found(i, title, ch, ch.upper(), "2026-12-08T00:00:00Z", views, "youtube")

    found = (
        vid("a1", "Speedrun record attempt", 9000, "solo"),
        vid("a2", "Speedrun record attempt two", 8000, "solo"),
        vid("a3", "Speedrun record attempt three", 7000, "solo"),
        vid("u1", "Bhai ye kya tha gameplay", 500, "pk"),
        vid("u2", "یہ کیا ہوا", 400, "pk2"),
    )
    research = rs.Research("gta", "2026-12-01T00:00:00Z", False, True, found)
    with closing(open_database(Settings.from_env().db_path)) as conn:
        AnalyticsRepository(conn).save_research("gta", json.dumps(research.to_dict()))
    app = _page("research.py").run()
    assert not app.exception
    labels = [t.label for t in app.tabs]
    assert any(label.startswith("English / global (3)") for label in labels)
    assert any(label.startswith("Urdu / Hindi") and "(2)" in label for label in labels)
    text = " ".join(m.value for m in [*app.subheader, *app.caption])
    assert "Possible content gaps" in text
    assert "none is shown" in text  # search volume and competition are not invented


def test_daily_page_shows_items_and_approve_needs_a_finished_short(
    seeded: int,  # noqa: F811
) -> None:
    from contextlib import closing
    from datetime import UTC, datetime

    from iftyedits.config import Settings
    from iftyedits.storage.daily import DailyRepository
    from iftyedits.storage.db import open_database
    from iftyedits.storage.shorts import ShortRepository

    with closing(open_database(Settings.from_env().db_path)) as conn:
        project = ShortRepository(conn).get_project(seeded)
        assert project is not None
        DailyRepository(conn).add(
            datetime.now(UTC).date().isoformat(),
            project.video_id,
            "k",
            "A prepared Short",
            77.0,
            "why",
            project.id,
        )
    app = _page("daily.py").run()
    assert not app.exception
    assert any("A prepared Short" in m.value for m in app.markdown)
    approve = next(b for b in app.button if b.label == "Approve")
    assert approve.disabled  # still "Preparing", so it cannot be approved
    assert any("No background worker is running" in c.value for c in app.caption)


def test_settings_page_saves_a_valid_change_to_env_and_refuses_an_invalid_one(
    app_env: None,  # noqa: F811
    tmp_path: Path,
) -> None:
    import os

    home = Path(os.environ["IFTYEDITS_HOME"])
    app = _page("settings.py").run()
    assert not app.exception
    field = next(n for n in app.number_input if n.label == "Most suggestions per video")
    field.set_value(40)
    next(b for b in app.button if b.label == "Save settings").click().run()
    assert any("Saved to .env" in s.value for s in app.success)
    assert "IFTYEDITS_CLIP_MAX_CANDIDATES=40" in (home / ".env").read_text(encoding="utf-8")
    field = next(n for n in app.number_input if n.label == "Most suggestions per video")
    field.set_value(900)
    next(b for b in app.button if b.label == "Save settings").click().run()
    assert any("Not saved" in t.value for t in app.toast)
    assert "=900" not in (home / ".env").read_text(encoding="utf-8")


def _ready_item(seeded: int) -> int:  # noqa: F811
    from contextlib import closing
    from datetime import UTC, datetime

    from iftyedits.config import Settings
    from iftyedits.core import daily as dq
    from iftyedits.storage.daily import DailyRepository
    from iftyedits.storage.db import open_database
    from iftyedits.storage.shorts import ShortRepository

    with closing(open_database(Settings.from_env().db_path)) as conn:
        project = ShortRepository(conn).get_project(seeded)
        assert project is not None
        repo = DailyRepository(conn)
        item = repo.add(
            datetime.now(UTC).date().isoformat(),
            project.video_id,
            "k2",
            "Finished Short",
            80.0,
            "why",
            project.id,
        )
        assert item is not None
        row = conn.execute("SELECT id FROM short_renders ORDER BY id LIMIT 1").fetchone()
        assert row is not None
        repo.attach_render(item.id, int(row["id"]))
        repo.update(item.id, dq.READY, 0)
        return item.id


def test_daily_page_blocks_approval_until_quality_checks_are_saved(
    seeded: int,  # noqa: F811
) -> None:
    from contextlib import closing

    from iftyedits.config import Settings
    from iftyedits.storage.daily import DailyRepository, QualityRepository
    from iftyedits.storage.db import open_database

    item_id = _ready_item(seeded)
    app = _page("daily.py").run()
    assert not app.exception
    assert next(b for b in app.button if b.label == "Approve").disabled
    assert any(b.label == "Run quality checks" for b in app.button)
    assert any("Still to check before approval" in c.value for c in app.caption)
    with closing(open_database(Settings.from_env().db_path)) as conn:
        item = DailyRepository(conn).get(item_id)
        assert item is not None and item.render_id is not None
        quality = QualityRepository(conn)
        quality.save(item.render_id, "audio", True, {})
        quality.save(item.render_id, "picture", True, {})
    app = _page("daily.py").run()
    assert not next(b for b in app.button if b.label == "Approve").disabled
    assert any("Audio and picture checks are saved" in c.value for c in app.caption)


def test_daily_page_keeps_worker_problems_visible_without_a_toast(
    seeded: int,  # noqa: F811
) -> None:
    from contextlib import closing

    from iftyedits.config import Settings
    from iftyedits.services.daily_queue import EVENT_SOURCE, LAST_ERROR_KEY
    from iftyedits.storage.daily import EventRepository, SettingsRepository
    from iftyedits.storage.db import open_database

    with closing(open_database(Settings.from_env().db_path)) as conn:
        EventRepository(conn).add(EVENT_SOURCE, "error", "The renderer crashed")
        SettingsRepository(conn).set(LAST_ERROR_KEY, "2026-12-14T09:00:00 The renderer crashed")
    app = _page("daily.py").run()
    assert not app.exception
    assert any(
        "Last problem: 2026-12-14T09:00:00 The renderer crashed" in c.value for c in app.caption
    )
    assert any("Recent problems" in e.label for e in app.expander)


def test_settings_page_saves_the_timezone_and_refuses_an_unknown_one(
    app_env: None,  # noqa: F811
) -> None:
    import os

    home = Path(os.environ["IFTYEDITS_HOME"])
    app = _page("settings.py").run()
    field = next(t for t in app.text_input if t.label.startswith("Time zone"))
    field.set_value("Nowhere/Land")
    next(b for b in app.button if b.label == "Save settings").click().run()
    assert any("Not saved" in t.value for t in app.toast)
    assert (
        "Nowhere" not in (home / ".env").read_text(encoding="utf-8")
        if (home / ".env").exists()
        else True
    )
    field = next(t for t in app.text_input if t.label.startswith("Time zone"))
    field.set_value("Asia/Karachi")
    next(b for b in app.button if b.label == "Save settings").click().run()
    assert "IFTYEDITS_TIMEZONE=Asia/Karachi" in (home / ".env").read_text(encoding="utf-8")
