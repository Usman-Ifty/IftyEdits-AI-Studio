# ruff: noqa: F811
"""Reach, upload time and topic research. A fake client stands in for Google; no real calls."""

from __future__ import annotations

import sqlite3
import urllib.parse
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from streamlit.testing.v1 import AppTest

from iftyedits.config import Settings
from iftyedits.core import reach as rc
from iftyedits.core import research as rs
from iftyedits.core.analytics import ANALYTICS_SCOPE
from iftyedits.core.errors import AnalyticsError, YouTubeUploadError
from iftyedits.services.analytics import AnalyticsService
from iftyedits.services.research import ResearchService
from iftyedits.services.youtube_upload import Connection
from iftyedits.storage.analytics import AnalyticsRepository
from iftyedits.storage.db import open_database
from iftyedits.ui import reach as show
from iftyedits.ui import research as research_show
from tests.unit.test_youtube import Google, google, make_client  # noqa: F401

APP = Path(__file__).resolve().parents[2] / "app"
CHANNEL = "UC123"


def table(names: list[str], *rows: list[object]) -> dict[str, Any]:
    return {"columnHeaders": [{"name": n} for n in names], "rows": list(rows)}


def item(
    video_id: str,
    title: str = "A video",
    *,
    channel: str = CHANNEL,
    channel_title: str = "Mine",
    views: int | None = 100,
    published: str = "2026-11-20T12:00:00Z",
    privacy: str = "public",
    licence: str = "youtube",
    tags: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "id": video_id,
        "snippet": {
            "channelId": channel,
            "channelTitle": channel_title,
            "title": title,
            "publishedAt": published,
            "tags": list(tags),
        },
        "status": {"privacyStatus": privacy, "license": licence},
        "statistics": {} if views is None else {"viewCount": str(views)},
    }


class FakeClient:
    def __init__(self) -> None:
        self.scopes = {ANALYTICS_SCOPE}
        self.videos: list[dict[str, Any]] = [item("aaaaaaaaaaa")]
        self.asked: list[tuple[str, str]] = []
        self.refused: set[str] = set()
        self.searched: list[tuple[str, str, bool, bool]] = []

    def granted_scopes(self) -> set[str]:
        return self.scopes

    def channel(self) -> tuple[str, str]:
        return CHANNEL, "Mine"

    def upload_ids(self, limit: int = 50) -> list[str]:
        return [v["id"] for v in self.videos][:limit]

    def video_list(self, ids: list[str]) -> dict[str, Any]:
        return {"items": [v for v in self.videos if v["id"] in ids]}

    def channel_report(
        self, start: str, end: str, metrics: str, *, dimensions: str, **more: Any
    ) -> dict[str, Any]:
        self.asked.append((dimensions, str(more.get("filters", ""))))
        if dimensions in self.refused:
            raise YouTubeUploadError("refused", "other")
        if dimensions == "day" and more.get("filters"):
            return table(["day", "views"], ["2026-11-20", 30], ["2026-11-21", 20])
        if dimensions == "day":
            names = ["day", "views", "engagedViews", "estimatedMinutesWatched", "subscribersGained"]
            return table(names, ["2026-11-20", 40, 30, 60.0, 1], ["2026-11-21", 10, 5, 30.0, 0])
        if dimensions == "day,insightTrafficSourceType":
            names = ["day", "insightTrafficSourceType", "views"]
            return table(
                names,
                ["2026-11-20", "SHORTS", 30],
                ["2026-11-20", "YT_CHANNEL", 10],
                ["2026-11-21", "RELATED_VIDEO", 4],
            )
        if dimensions == "subscribedStatus":
            return table(["subscribedStatus", "views"], ["UNSUBSCRIBED", 49], ["SUBSCRIBED", 1])
        if dimensions == "country":
            return table(["country", "views"], ["US", 20], ["PK", 5])
        return table(["insightTrafficSourceDetail", "views"], ["gta 6 funny", 3])

    def traffic_report(self, video_id: str, start: str, end: str) -> dict[str, Any]:
        return table(["insightTrafficSourceType", "views"], ["SHORTS", 40], ["YT_CHANNEL", 10])

    def search_videos(
        self, words: str, after: str, *, creative_commons: bool = False, long_only: bool = False
    ) -> dict[str, Any]:
        self.searched.append((words, after, creative_commons, long_only))
        return {"items": [{"id": {"videoId": v["id"]}} for v in self.videos]}


