"""The Zero Views Doctor and the experiment log render and behave honestly."""

from __future__ import annotations

from streamlit.testing.v1 import AppTest

from tests.unit.test_ui_publish import _page, app_env  # noqa: F401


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
