"""Audio panel: honest wording and a button that measures once per file version."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from iftyedits.core import audio_review as ar
from iftyedits.ui import audio_panel

CLEAN = ar.AudioReview(True, -20.0, -3.0, 0.5, 0.0, 10.0, ())
BAD = ar.AudioReview(
    True, -40.0, -3.0, 6.0, 1.5, 10.0, ("Very quiet: the average level is -40.0 dB.",)
)


def test_clean_result_never_claims_the_audio_is_good() -> None:
    assert "listen" in audio_panel.verdict(CLEAN)
    assert "Measured problems" in audio_panel.verdict(BAD)


def test_rows_say_silent_for_unmeasured_levels() -> None:
    rows = audio_panel.summary_rows(ar.AudioReview(True, None, None, 4.0, 4.0, 4.0, ("x",)))
    assert rows["Average level"] == "silent"
    assert rows["Silent at the start"] == "4.0 s"


def _script(path: str) -> None:  # runs inside AppTest
    from iftyedits.core import audio_review as arv
    from iftyedits.ui import audio_panel as panel

    saved: list[arv.AudioReview] = []

    def run() -> str:
        saved.append(arv.AudioReview(True, -40.0, -3.0, 6.0, 1.5, 10.0, ("Very quiet: test.",)))
        return ""

    panel.show("k", load=lambda: saved[-1] if saved else None, run=run)


def test_button_measures_and_shows_problems(tmp_path: Path) -> None:
    app = AppTest.from_function(_script, args=("x",), default_timeout=30).run()
    assert not app.exception
    assert not app.table  # nothing measured until asked
    assert any("not been checked" in c.value for c in app.caption)
    app.button[0].click().run()
    assert any("Very quiet" in w.value for w in app.warning)
    assert app.table
