"""Moments the owner asks for, replay signal, patient AI calls and never downloading twice."""

# ruff: noqa: F811  (pytest fixtures imported from other test modules)
from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from streamlit.testing.v1 import AppTest

from iftyedits.config import Settings
from iftyedits.core.errors import (
    IftyEditsError,
    JobCancelledError,
    LlmRateLimitError,
    ShortConfigError,
    SourceDownloadError,
)
from iftyedits.core.highlights import (
    Part,
    file_range,
    heat_at,
    heat_rows,
    merge_windows,
    source_time,
)
from iftyedits.core.models import StoredSegment, Video
from iftyedits.core.shorts import MANUAL_PREFIX, ShortConfig
from iftyedits.core.sources import VideoUrl
from iftyedits.core.wanted import (
    MAX_WANTED,
    clock,
    find_moments,
    parse_time,
    parse_wanted,
    parse_wanted_lines,
    search_words,
)
from iftyedits.pipeline.jobs import JobQueue
from iftyedits.services import highlights
from iftyedits.services.ai_clips import RATE_WAITS_S, ClipRanker, SceneChooser
from iftyedits.services.ingest import IngestService
from iftyedits.services.moments import MomentService
from iftyedits.services.production import (
    AI_UNAVAILABLE,
    ProductionOptions,
    ProductionService,
    select_candidates,
)
from iftyedits.services.shorts import build_short_service
from iftyedits.services.url_ingest import SECTION_PAD_S
from iftyedits.storage.shorts import ShortRepository
from iftyedits.storage.videos import VideoRepository
from tests.unit.test_highlights import GRAPH, HOURS, URL, Parts, _service
from tests.unit.test_production import FakeShorts, cand, make, run
from tests.unit.test_ui_editor_page import APP, _analyse, app_env, video  # noqa: F401
from tests.unit.test_ui_publish import _page


def line(position: int, start: float, text: str, length: float = 4.0) -> StoredSegment:
    return StoredSegment(
        id=position,
        transcript_id=1,
        position=position,
        start_s=start,
        end_s=start + length,
        text=text,
        avg_logprob=None,
        no_speech_prob=None,
    )


# ------------------------------------------------------------------------- what is typed


@pytest.mark.parametrize(
    ("text", "seconds"), [("90", 90), ("1:30", 90), ("2:47:10", 10030), ("0:05.5", 5.5)]
)
def test_times_are_read(text: str, seconds: float) -> None:
    assert parse_time(text) == seconds


@pytest.mark.parametrize("text", ["", "1:75", "1:2:3:4", "ab", "-5", "1.5:00"])
def test_bad_times_are_refused(text: str) -> None:
    with pytest.raises(ShortConfigError):
        parse_time(text)


def test_clock_shows_hours_only_when_needed() -> None:
    assert (clock(65), clock(10030)) == ("1:05", "2:47:10")


@pytest.mark.parametrize(
    "text",
    ["2:47:10 - 2:48:30", "2:47:10-2:48:30", "2:47:10 \u2013 2:48:30", "2:47:10 to 2:48:30"],
)
def test_a_time_range_is_used_exactly(text: str) -> None:
    assert parse_wanted(text).span == (10030, 10110)


@pytest.mark.parametrize(
    "text",
    ["2:47:10", "1:00 - 0:30", "1:00 - 1:01", "0:00 - 10:00", "the clip scene", "  "],
)
def test_requests_that_cannot_work_say_so(text: str) -> None:
    with pytest.raises(ShortConfigError):
        parse_wanted(text)


def test_words_are_a_request_without_filler() -> None:
    assert parse_wanted("the Mandy and sink scene").span is None
    assert search_words("I want the Mandy and sink scene, Mandy!") == ("mandy", "sink")


def test_several_requests_one_per_line() -> None:
    found = parse_wanted_lines("\nmandy sink\n\n1:00 - 1:30\n")
    assert [w.text for w in found] == ["mandy sink", "1:00 - 1:30"]
    with pytest.raises(ShortConfigError, match="at most"):
        parse_wanted_lines("\n".join(["sink"] * (MAX_WANTED + 1)))


