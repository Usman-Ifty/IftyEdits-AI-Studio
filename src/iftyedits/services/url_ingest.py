"""Fetch a video from a pasted link into the protected vault.

The download goes to a private folder under ``data/staging/`` and is imported through the
normal ingest path (hashing, vault copy, probe), so a URL video is an ordinary original
afterwards. Pasting the same link again, or a link whose bytes match an existing original,
reuses what is stored instead of keeping two copies.

A download that fails keeps what it already fetched, and the next try for the same link
continues from there; cancelling one removes it. A single moment outside the parts of a long
video can be fetched on its own; it is stored as a second original of the same link.
"""

from __future__ import annotations

import logging
import re
import shutil
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from iftyedits.adapters.audio_levels import loudness_envelope
from iftyedits.adapters.ffmpeg import FFmpeg
from iftyedits.config import Settings
from iftyedits.core.errors import IftyEditsError, JobCancelledError, SourceDownloadError
from iftyedits.core.highlights import (
    LOUD_SHARE,
    Part,
    file_range,
    heat_rows,
    loudness_curve,
    merge_windows,
    part_count,
    pick_windows,
)
from iftyedits.core.models import ImportOutcome, Video
from iftyedits.core.protocols import HighlightDownloader, SourceDownloader
from iftyedits.core.sources import SourceMetadata, VideoUrl, parse_video_url
from iftyedits.core.wanted import clock
from iftyedits.services.highlights import load_parts, save_parts
from iftyedits.services.ingest import IngestService
from iftyedits.storage.video_urls import VideoUrlRepository
from iftyedits.storage.videos import VideoRepository

logger = logging.getLogger(__name__)

Progress = Callable[[float, str], None]
DOWNLOAD_SHARE = 0.9
"""Share of the progress bar for the download; the rest is hashing and storing."""
SECTION_PAD_S = 15.0
"""Extra video fetched around a requested moment, so its start and end can still be moved."""


@dataclass(frozen=True, slots=True)
class UrlImport:
    """What fetching a link produced."""

    video: Video
    metadata: SourceMetadata | None
    reused: bool
    """True when the link (or its bytes) was already stored and nothing was downloaded."""
    outcome: ImportOutcome


def safe_name(title: str, video_id: str) -> str:
    """Readable, filesystem-safe file name for a downloaded video."""
    import unicodedata

    folded = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", folded).strip("-")[:60].strip("-")
    return f"{slug or 'video'}-{video_id}.mp4"


