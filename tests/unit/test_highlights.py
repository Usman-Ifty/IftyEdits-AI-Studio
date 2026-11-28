"""Long videos: only the best parts are fetched, joined and imported."""

from __future__ import annotations

import itertools
import subprocess
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from iftyedits.adapters.ytdlp import YtDlpDownloader, parse_metadata
from iftyedits.config import Settings
from iftyedits.core.errors import JobCancelledError, SourceDownloadError
from iftyedits.core.highlights import Part, crosses_join, loudness_curve, pick_windows
from iftyedits.core.protocols import HighlightDownloader
from iftyedits.core.sources import SourceMetadata, VideoUrl
from iftyedits.services import highlights
from iftyedits.services.ingest import IngestService
from iftyedits.services.url_ingest import UrlIngestService
from iftyedits.storage.db import open_database
from iftyedits.storage.video_urls import VideoUrlRepository
from iftyedits.storage.videos import VideoRepository
from tests.conftest import FAKE_VIDEO

URL = "https://www.youtube.com/live/abcdefghijk"
CURVE = tuple((i * 100.0, (i + 1) * 100.0, float(v)) for i, v in enumerate([9, 1, 5, 8, 2, 7]))


def test_the_best_windows_are_chosen_in_time_order_without_overlap() -> None:
    windows = pick_windows(600.0, CURVE, 3, 60.0)
    assert windows == [(20.0, 80.0), (320.0, 380.0), (520.0, 580.0)]
    wide = pick_windows(600.0, CURVE, 6, 150.0)
    assert all(a[1] <= b[0] for a, b in itertools.pairwise(wide))
    assert all(0 <= start < end <= 600 for start, end in wide)


def test_the_intro_replay_spike_is_ignored() -> None:
    curve = ((0.0, 10.0, 100.0), (500.0, 510.0, 1.0))
    assert pick_windows(1000.0, curve, 1, 60.0) == [(475.0, 535.0)]


@pytest.mark.parametrize(
    ("duration", "curve", "count", "length"),
    [(0.0, CURVE, 3, 60.0), (600.0, (), 3, 60.0), (600.0, CURVE, 0, 60.0), (600.0, CURVE, 3, 0.0)],
)
def test_nothing_usable_gives_no_windows(
    duration: float, curve: Sequence[tuple[float, float, float]], count: int, length: float
) -> None:
    assert pick_windows(duration, curve, count, length) == []


def test_loud_moments_score_higher_than_steady_talk() -> None:
    db = [-30.0] * 30 + [-30.0] * 24 + [-5.0] * 6
    rows = loudness_curve(db, 1.0)
    assert [(a, b) for a, b, _ in rows] == [(0.0, 30.0), (30.0, 60.0)]
    assert rows[1][2] > rows[0][2]


def test_a_clip_may_not_run_across_a_join() -> None:
    assert crosses_join([150.0], 140.0, 160.0)
    assert not crosses_join([150.0], 100.0, 150.2)
    assert not crosses_join([150.0], 150.0, 180.0)
    assert not crosses_join([], 0.0, 999.0)


def test_the_replay_graph_is_read_and_bad_rows_skipped() -> None:
    text = (
        '{"title": "t", "duration": 100, "heatmap": [{"start_time": 0, "end_time": 5, '
        '"value": 0.5}, {"start_time": "x"}, 7]}'
    )
    meta = parse_metadata(text, VideoUrl("youtube", "abcdefghijk"))
    assert meta.heatmap == ((0.0, 5.0, 0.5),)
    assert parse_metadata('{"title": "t"}', VideoUrl("youtube", "abcdefghijk")).heatmap == ()