class FakeYouTube:
    def __init__(self, client: FakeClient, *, connected: bool = True) -> None:
        self.fake = client
        self.connected = connected

    def connection(self) -> Connection:
        problem = "" if self.connected else "YouTube is not connected."
        return Connection(True, self.connected, problem)

    def client(self) -> FakeClient:
        return self.fake


def analytics(conn: sqlite3.Connection, client: FakeClient, **kw: bool) -> AnalyticsService:
    return AnalyticsService(
        FakeYouTube(client, **kw),  # type: ignore[arg-type]
        AnalyticsRepository(conn),
        today=lambda: date(2026, 11, 29),
    )


def research(conn: sqlite3.Connection, client: FakeClient, **kw: bool) -> ResearchService:
    return ResearchService(
        FakeYouTube(client, **kw),  # type: ignore[arg-type]
        AnalyticsRepository(conn),
        now=lambda: datetime(2026, 11, 29, 12, tzinfo=UTC),
    )


def days(count: int, views: int, recommended: int) -> tuple[rc.Day, ...]:
    return tuple(
        rc.Day(f"2026-11-{n + 1:02d}", views, views, 1.0, 0, recommended, recommended)
        for n in range(count)
    )


def report(**over: Any) -> rc.ChannelReport:
    base: dict[str, Any] = {
        "channel_id": CHANNEL,
        "channel_title": "Mine",
        "window_start": "2026-11-01",
        "window_end": "2026-11-29",
        "detailed": True,
    }
    return rc.ChannelReport(**(base | over))


# ------------------------------------------------------------------ reach rules


@pytest.mark.parametrize(
    ("views", "shown", "level"),
    [(100, 80, "pushed"), (100, 50, "pushed"), (100, 15, "some"), (100, 14, "low")],
)
def test_reach_levels_follow_the_share_youtube_showed(views: int, shown: int, level: str) -> None:
    assert rc.reach(report(days=days(7, views, shown))).level == level


def test_reach_without_numbers_gives_no_verdict() -> None:
    assert rc.reach(report()).level == "unknown"


def test_too_few_views_is_low_without_a_share() -> None:
    found = rc.reach(report(days=days(7, 2, 2)))
    assert found.level == "low" and "%" not in " ".join(found.facts)


def test_reach_compares_with_the_week_before() -> None:
    history = days(7, 100, 90) + tuple(
        rc.Day(f"2026-11-{n:02d}", 10, 10, 0.0, 0, 1, 1) for n in range(8, 15)
    )
    found = rc.reach(report(days=history))
    assert found.level == "low"
    assert "700 views" in found.facts[1] and "now 70" in found.facts[1]


@pytest.mark.parametrize(
    ("sources", "start"),
    [
        ((("SHORTS", 5),), "Too few"),
        ((("SHORTS", 60), ("YT_CHANNEL", 40)), "Shown by YouTube (60%)"),
        ((("YT_CHANNEL", 80), ("SHORTS", 20)), "Partly shown (20%)"),
        ((("YT_CHANNEL", 100),), "Barely shown (0%"),
    ],
)
def test_each_video_gets_its_own_verdict(sources: tuple[tuple[str, int], ...], start: str) -> None:
    upload = rc.Upload("v", "t", "2026-11-01T00:00:00Z", "public", 1, sources=sources)
    assert rc.video_reach(upload).startswith(start)


def test_early_views_use_pacific_days_and_wait_for_both() -> None:
    by_day = table(["day", "views"], ["2026-11-19", 7], ["2026-11-20", 3], ["2026-11-21", 99])
    published = "2026-11-20T02:00:00Z"  # still 19 November in Pacific time
    assert rc.early_views(published, by_day, "2026-11-21") == 10
    assert rc.early_views(published, by_day, "2026-11-19") is None
    assert rc.early_views("not a time", by_day, "2026-11-21") is None


def test_table_skips_malformed_rows() -> None:
    assert rc.table({}) == []
    assert rc.table(table(["a", "b"], [1, 2], [1])) == [{"a": 1, "b": 2}]


def uploads(hour: int, count: int, early: int, privacy: str = "public") -> list[rc.Upload]:
    return [
        rc.Upload(f"{hour}-{n}", "t", f"2026-11-0{n + 1}T{hour:02d}:00:00Z", privacy, 1, early)
        for n in range(count)
    ]


def test_a_best_time_needs_two_groups_of_enough_videos() -> None:
    thin = rc.upload_timing(uploads(1, 5, 10) + uploads(13, 4, 90), UTC)
    assert thin.best_hours == "" and thin.measured == 9 and "Not enough data" in thin.advice
    enough = rc.upload_timing(uploads(1, 5, 10) + uploads(13, 5, 90), UTC)
    assert enough.best_hours == "12:00-16:00"