# ------------------------------------------------------------------------- finding scenes

SCRIPT = [
    line(0, 10, "Mandy is here"),
    line(1, 200, "Fix my sink first"),
    line(2, 215, "Not this sink, Mandy"),
    line(3, 230, "Mandy's kitchen"),
    line(4, 600, "a sinking ship"),
]


def test_the_scene_with_the_most_words_comes_first() -> None:
    found = find_moments(SCRIPT, "mandy sink scene", max_length_s=90)
    assert (found[0].start_s, found[0].end_s) == (200, 234)
    assert found[0].matched == ("mandy", "sink") and found[0].hits == 3
    assert "Fix my sink" in found[0].lines
    assert len(found) == 3


def test_a_long_scene_is_narrowed_to_its_richest_stretch() -> None:
    found = find_moments(SCRIPT, "mandy sink", max_length_s=20, limit=1)
    assert (found[0].start_s, found[0].end_s) == (200, 219)


def test_a_scene_never_runs_across_a_join() -> None:
    found = find_moments(SCRIPT, "mandy sink", max_length_s=90, joins=(210.0,))
    assert all(not (m.start_s < 210 < m.end_s) for m in found)


def test_words_nobody_says_find_nothing() -> None:
    assert find_moments(SCRIPT, "dragon", max_length_s=90) == []


# ------------------------------------------------------------------------- parts and heat

PARTS = [Part(100, 250, 0, 150), Part(1000, 1150, 150, 300)]


def test_overlapping_windows_become_one() -> None:
    assert merge_windows([(50, 80), (0, 10), (70, 90), (10, 20)]) == [(0, 20), (50, 90)]


def test_times_move_between_the_source_video_and_the_stored_file() -> None:
    assert file_range(PARTS, 1010, 1040) == (160, 190)
    assert file_range(PARTS, 240, 1010) is None  # across the gap between two parts
    assert file_range(PARTS, 500, 520) is None
    assert source_time(PARTS, 160) == 1010 and source_time(PARTS, 10) == 110
    assert source_time([], 42) == 42


def test_replay_heat_follows_the_parts() -> None:
    curve = [(100.0, 130.0, 1.0), (1000.0, 1030.0, 0.5)]
    rows = heat_rows(PARTS, curve)
    assert rows == [(0, 30, 1.0), (150, 180, 0.5)]
    assert heat_at(rows, 0, 30) == 1.0 and heat_at(rows, 150, 180) == 0.5
    assert heat_at(rows, 60, 90) == 0.0 and heat_at([], 0, 30) == 0.0
    assert heat_rows([], curve) == curve


def test_replayed_moments_win_when_the_ai_did_not_rank() -> None:
    found = [cand(1, 70), cand(2, 62)]
    options = ProductionOptions(max_clips=1)
    assert select_candidates(found, options)[0].rank == 1
    assert select_candidates(found, options, heat={"key0002": 1.0})[0].rank == 2
    # the AI's judgement still comes before the replay graph
    assert select_candidates(found, options, {"key0001": 90}, {"key0002": 1.0})[0].rank == 1


def test_a_requested_stretch_is_not_picked_again() -> None:
    found = [cand(1, 90), cand(2, 80)]
    picked = select_candidates(found, ProductionOptions(max_clips=2), taken=[(110.0, 120.0)])
    assert [c.rank for c in picked] == [2]


def test_options_keep_the_requested_moments() -> None:
    options = ProductionOptions(wanted=("mandy sink",), only_wanted=True)
    assert ProductionOptions.from_payload(options.as_payload()) == options
    with pytest.raises(ValueError):
        ProductionOptions(only_wanted=True).validate()
    with pytest.raises(ShortConfigError):
        ProductionOptions(wanted=("5:00",)).validate()


# ------------------------------------------------------------------------- the pipeline


