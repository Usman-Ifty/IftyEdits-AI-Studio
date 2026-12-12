"""Discover: audience reading, momentum, gaps and rights labels (pure functions)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from iftyedits.core import research as rs
from iftyedits.storage.analytics import TrackedVideo
from iftyedits.ui import research as show

NOW = datetime(2026, 12, 12, tzinfo=UTC)


def video(
    vid: str, title: str, views: int, channel: str = "c1", days: int = 4, **kw: object
) -> rs.Found:
    published = datetime(2026, 12, 12 - days, tzinfo=UTC).isoformat()
    return rs.Found(vid, title, channel, channel.upper(), published, views, **kw)  # type: ignore[arg-type]


def test_native_script_is_urdu_hindi() -> None:
    assert rs.audience(video("a", "یہ کیا ہوا؟", 10)) == rs.URDU_HINDI
    assert rs.audience(video("b", "यह क्या हुआ", 10)) == rs.URDU_HINDI


def test_roman_urdu_needs_two_marker_words() -> None:
    assert rs.audience(video("a", "Bhai ye kya tha gameplay", 10)) == rs.URDU_HINDI
    assert rs.audience(video("b", "Pakistan India match highlights", 10)) == rs.ENGLISH
    assert rs.audience(video("c", "Best gaming moments", 10)) == rs.ENGLISH


def test_split_always_has_both_groups() -> None:
    groups = rs.split_by_audience([video("a", "Best moments", 10)])
    assert set(groups) == {rs.ENGLISH, rs.URDU_HINDI}
    assert groups[rs.URDU_HINDI] == []


def test_rights_label_never_promises_reuse_is_safe() -> None:
    cc = rs.rights_label(video("a", "x", 1, license=rs.CREATIVE_COMMONS))
    std = rs.rights_label(video("b", "x", 1))
    assert "confirm" in cc.lower()
    assert "permission" in std.lower()


def test_momentum_is_relative_to_the_median_and_empty_safe() -> None:
    vids = [video("a", "x", 400), video("b", "x", 100), video("c", "x", 100)]
    rel = rs.momentum(vids, NOW)
    assert rel["a"] == 4.0
    assert rel["b"] == 1.0
    assert rs.momentum([], NOW) == {}
    assert rs.momentum([video("z", "x", 0)], NOW) == {}


def test_missing_date_gives_no_age() -> None:
    v = rs.Found("a", "t", "c", "C", "", 5)
    assert rs.age_days(v, NOW) is None
    assert show.audience_rows([v], NOW)[0]["Age (days)"] is None


def test_gaps_need_few_channels_and_faster_than_typical() -> None:
    fast = [video(f"f{i}", "Speedrun record attempt", 5000, "solo") for i in range(3)]
    slow = [video(f"s{i}", "Gameplay review", 50, f"ch{i}") for i in range(3)]
    found = rs.gaps(fast + slow, "gta", NOW)
    words = {g.word for g in found}
    assert "speedrun" in words
    assert "review" not in words
    assert show.gap_rows(found)[0]["Channels covering it"] == 1


def _tracked(vid: str, title: str, views: int | None, pct: float | None) -> TrackedVideo:
    base: dict[str, Any] = dict.fromkeys(TrackedVideo.__dataclass_fields__)
    base.update(video_id=vid, title=title, project_title="", views=views, avg_view_percent=pct)
    for k in ("source", "added_at", "category", "caption_config", "privacy", "published_at"):
        base[k] = ""
    base["traffic"] = ()
    return TrackedVideo(**base)


def test_audience_summary_counts_unrefreshed_videos_without_zeroing_them() -> None:
    from iftyedits.ui.analytics import audience_summary

    rows = audience_summary(
        [
            _tracked("a", "Best moments", 100, 60.0),
            _tracked("b", "Bhai ye kya tha", None, None),
            _tracked("c", "یہ کیا", 40, 50.0),
        ]
    )
    english, urdu = rows
    assert english["Total views"] == "100" and english["Median watched"] == "60%"
    assert urdu["Videos"] == "2" and urdu["Not yet refreshed"] == "1"
    assert urdu["Total views"] == "40"