class UrlIngestService:
    """Validates a link, downloads it and hands the file to :class:`IngestService`."""

    def __init__(
        self,
        settings: Settings,
        ingest: IngestService,
        videos: VideoRepository,
        urls: VideoUrlRepository,
        downloader: SourceDownloader,
    ) -> None:
        self.settings = settings
        self.ingest = ingest
        self.videos = videos
        self.urls = urls
        self.downloader = downloader

    def fetch(
        self,
        text: str,
        *,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
        include: Sequence[tuple[float, float]] = (),
    ) -> UrlImport:
        """Import the video behind ``text``. Raises domain errors with readable messages.

        ``include`` holds ``(start, end)`` times of the source video that must be among the
        parts fetched from a long video. It changes nothing when the link is already stored.
        """
        report = progress or (lambda _f, _m: None)
        url = parse_video_url(text)
        known = self.urls.get(url.source_key)
        if known is not None and known.video_id is not None:
            video = self.videos.get(known.video_id)
            if video is not None:
                report(1.0, "Already downloaded; using the stored original")
                return UrlImport(video, None, True, ImportOutcome.DUPLICATE)
        report(0.02, "Checking the link")
        meta = self.downloader.fetch_metadata(url)
        if meta.is_live:
            raise SourceDownloadError("Live streams cannot be fetched. Wait until it has ended.")
        long = (
            meta.duration_s is not None
            and meta.duration_s > self.settings.highlights_above_s
            and isinstance(self.downloader, HighlightDownloader)
        )
        limit, name = (
            (self.settings.url_max_stream_s, "IFTYEDITS_URL_MAX_STREAM_S")
            if long
            else (self.settings.url_max_duration_s, "IFTYEDITS_URL_MAX_DURATION_S")
        )
        if meta.duration_s is not None and 0 < limit < meta.duration_s:
            raise SourceDownloadError(
                f"This video is {meta.duration_s / 3600:.1f} h long; the limit is "
                f"{limit / 3600:.1f} h ({name})."
            )
        padded = [self._padded(meta, start, end) for start, end in include]

        def download(folder: Path, on_download: Progress) -> tuple[Path, list[Part]]:
            if long and isinstance(self.downloader, HighlightDownloader):
                windows = self._windows(self.downloader, url, meta, folder, on_download, cancel)
                return self.downloader.download_parts(
                    url,
                    folder,
                    merge_windows([*windows, *padded]),
                    progress=on_download,
                    cancel=cancel,
                )
            got = self.downloader.download(url, folder, progress=on_download, cancel=cancel)
            return got, []

        return self._store(url, meta, f"url-{url.video_id}", url.video_id, download, report, cancel)

    def locate(self, text: str, start_s: float, end_s: float) -> tuple[int, float, float] | None:
        """``(video id, start, end)`` of a moment of the source video that is already stored,
        or None when it still has to be fetched."""
        url = parse_video_url(text)
        for record in self.urls.family(url.source_key):
            video = self.videos.get(record.video_id or 0)
            if video is None:
                continue
            parts = load_parts(self.settings, video.sha256)
            if parts:
                found = file_range(parts, start_s, end_s)
                if found is not None:
                    return video.id, found[0], found[1]
            elif "@" not in record.source_key and (video.duration_s or 0) + 1 >= end_s:
                return video.id, start_s, min(end_s, video.duration_s or end_s)
        return None

    def fetch_section(
        self,
        text: str,
        start_s: float,
        end_s: float,
        *,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> Video:
        """Fetch only the stretch around one moment and store it as its own original."""
        report = progress or (lambda _f, _m: None)
        url = parse_video_url(text)
        if not isinstance(self.downloader, HighlightDownloader):
            raise SourceDownloadError("Fetching part of a video is not available.")
        report(0.02, "Checking the link")
        meta = self.downloader.fetch_metadata(url)
        if meta.is_live:
            raise SourceDownloadError("Live streams cannot be fetched. Wait until it has ended.")
        window = self._padded(meta, start_s, end_s)
        if 0 < self.settings.url_max_duration_s < window[1] - window[0]:
            raise SourceDownloadError("That stretch is too long to fetch.")
        tag = f"{int(window[0])}-{int(window[1])}"
        downloader = self.downloader

        def download(folder: Path, on_download: Progress) -> tuple[Path, list[Part]]:
            return downloader.download_parts(
                url, folder, [window], progress=on_download, cancel=cancel
            )

        stored = replace(meta, source_key=f"{url.source_key}@{tag}")
        return self._store(
            url, stored, f"url-{url.video_id}-{tag}", f"{url.video_id}-{tag}",
            download, report, cancel,
        ).video  # fmt: skip

    def _padded(self, meta: SourceMetadata, start_s: float, end_s: float) -> tuple[float, float]:
        if meta.duration_s is not None and end_s > meta.duration_s + 1:
            raise SourceDownloadError(
                f"That time is past the end of the video ({clock(meta.duration_s)} long)."
            )
        end = end_s + SECTION_PAD_S
        if meta.duration_s is not None:
            end = min(end, meta.duration_s)
        return round(max(0.0, start_s - SECTION_PAD_S), 1), round(end, 1)

    def _store(
        self,
        url: VideoUrl,
        meta: SourceMetadata,
        folder_name: str,
        file_id: str,
        download: Callable[[Path, Progress], tuple[Path, list[Part]]],
        report: Progress,
        cancel: threading.Event | None,
    ) -> UrlImport:
        """Download into the staging folder of this link and import the result.

        The folder is removed after the original is stored, or when the owner cancels. After a
        failure it stays, so that the next try continues from what it has.
        """
        self.urls.start(meta)
        folder = self.settings.staging_dir / folder_name
        try:
            folder.mkdir(parents=True, exist_ok=True)

            def on_download(fraction: float, message: str) -> None:
                report(0.05 + fraction * (DOWNLOAD_SHARE - 0.05), message)

            downloaded, parts = download(folder, on_download)
            named = folder / safe_name(meta.title, file_id)
            downloaded.rename(named)
            if cancel is not None and cancel.is_set():
                raise JobCancelledError("Download cancelled")
            report(DOWNLOAD_SHARE, "Storing the original")

            def on_copy(copied: int, total: int) -> None:
                if cancel is not None and cancel.is_set():
                    raise JobCancelledError("Import cancelled; the partial copy was removed")
                if total:
                    report(DOWNLOAD_SHARE + 0.1 * copied / total, "Storing the original")

            result = self.ingest.import_download(named, progress=on_copy)
            if parts or meta.heatmap:
                save_parts(
                    self.settings,
                    result.video.sha256,
                    url.canonical,
                    parts,
                    heat_rows(parts, meta.heatmap),
                )
        except JobCancelledError:
            self._remove(folder)
            raise
        except Exception as exc:
            self.urls.mark_failed(meta.source_key, str(exc))
            self._remove_if_empty(folder)
            raise
        self._remove(folder)
        self.urls.mark_downloaded(meta.source_key, result.video.id)
        report(1.0, "Original stored")
        return UrlImport(result.video, meta, False, result.outcome)

    def _windows(
        self,
        downloader: HighlightDownloader,
        url: VideoUrl,
        meta: SourceMetadata,
        folder: Path,
        report: Progress,
        cancel: threading.Event | None,
    ) -> list[tuple[float, float]]:
        """The parts of a long video worth downloading. Most are the most replayed ones and
        some the loudest ones, so a loud moment the replay graph misses is still seen. Without
        a replay graph all are chosen by loudness; without the sound, all by the graph."""
        duration = meta.duration_s or 0.0
        length = self.settings.highlight_part_s
        count = part_count(
            duration, self.settings.highlight_parts, self.settings.highlight_parts_max
        )
        replayed = pick_windows(duration, meta.heatmap, count, length)
        has_graph = len(replayed) >= min(count, 4)
        report(
            0.0,
            "Listening for loud moments"
            if has_graph
            else "No replay graph; listening for the loudest moments",
        )
        try:
            loud = self._loudness(downloader, url, folder, cancel)
        except JobCancelledError:
            raise
        except IftyEditsError as exc:
            if not has_graph:
                raise
            logger.warning("Parts chosen from the replay graph only: %s", exc)
            shutil.rmtree(folder / "sound", ignore_errors=True)
            return replayed
        if has_graph:
            keep = pick_windows(duration, meta.heatmap, count - int(count * LOUD_SHARE), length)
            keep += pick_windows(duration, loud, count - len(keep), length, taken=keep)
            # loud stretches may all be taken already: the graph fills what is left
            keep += pick_windows(duration, meta.heatmap, count - len(keep), length, taken=keep)
            windows = sorted(keep)
        else:
            windows = pick_windows(duration, loud, count, length)
        shutil.rmtree(folder / "sound", ignore_errors=True)
        if not windows:
            raise SourceDownloadError("No usable parts were found in this video.")
        return windows

    def _loudness(
        self,
        downloader: HighlightDownloader,
        url: VideoUrl,
        folder: Path,
        cancel: threading.Event | None,
    ) -> list[tuple[float, float, float]]:
        """How loud each stretch of the video is, from its sound alone."""
        sound = downloader.download_audio(url, folder / "sound", cancel=cancel)
        wav = folder / "sound" / "sound-8k.wav"
        self._to_wav(sound, wav, cancel)
        envelope = loudness_envelope(wav, frame_s=1.0, cancel=cancel)
        return loudness_curve(envelope.db, envelope.frame_s)

    def _to_wav(self, source: Path, target: Path, cancel: threading.Event | None) -> None:
        transcoder = FFmpeg(self.settings.ffmpeg_path)
        transcoder.run(
            [
                "-y", "-i", str(source), "-vn", "-ac", "1", "-ar", "8000",
                "-c:a", "pcm_s16le", str(target),
            ],
            timeout_s=self.settings.ffmpeg_timeout_s,
            cancel=cancel,
        )  # fmt: skip

    def _remove_if_empty(self, folder: Path) -> None:
        """Keep what a failed download fetched; drop a staging folder that holds nothing."""
        if folder.is_dir() and not any(p.is_file() for p in folder.rglob("*")):
            self._remove(folder)

    def _remove(self, folder: Path) -> None:
        """Delete this download's own staging folder (never anything else)."""
        staging = self.settings.staging_dir.resolve()
        try:
            target = folder.resolve()
        except OSError:
            return
        if target.parent == staging and target.name.startswith("url-") and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