class MomentShorts(FakeShorts):
    """Also makes Shorts from chosen times, on a video that is 1000 s long."""

    def __init__(self) -> None:
        super().__init__()
        self.manual: list[tuple[int, float, float, str]] = []

    def source_info(self, video_id: int) -> Any:
        return SimpleNamespace(duration_s=1000.0)

    def segments(self, video_id: int, start_s: float, end_s: float) -> list[StoredSegment]:
        return [s for s in SCRIPT if s.end_s > start_s and s.start_s < end_s]

    def create_manual(self, video_id: int, start_s: float, end_s: float, title: str) -> Any:
        self.manual.append((video_id, start_s, end_s, title))
        config = ShortConfig(start_s=start_s, end_s=end_s)
        return SimpleNamespace(
            candidate_key=f"man{9000 + len(self.manual)}", title=title, config=config
        )

    def open_project(self, video_id: int, key: str) -> Any:
        config = ShortConfig(start_s=1.0, end_s=20.0)
        return SimpleNamespace(id=int(key[3:]), config=config, title="")

    def rename(self, project_id: int, title: str) -> None:
        pass

    def run_render(self, render_id: int, *, progress: Any, cancel: Any) -> Any:
        report = super().run_render(render_id, progress=progress, cancel=cancel)
        return report