class Parts:
    """A downloader that can fetch parts; writes a fake joined file."""

    def __init__(self, duration: float, heatmap: tuple[tuple[float, float, float], ...]) -> None:
        self.meta = (duration, heatmap)
        self.whole = 0
        self.windows: list[tuple[float, float]] = []

    def fetch_metadata(self, url: VideoUrl) -> SourceMetadata:
        duration, heatmap = self.meta
        return SourceMetadata(
            url.source_key, url.canonical, "Stream", "Them", duration, None, None, False,
            heatmap=heatmap,
        )  # fmt: skip

    def download(
        self,
        url: VideoUrl,
        directory: Path,
        *,
        progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> Path:
        self.whole += 1
        return self._file(directory)

    def download_audio(
        self,
        url: VideoUrl,
        directory: Path,
        *,
        progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> Path:
        raise SourceDownloadError("sound was asked for")

    def download_parts(
        self,
        url: VideoUrl,
        directory: Path,
        windows: Sequence[tuple[float, float]],
        *,
        progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> tuple[Path, list[Part]]:
        self.windows = list(windows)
        parts, at = [], 0.0
        for start, end in windows:
            parts.append(Part(start, end, at, at + end - start))
            at += end - start
        return self._file(directory), parts

    @staticmethod
    def _file(directory: Path) -> Path:
        target = directory / "raw.mp4"
        target.write_bytes(FAKE_VIDEO + b"y" * 4096)
        return target


def _service(
    settings: Settings, ingest: IngestService, downloader: HighlightDownloader
) -> UrlIngestService:
    conn = open_database(settings.db_path)
    return UrlIngestService(
        settings, ingest, VideoRepository(conn), VideoUrlRepository(conn), downloader
    )


HOURS = 5 * 3600.0
GRAPH = tuple((i * 180.0, (i + 1) * 180.0, float(i % 13)) for i in range(100))


def test_a_long_stream_downloads_only_its_best_parts(
    settings: Settings, ingest: IngestService
) -> None:
    downloader = Parts(HOURS, GRAPH)
    result = _service(settings, ingest, downloader).fetch(URL)
    assert downloader.whole == 0
    assert len(downloader.windows) == settings.highlight_parts
    saved = highlights.load_parts(settings, result.video.sha256)
    assert [p.source_start_s for p in saved] == [w[0] for w in downloader.windows]
    assert highlights.joins(settings, result.video.sha256)[0] == settings.highlight_part_s


def test_a_short_video_is_downloaded_whole(settings: Settings, ingest: IngestService) -> None:
    downloader = Parts(600.0, GRAPH)
    result = _service(settings, ingest, downloader).fetch(URL)
    assert downloader.whole == 1 and downloader.windows == []
    assert highlights.joins(settings, result.video.sha256) == []


def test_without_a_replay_graph_the_sound_is_used(
    settings: Settings, ingest: IngestService
) -> None:
    with pytest.raises(SourceDownloadError, match="sound was asked for"):
        _service(settings, ingest, Parts(HOURS, ())).fetch(URL)


def test_an_endless_stream_is_refused(settings: Settings, ingest: IngestService) -> None:
    with pytest.raises(SourceDownloadError, match="IFTYEDITS_URL_MAX_STREAM_S"):
        _service(settings, ingest, Parts(settings.url_max_stream_s + 1, GRAPH)).fetch(URL)


def test_a_damaged_part_list_counts_as_none(settings: Settings) -> None:
    path = highlights.parts_path(settings, "a" * 64)
    path.parent.mkdir(parents=True)
    path.write_text('{"parts": [{"nope": 1}]}')
    assert highlights.load_parts(settings, "a" * 64) == []


def _make(path: Path, seconds: float) -> None:
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=30:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        timeout=60,
    )  # fmt: skip


@pytest.mark.ffmpeg
def test_downloaded_parts_are_joined_into_one_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    downloader = YtDlpDownloader()
    asked: list[str] = []

    def fake(extra: list[str], url: VideoUrl, progress: object, cancel: object) -> None:
        asked.append(extra[extra.index("--download-sections") + 1])
        _make(Path(extra[-1].replace("%(ext)s", "mp4")), 2.0)

    monkeypatch.setattr(downloader, "_fetch", fake)
    joined, parts = downloader.download_parts(
        VideoUrl("youtube", "abcdefghijk"), tmp_path / "d", [(10.0, 12.0), (50.0, 52.0)]
    )
    assert asked == ["*10.0-12.0", "*50.0-52.0"]
    assert downloader._duration(joined) == pytest.approx(4.0, abs=0.3)
    assert parts[1].start_s == pytest.approx(parts[0].end_s)
    assert parts[1].source_start_s == 50.0
    # the parts stay until the joined file is stored, so another try fetches nothing again
    assert len(list((tmp_path / "d").glob("part-*.mp4"))) == 2
    again, kept = downloader.download_parts(
        VideoUrl("youtube", "abcdefghijk"), tmp_path / "d", [(10.0, 12.0), (50.0, 52.0)]
    )
    assert len(asked) == 2 and again == joined and kept == parts


@pytest.mark.ffmpeg
def test_cancel_stops_before_the_next_part(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(JobCancelledError):
        YtDlpDownloader().download_parts(
            VideoUrl("youtube", "abcdefghijk"), tmp_path, [(0.0, 1.0)], cancel=cancel
        )