def test_equal_groups_name_no_best_time_and_hidden_videos_are_left_out() -> None:
    assert rc.upload_timing(uploads(1, 5, 10) + uploads(13, 5, 10), UTC).best_hours == ""
    assert rc.upload_timing(uploads(1, 5, 10, "private"), UTC).measured == 0


def test_times_to_try_are_converted_to_the_owners_zone() -> None:
    found = rc.trial_times(
        [("ZZ", 99), ("PK", 5), ("US", 3)], ZoneInfo("Asia/Karachi"), date(2026, 11, 29)
    )
    assert [(t.country, t.local_time) for t in found] == [
        ("Pakistan", "19:00"),
        ("United States (New York time)", "05:00"),
    ]


# ------------------------------------------------------------------ refresh


def test_refresh_reads_and_stores_the_channel(db_conn: sqlite3.Connection) -> None:
    client = FakeClient()
    client.videos.append(item("bbbbbbbbbbb", channel="UCother"))
    service = analytics(db_conn, client)
    found = service.refresh_channel(28)
    assert [(d.day, d.views, d.feed_views, d.recommended_views) for d in found.days] == [
        ("2026-11-20", 40, 30, 30),
        ("2026-11-21", 10, 0, 4),
    ]
    assert found.sources[0] == ("SHORTS", 30)
    assert found.search_terms == (("gta 6 funny", 3),)
    [upload] = found.uploads  # another channel's video is never counted
    assert upload.early_views == 50 and upload.sources[0] == ("SHORTS", 40)
    assert (
        "insightTrafficSourceDetail",
        "insightTrafficSourceType==YT_SEARCH",
    ) in client.asked
    stored = service.channel_report(CHANNEL)
    assert stored is not None and stored[1] == found
    assert service.channel_report("UCnobody") is None
    assert show.totals(found)[0] == ("Views", "50")
    assert show.upload_rows(found)[0]["Reach"].startswith("Shown by YouTube")


def test_a_refused_report_is_named_and_the_rest_kept(db_conn: sqlite3.Connection) -> None:
    client = FakeClient()
    client.refused = {"country"}
    found = analytics(db_conn, client).refresh_channel()
    assert found.countries == () and found.days
    assert any(n.startswith("Countries were not available") for n in found.notes)


def test_without_detailed_permission_no_report_is_asked(db_conn: sqlite3.Connection) -> None:
    client = FakeClient()
    client.scopes = set()
    found = analytics(db_conn, client).refresh_channel()
    assert not client.asked and not found.detailed and found.uploads
    assert "Allow detailed analytics" in found.notes[0]
    assert show.upload_rows(found)[0]["Early views"] == "-"


def test_refresh_refuses_bad_windows_and_no_connection(db_conn: sqlite3.Connection) -> None:
    with pytest.raises(AnalyticsError):
        analytics(db_conn, FakeClient()).refresh_channel(7)
    with pytest.raises(AnalyticsError, match="Settings"):
        analytics(db_conn, FakeClient(), connected=False).refresh_channel()


def test_a_damaged_stored_report_reads_as_none(db_conn: sqlite3.Connection) -> None:
    AnalyticsRepository(db_conn).save_channel(CHANNEL, "{broken")
    assert analytics(db_conn, FakeClient()).channel_report() is None


# ------------------------------------------------------------------ research


def found_videos() -> list[dict[str, Any]]:
    def alpha(video_id: str, title: str, **more: Any) -> dict[str, Any]:
        return item(video_id, title, channel="UCa", channel_title="Alpha", **more)

    beta = item(
        "ccccccccccc",
        "Police &amp; heist chase",
        channel="UCb",
        channel_title="Beta",
        views=500,
        published="2026-11-29T00:00:00Z",
    )
    return [
        alpha("aaaaaaaaaaa", "GTA 6 heist fails", views=900),
        alpha("bbbbbbbbbbb", "Heist goes wrong", views=100, licence="creativeCommon"),
        beta,
        alpha("ddddddddddd", "No numbers", views=None),
    ]