class Link:
    """A link of which one stretch (500-700 s) is stored as video 7."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.sections: list[tuple[float, float]] = []

    def fetch(self, url: str, include: Sequence[tuple[float, float]], *_: Any) -> int:
        self.calls.append(f"fetch:{list(include)}")
        return 7

    def locate(self, url: str, start_s: float, end_s: float) -> tuple[int, float, float] | None:
        if start_s >= 500 and end_s <= 700:
            return 7, start_s - 500, end_s - 500
        for number, (low, high) in enumerate(self.sections):
            if low <= start_s and end_s <= high:
                return 8 + number, start_s - low, end_s - low
        return None

    def section(self, url: str, start_s: float, end_s: float, *_: Any) -> None:
        self.sections.append((start_s, end_s))


def _moments(
    found: list[Any], link: Link | None = None
) -> tuple[ProductionService, MomentShorts, list[str]]:
    shorts = MomentShorts()
    calls: list[str] = []
    service, _ = make(found, shorts, calls)
    service.moments = cast(Any, link)
    return service, shorts, calls


def test_requested_moments_come_first_and_are_not_repeated() -> None:
    service, shorts, _ = _moments([cand(1, 90), cand(2, 80)])
    options = ProductionOptions(max_clips=2, wanted=("1:40 - 2:05",))
    report, _ = run(service, options, url=None, video_id=7)
    assert shorts.manual[0][:3] == (7, 100, 125)
    # suggestion 1 (100-130 s) shows the requested moment, so only suggestion 2 is added
    assert [c.key for c in report.clips] == ["man9001", "key0002"]
    assert report.succeeded == 2


def test_words_find_the_scene_and_keep_its_build_up() -> None:
    service, shorts, _ = _moments([])
    options = ProductionOptions(wanted=("mandy sink",), only_wanted=True)
    report, _ = run(service, options, url=None, video_id=7)
    _, start, end, title = shorts.manual[0]
    assert start < 200 and end > 234 and title.startswith("Fix my sink")
    assert report.succeeded == 1


def test_a_moment_that_cannot_be_made_is_reported_and_the_rest_continue() -> None:
    service, _, _ = _moments([cand(1, 90)])
    options = ProductionOptions(max_clips=1, wanted=("dragon fight",))
    report, _ = run(service, options, url=None, video_id=7)
    assert (report.succeeded, report.failed) == (1, 1)
    assert "dragon fight" in report.note and "Nobody says" in report.note


def test_only_unfindable_moments_is_a_failed_production() -> None:
    service, _, _ = _moments([cand(1, 90)])
    options = ProductionOptions(wanted=("dragon",), only_wanted=True)
    report, _ = run(service, options, url=None, video_id=7)
    assert "Nobody says" in (report.failure_message() or "")


def test_stored_times_of_a_link_fetch_nothing() -> None:
    link = Link()
    service, shorts, calls = _moments([], link)
    options = ProductionOptions(wanted=("8:30 - 9:00",), only_wanted=True)
    report, _ = run(service, options)
    assert report.succeeded == 1 and report.video_id == 7
    assert link.calls == [] and link.sections == []
    assert shorts.manual[0][:3] == (7, 10, 40)
    assert calls == ["prepare:7", "transcribe:7", "analyze:7"]  # stored work is skipped there


def test_a_missing_time_fetches_only_that_stretch() -> None:
    link = Link()
    service, shorts, calls = _moments([], link)
    options = ProductionOptions(wanted=("1:00 - 1:30",), only_wanted=True)
    report, seen = run(service, options)
    assert seen == sorted(seen) and 0 < seen[-1] < 1  # the progress bar never runs back
    assert report.succeeded == 1 and link.calls == [] and link.sections == [(60, 90)]
    assert shorts.manual[0][:3] == (8, 0, 30)
    assert not any(c.startswith("fetch:") for c in calls)


def test_asked_times_are_included_when_the_whole_link_is_processed() -> None:
    link = Link()
    service, _, _ = _moments([cand(1, 90)], link)
    options = ProductionOptions(max_clips=1, wanted=("8:30 - 9:00",))
    run(service, options)
    assert link.calls == ["fetch:[(510.0, 540.0)]"]


def test_the_owner_is_told_when_the_ai_did_not_rank() -> None:
    service, _, _ = _moments([cand(1, 90)])
    service.rank = lambda _video, _found: {}
    report, _ = run(service, ProductionOptions(max_clips=1), url=None, video_id=7)
    assert report.note == AI_UNAVAILABLE and report.succeeded == 1
    service.rank = None
    report, _ = run(service, ProductionOptions(max_clips=1), url=None, video_id=7)
    assert report.note == ""


# ------------------------------------------------------------------------- patient AI


class Busy:
    name = "busy"

    def __init__(self, refusals: int, reply: str) -> None:
        self.refusals = refusals
        self.reply = reply
        self.asked = 0

    def complete(self, system: str, user: str, *, max_tokens: int = 0) -> str:
        self.asked += 1
        if self.asked <= self.refusals:
            raise LlmRateLimitError("busy")
        return self.reply


PICKS = '{"picks": [{"id": 1, "score": 91, "title": "t", "reason": "r"}]}'


def test_ranking_waits_while_the_ai_is_busy(settings: Settings) -> None:
    waited: list[float] = []
    model = Busy(2, PICKS)
    found = ClipRanker(settings, model, waited.append).rank("a" * 64, "t", [cand(1, 90)], [])
    assert found["key0001"].score == 91 and waited == list(RATE_WAITS_S[:2])


@pytest.mark.parametrize(("wait", "asked"), [(False, 1), (True, 1 + len(RATE_WAITS_S))])
def test_ranking_gives_up_in_the_end(settings: Settings, wait: bool, asked: int) -> None:
    model = Busy(99, PICKS)
    ranker = ClipRanker(settings, model, (lambda _s: None) if wait else None)
    assert ranker.rank("a" * 64, "t", [cand(1, 90)], []) == {}
    assert model.asked == asked


def test_a_cancel_ends_the_wait() -> None:
    def cancel(_: float) -> None:
        raise JobCancelledError("stop")

    with pytest.raises(JobCancelledError):
        SceneChooser(Busy(1, "{}"), cancel).choose("t", [("k", 1.0, 5.0, 0.0, 9.0)], SCRIPT)


def test_the_ranking_prompt_marks_replayed_moments(settings: Settings) -> None:
    prompts: list[str] = []

    class Spy(Busy):
        def complete(self, system: str, user: str, *, max_tokens: int = 0) -> str:
            prompts.append(user)
            return PICKS

    ClipRanker(settings, Spy(0, "")).rank("a" * 64, "t", [cand(1, 90)], [], {"key0001"})
    assert "viewers replayed this a lot" in prompts[0]


# ------------------------------------------------------------------------- never twice


class Flaky(Parts):
    """Fails after the first part, once; remembers what each try already had."""

    def __init__(self) -> None:
        super().__init__(HOURS, GRAPH)
        self.had: list[bool] = []

    def download_parts(
        self,
        url: VideoUrl,
        directory: Path,
        windows: Sequence[tuple[float, float]],
        *,
        progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> tuple[Path, list[Part]]:
        kept = directory / "part-1.mp4"
        self.had.append(kept.exists())
        if not kept.exists():
            kept.write_bytes(b"part")
            raise SourceDownloadError("connection lost")
        return super().download_parts(url, directory, windows)


def test_a_failed_download_continues_from_what_it_has(
    settings: Settings, ingest: IngestService
) -> None:
    service = _service(settings, ingest, Flaky())
    with pytest.raises(SourceDownloadError, match="connection lost"):
        service.fetch(URL)
    assert list(settings.staging_dir.glob("url-*/part-1.mp4"))
    downloader = cast(Flaky, service.downloader)
    service.fetch(URL)
    assert downloader.had == [False, True]
    assert not list(settings.staging_dir.glob("url-*"))  # cleared once the original is stored


def test_a_stored_link_is_never_downloaded_again(
    settings: Settings, ingest: IngestService, db_conn: sqlite3.Connection
) -> None:
    downloader = Parts(600.0, GRAPH)
    service = _service(settings, ingest, downloader)
    first = service.fetch(URL)
    db_conn.execute("UPDATE videos SET duration_s = 600")  # the fake file is probed as 2 s
    db_conn.commit()
    again = service.fetch("https://www.youtube.com/watch?v=abcdefghijk")
    assert again.reused and again.video.id == first.video.id and downloader.whole == 1
    assert service.locate(URL, 100, 130) == (first.video.id, 100, 130)
    assert service.locate(URL, 590, 700) is None
    assert highlights.load_heat(settings, first.video.sha256) == list(GRAPH)


def test_asked_times_join_the_parts_of_a_long_video(
    settings: Settings, ingest: IngestService
) -> None:
    downloader = Parts(HOURS, GRAPH)
    service = _service(settings, ingest, downloader)
    service.fetch(URL, include=[(30.0, 60.0)])
    assert any(a <= 30 - SECTION_PAD_S and b >= 60 + SECTION_PAD_S for a, b in downloader.windows)
    assert service.locate(URL, 30, 60) is not None
    with pytest.raises(SourceDownloadError, match="past the end"):
        _service(settings, ingest, Parts(HOURS, GRAPH)).fetch(
            "https://youtu.be/zzzzzzzzzzz", include=[(HOURS + 100, HOURS + 130)]
        )


class Sections(Parts):
    """Each fetch gives different bytes, as a real section would."""

    count = 0

    def download_parts(self, url: VideoUrl, directory: Path, windows: Any, **kw: Any) -> Any:
        target, parts = super().download_parts(url, directory, windows)
        Sections.count += 1
        target.write_bytes(target.read_bytes() + str(windows).encode())
        return target, parts


def test_a_moment_outside_the_parts_is_fetched_alone_and_once(
    settings: Settings, ingest: IngestService, db_conn: sqlite3.Connection
) -> None:
    downloader = Sections(HOURS, GRAPH)
    service = _service(settings, ingest, downloader)
    whole = service.fetch(URL).video
    missing = next(t for t in range(200, int(HOURS), 100) if service.locate(URL, t, t + 30) is None)
    section = service.fetch_section(URL, missing, missing + 30)
    assert section.id != whole.id
    assert downloader.windows == [(missing - SECTION_PAD_S, missing + 30 + SECTION_PAD_S)]
    assert service.locate(URL, missing, missing + 30) == (section.id, 15, 45)
    assert service.fetch(URL).video.id == whole.id  # the link still means the main video

    moments = MomentService(settings, db_conn)
    choices = moments.choices()
    assert [c.video_id for c in choices] == [whole.id] and choices[0].url
    assert len(VideoRepository(db_conn).list_recent()) == 2


def test_a_requested_time_is_queued_for_that_link_only(
    settings: Settings, ingest: IngestService, db_conn: sqlite3.Connection
) -> None:
    stored = _service(settings, ingest, Parts(600.0, GRAPH)).fetch(URL).video
    moments = MomentService(settings, db_conn)
    job_id, created = moments.request(stored.id, "1:00", "1:30", ProductionOptions())
    assert created
    job = JobQueue(db_conn).get(job_id)
    assert job is not None and job.payload["url"].endswith("abcdefghijk")
    assert job.payload["options"]["wanted"] == ["1:00 - 1:30"]
    assert job.payload["options"]["only_wanted"] is True
    assert moments.request(stored.id, "1:00", "1:30", ProductionOptions()) == (job_id, False)
    other, new = moments.request(stored.id, "2:00", "2:30", ProductionOptions())
    assert new and other != job_id  # another moment is not swallowed by the running job
    for start, end in (("", "1:30"), ("abc", "def")):
        with pytest.raises(IftyEditsError, match=r"time|start|words"):
            moments.request(stored.id, start, end, replace(ProductionOptions()))


# ------------------------------------------------------------------------- the screens


def test_a_chosen_time_becomes_a_short_that_the_editor_lists(
    app_env: None,
    db_conn: sqlite3.Connection,
    video: Video,
    settings: Settings,
) -> None:
    _analyse(db_conn, video)
    service = build_short_service(settings, db_conn)
    project = service.create_manual(video.id, 20.0, 50.0, "My scene")
    assert project.candidate_key.startswith(MANUAL_PREFIX)
    assert (project.config.start_s, project.config.end_s) == (20.0, 50.0)
    assert service.create_manual(video.id, 20.0, 50.0, "again").id == project.id
    with pytest.raises(ShortConfigError):
        service.create_manual(video.id, 390.0, 391.0, "too short")

    editor = AppTest.from_file(str(APP / "views" / "editor.py"), default_timeout=60)
    editor.session_state["editor-target"] = (video.id, project.candidate_key)
    editor.run()
    assert not editor.exception, [e.value for e in editor.exception]
    clip = next(s for s in editor.selectbox if s.label == "Clip")
    assert clip.value == "★ My scene  (0:20.0)"
    assert ShortRepository(db_conn).list_projects(video.id) == [project]


def test_home_finds_a_scene_by_words_and_queues_that_short(
    app_env: None,
    db_conn: sqlite3.Connection,
    video: Video,
) -> None:
    _analyse(db_conn, video)
    app = _page("home.py").run()
    next(t for t in app.text_input if t.label.startswith("Find a scene")).set_value(
        "subscribers channel"
    )
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    next(b for b in app.button if b.label == "Use").click()
    app.run()
    start = next(t for t in app.text_input if t.label == "Start").value
    end = next(t for t in app.text_input if t.label == "End").value
    assert start and end
    next(b for b in app.button if b.label == "Make this Short").click()
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    job = JobQueue(db_conn).list_recent()[0]
    assert job.payload["video_id"] == video.id
    assert job.payload["options"]["wanted"] == [f"{start} - {end}"]


def test_home_sends_the_moments_typed_with_a_link(
    app_env: None,
    db_conn: sqlite3.Connection,
) -> None:
    app = _page("home.py").run()
    app.text_input[0].set_value(URL)
    app.checkbox[0].check()
    app.text_area[0].set_value("2:47:10 - 2:48:30\nmandy sink")
    next(b for b in app.button if b.label == "Get Shorts").click()
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    options = JobQueue(db_conn).list_recent()[0].payload["options"]
    assert options["wanted"] == ["2:47:10 - 2:48:30", "mandy sink"]
    assert options["only_wanted"] is False
