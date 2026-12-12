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