def test_search_ranks_creators_and_shared_words(db_conn: sqlite3.Connection) -> None:
    client = FakeClient()
    client.videos = found_videos()
    service = research(db_conn, client)
    done = service.search("  GTA   6 ", 7, creative_commons=True)
    assert client.searched == [("GTA 6", "2026-11-22T12:00:00Z", True, False)]
    assert [v.video_id[0] for v in done.videos] == ["a", "c", "b"]
    alpha, beta = rs.creators(done.videos)
    assert (alpha.channel, alpha.videos, alpha.views, alpha.reusable) == ("Alpha", 2, 1000, 1)
    assert beta.channel == "Beta" and done.videos[1].title == "Police & heist chase"
    assert [(t.word, t.videos) for t in rs.topics(done.videos, done.words)] == [("heist", 3)]
    assert [c.channel for c in rs.creators(done.videos, "UCa")] == ["Beta"]
    latest = service.latest()
    assert latest is not None and latest[1] == done
    rows = research_show.video_rows(done.videos, datetime(2026, 11, 29, 12, tzinfo=UTC))
    assert rows[0]["Creator"] == "Beta" and rows[0]["Views per day"] == 500


@pytest.mark.parametrize(("words", "days_"), [("  ", 7), ("x" * 101, 7), ("ok", 0), ("ok", 400)])
def test_search_refuses_bad_input_without_a_request(
    db_conn: sqlite3.Connection, words: str, days_: int
) -> None:
    client = FakeClient()
    with pytest.raises(AnalyticsError):
        research(db_conn, client).search(words, days_)
    assert not client.searched


def test_search_needs_a_connection(db_conn: sqlite3.Connection) -> None:
    with pytest.raises(AnalyticsError, match="Settings"):
        research(db_conn, FakeClient(), connected=False).search("gta")


def test_search_ids_skip_junk() -> None:
    payload = {"items": ["x", {"id": "y"}, {"id": {"videoId": "a"}}, {"id": {"videoId": "a"}}]}
    assert rs.search_ids(payload) == ["a"]
    assert rs.search_ids({}) == [] and rs.parse_found({}) == []


# ------------------------------------------------------------------ requests


def test_new_requests_are_read_only_and_exact(
    google: Google, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client(google, tmp_path)
    asked: list[str] = []

    def fake(url: str) -> dict[str, Any]:
        asked.append(url)
        if "/channels?" in url:
            return {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}
        return {"items": [{"contentDetails": {"videoId": "abc"}}]}

    monkeypatch.setattr(client, "_get_json", fake)
    assert client.upload_ids(500) == ["abc"]
    assert "playlistId=UU1" in asked[1] and "maxResults=50" in asked[1]
    client.search_videos("gta 6", "2026-11-22T00:00:00Z", creative_commons=True, long_only=True)
    sent = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(asked[2]).query))
    assert sent["order"] == "viewCount" and sent["videoLicense"] == "creativeCommon"
    assert sent["videoDuration"] == "long" and sent["q"] == "gta 6"
    client.channel_report("2026-11-01", "2026-11-02", "views", dimensions="country",
                          sort="-views", max_results=10)  # fmt: skip
    sent = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(asked[3]).query))
    assert sent["ids"] == "channel==MINE" and sent["maxResults"] == "10" and "filters" not in sent


# ------------------------------------------------------------------ pages


@pytest.fixture
def page_env(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("IFTYEDITS_HOME", str(home))
    monkeypatch.setenv("IFTYEDITS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("IFTYEDITS_MODELS_DIR", str(settings.models_dir))
    monkeypatch.delenv("IFTYEDITS_YOUTUBE_CLIENT_SECRETS", raising=False)
    monkeypatch.setenv("IFTYEDITS_YOUTUBE_CHANNEL_ID", "")


def page(name: str) -> AppTest:
    return AppTest.from_file(str(APP / "views" / name), default_timeout=60).run()


@pytest.mark.parametrize("name", ["analytics_reach.py", "analytics_timing.py", "research.py"])
def test_pages_run_before_anything_is_read(name: str, page_env: None) -> None:
    shown = page(name)
    assert not shown.exception and len(shown.info) >= 1


def test_pages_show_stored_numbers(settings: Settings, page_env: None) -> None:
    client = FakeClient()
    client.videos = [item("aaaaaaaaaaa"), *found_videos()[1:]]
    with open_database(settings.db_path) as conn:
        analytics(conn, client).refresh_channel()
        research(conn, client).search("GTA 6")
    reach_page = page("analytics_reach.py")
    assert not reach_page.exception
    assert any("YouTube" in s.value for s in reach_page.success)
    assert next(iter(reach_page.metric)).value == "50"
    timing = page("analytics_timing.py")
    assert not timing.exception and any("Not enough data" in i.value for i in timing.info)
    topics = page("research.py")
    assert not topics.exception and len(topics.dataframe) >= 3
