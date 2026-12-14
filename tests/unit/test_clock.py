"""One calendar day for the whole app: IFTYEDITS_TIMEZONE, midnight boundaries, bad names."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from iftyedits.config import Settings
from iftyedits.core import clock
from iftyedits.core import rights as rt
from iftyedits.services import settings_editor as ed
from iftyedits.services.youtube_upload import YouTubeUploadService
from tests.unit.test_ui_publish import _page, app_env  # noqa: F401

NIGHT = datetime(2026, 12, 14, 22, 30, tzinfo=UTC)  # the 15th in Karachi, still the 14th in UTC


def test_the_day_changes_at_local_midnight() -> None:
    assert clock.local_today(NIGHT, "UTC") == date(2026, 12, 14)
    assert clock.local_today(NIGHT, "Asia/Karachi") == date(2026, 12, 15)
    assert clock.local_today(NIGHT, "America/Los_Angeles") == date(2026, 12, 14)
    just_before = datetime(2026, 12, 14, 18, 59, 59, tzinfo=UTC)  # 23:59:59 in Karachi
    assert clock.local_today(just_before, "Asia/Karachi") == date(2026, 12, 14)
    assert clock.local_today(
        just_before.replace(second=59, minute=0, hour=19), "Asia/Karachi"
    ) == date(2026, 12, 15)


def test_the_start_of_day_is_local_midnight_as_utc() -> None:
    assert clock.day_start_utc(NIGHT, "UTC") == datetime(2026, 12, 14, tzinfo=UTC)
    assert clock.day_start_utc(NIGHT, "Asia/Karachi") == datetime(2026, 12, 14, 19, tzinfo=UTC)
    assert clock.day_start_utc(NIGHT, "America/Los_Angeles") == datetime(
        2026, 12, 14, 8, tzinfo=UTC
    )


def test_daylight_saving_days_are_still_one_calendar_day() -> None:
    # Clocks go forward in London on 2026-03-29: local midnight is still midnight, not 24 h before.
    moment = datetime(2026, 3, 29, 12, 0, tzinfo=UTC)
    assert clock.day_start_utc(moment, "Europe/London") == datetime(2026, 3, 29, 0, tzinfo=UTC)
    later = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
    assert clock.day_start_utc(later, "Europe/London") == datetime(2026, 3, 31, 23, tzinfo=UTC)


@pytest.mark.parametrize("name", ["Nowhere/Land", "", "   ", "../etc/passwd"])
def test_an_unknown_zone_falls_back_to_utc_and_says_so(name: str) -> None:
    assert clock.local_today(NIGHT, name) == date(2026, 12, 14)
    if name.strip():
        assert "counted in UTC" in clock.timezone_problem(name)
    else:
        assert clock.timezone_problem(name) == ""  # empty means the default, UTC


def test_a_bad_zone_in_the_environment_does_not_stop_the_app(tmp_path: Path) -> None:
    settings = Settings.from_env({"IFTYEDITS_TIMEZONE": "Nowhere/Land"}, tmp_path)
    assert settings.timezone == "Nowhere/Land"  # kept as written so it can be shown and fixed
    assert clock.timezone_problem(settings.timezone)


def test_settings_refuse_to_save_an_unknown_zone_but_accept_a_real_one(tmp_path: Path) -> None:
    with pytest.raises(ed.SettingsEditError, match="not known"):
        ed.save(tmp_path, {"timezone": "Nowhere/Land"})
    assert not (tmp_path / ".env").exists()
    ed.save(tmp_path, {"timezone": "Asia/Karachi"})
    assert "IFTYEDITS_TIMEZONE=Asia/Karachi" in (tmp_path / ".env").read_text()


def test_the_upload_limit_counts_from_local_midnight(
    settings: Settings, db_conn: sqlite3.Connection
) -> None:
    karachi = settings.model_copy(update={"timezone": "Asia/Karachi"})

    class Fixed(YouTubeUploadService):
        def __init__(self, cfg: Settings, now: datetime) -> None:
            self.settings = cfg
            self._now = lambda: now
            self.repo = _Started(db_conn)  # type: ignore[assignment]

    class _Started:
        def __init__(self, conn: sqlite3.Connection) -> None:
            self.since: list[str] = []

        def started_since(self, stamp: str) -> int:
            self.since.append(stamp)
            return 0

    service = Fixed(karachi, NIGHT)
    service.uploads_today()
    assert service.repo.since == [datetime(2026, 12, 14, 19, tzinfo=UTC).isoformat()]  # type: ignore[attr-defined]
    utc = Fixed(settings.model_copy(update={"timezone": "UTC"}), NIGHT)
    utc.uploads_today()
    assert utc.repo.since == [datetime(2026, 12, 14, tzinfo=UTC).isoformat()]  # type: ignore[attr-defined]


def test_permission_expires_on_the_local_calendar_day() -> None:
    rights = rt.Rights(
        status=rt.PERMISSION,
        user_confirmed=True,
        reviewed_on="2026-01-01",
        evidence="email",
        expires_on="2026-12-14",
    )
    assert rt.cleared_problem(rights, clock.local_today(NIGHT, "UTC")) == ""
    assert "expired" in rt.cleared_problem(rights, clock.local_today(NIGHT, "Asia/Karachi"))


def test_daily_and_settings_pages_explain_a_bad_zone(
    app_env: None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("IFTYEDITS_TIMEZONE", "Nowhere/Land")
    for page in ("daily.py", "settings.py"):
        app = _page(page).run()
        assert not app.exception
        assert any("counted in UTC" in w.value for w in app.warning), page
