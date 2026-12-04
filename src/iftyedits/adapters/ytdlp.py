"""yt-dlp adapter: the only code that talks to YouTube.

yt-dlp runs as a subprocess (argument list, no shell, hard timeouts). No cookies, logins or
browser profiles are passed, so only videos that are publicly watchable without signing in
can be fetched. Nothing here tries to get around DRM, age gates, paywalls or private videos;
those fail with a clear message.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from iftyedits.core.errors import ExternalToolError, JobCancelledError, SourceDownloadError
from iftyedits.core.highlights import Part
from iftyedits.core.sources import SourceMetadata, VideoUrl

logger = logging.getLogger(__name__)

_PROGRESS_PREFIX = "IFTYPROGRESS "
_FORMAT = (
    "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/"
    "bv*[height<=1080]+ba/b[height<=1080]/b"
)
_AUDIO_FORMAT = "ba[ext=m4a]/ba/b"
_PART_FORMAT = (
    # HLS streams can be fetched piece by piece without being slowed to playback speed
    "bv*[height<=1080][protocol^=m3u8]+ba[protocol^=m3u8]/b[height<=1080][protocol^=m3u8]/"
    + _FORMAT
)
_TAIL = 600
_REFUSALS: tuple[tuple[str, str], ...] = (
    ("private video", "This video is private. Only videos viewable without signing in work."),
    ("sign in to confirm your age", "This video is age-restricted and cannot be fetched."),
    ("age-restricted", "This video is age-restricted and cannot be fetched."),
    ("members-only", "This video is for channel members only and cannot be fetched."),
    ("members only", "This video is for channel members only and cannot be fetched."),
    ("requires payment", "This video requires payment and cannot be fetched."),
    ("drm", "This video is DRM-protected and cannot be fetched."),
    ("video unavailable", "This video is unavailable (removed, private or region-locked)."),
    ("not available", "This video is not available to download."),
    ("live event will begin", "This live stream has not started yet."),
    ("sign in to confirm you", "YouTube asked to sign in, so this video cannot be fetched."),
    ("unable to download", "Could not reach YouTube. Check the connection and try again."),
    ("urlopen error", "Could not reach YouTube. Check the connection and try again."),
    ("timed out", "The connection to YouTube timed out. Try again."),
)


def explain_failure(stderr: str) -> str:
    """Turn yt-dlp's error output into one short, actionable sentence."""
    lowered = stderr.lower()
    for needle, message in _REFUSALS:
        if needle in lowered:
            return message
    tail = stderr.strip().splitlines()[-1:] or ["unknown error"]
    return f"Could not fetch the video: {tail[0][:_TAIL]}"


def _heatmap(raw: object) -> tuple[tuple[float, float, float], ...]:
    """The usable rows of YouTube's "most replayed" graph."""
    rows: list[tuple[float, float, float]] = []
    for row in raw if isinstance(raw, list) else []:
        try:
            rows.append((float(row["start_time"]), float(row["end_time"]), float(row["value"])))
        except (TypeError, KeyError, ValueError):
            continue
    return tuple(rows)


def parse_metadata(text: str, url: VideoUrl) -> SourceMetadata:
    """Read the JSON printed by ``yt-dlp --dump-single-json``."""
    try:
        data: dict[str, Any] = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SourceDownloadError("YouTube returned information that could not be read.") from exc
    if data.get("_type") in {"playlist", "multi_video"}:
        raise SourceDownloadError("That link is a playlist. Paste the link of one video.")
    duration = data.get("duration")
    return SourceMetadata(
        source_key=url.source_key,
        url=url.canonical,
        title=str(data.get("title") or url.video_id),
        uploader=str(data.get("uploader") or data.get("channel") or ""),
        duration_s=float(duration) if isinstance(duration, int | float) else None,
        upload_date=str(data["upload_date"]) if data.get("upload_date") else None,
        license=str(data["license"]) if data.get("license") else None,
        heatmap=_heatmap(data.get("heatmap")),
        is_live=bool(data.get("is_live") or data.get("live_status") in {"is_live", "is_upcoming"}),
        description=str(data.get("description") or "")[:2000],
    )


class YtDlpDownloader:
    """Implements :class:`iftyedits.core.protocols.SourceDownloader` with yt-dlp."""

    def __init__(
        self,
        *,
        ffmpeg_path: str = "ffmpeg",
        timeout_s: float = 3600.0,
        metadata_timeout_s: float = 90.0,
        max_filesize_mb: int = 0,
        ffprobe_path: str = "ffprobe",
    ) -> None:
        self.ffprobe = shutil.which(ffprobe_path)
        self.timeout_s = timeout_s
        self.metadata_timeout_s = metadata_timeout_s
        self.max_filesize_mb = max_filesize_mb
        resolved = shutil.which(ffmpeg_path)
        self.ffmpeg = resolved

    def _base(self) -> list[str]:
        args = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--ignore-config",
            "--no-playlist",
            "--no-cache-dir",
            "--no-warnings",
            "--socket-timeout",
            "30",
            "--retries",
            "3",
        ]
        if self.ffmpeg:
            args += ["--ffmpeg-location", str(Path(self.ffmpeg).parent)]
        return args

    def _size_limit(self) -> list[str]:
        return ["--max-filesize", f"{self.max_filesize_mb}M"] if self.max_filesize_mb else []

    def fetch_metadata(self, url: VideoUrl) -> SourceMetadata:
        """Ask YouTube about the video (nothing is downloaded)."""
        args = [*self._base(), "--dump-single-json", "--skip-download", url.canonical]
        try:
            done = subprocess.run(  # noqa: S603 - fixed argv, no shell
                args, capture_output=True, text=True, timeout=self.metadata_timeout_s, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise SourceDownloadError("YouTube did not answer in time. Try again.") from exc
        except OSError as exc:
            raise ExternalToolError(f"yt-dlp could not run: {exc}") from exc
        if done.returncode != 0:
            raise SourceDownloadError(explain_failure(done.stderr))
        return parse_metadata(done.stdout, url)

    def download(
        self,
        url: VideoUrl,
        directory: Path,
        *,
        progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> Path:
        """Download the video as MP4 (up to 1080p) into ``directory``."""
        directory.mkdir(parents=True, exist_ok=True)
        args = [
            *self._size_limit(),
            "-f",
            _FORMAT,
            "--merge-output-format",
            "mp4",
            "-o",
            str(directory / f"{url.video_id}.%(ext)s"),
        ]
        self._fetch(args, url, progress, cancel)
        expected = directory / f"{url.video_id}.mp4"
        if expected.is_file():
            return expected
        files = sorted(
            p
            for p in directory.iterdir()
            if p.is_file() and p.suffix == ".mp4" and not p.name.endswith(".part")
        )
        if not files:
            leftovers = [p for p in directory.iterdir() if p.is_file()]
            if leftovers:
                return max(leftovers, key=lambda p: p.stat().st_size)
            raise SourceDownloadError("The download finished but produced no video file.")
        return files[0]

    def download_audio(
        self,
        url: VideoUrl,
        directory: Path,
        *,
        progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> Path:
        """Download only the sound (used to find loud moments)."""
        directory.mkdir(parents=True, exist_ok=True)
        args = [
            *self._size_limit(),
            "-f",
            _AUDIO_FORMAT,
            "-o",
            str(directory / "sound.%(ext)s"),
        ]
        self._fetch(args, url, progress, cancel)
        files = [p for p in directory.glob("sound.*") if p.suffix != ".part"]
        if not files:
            raise SourceDownloadError("The sound download produced no file.")
        return files[0]

    def download_parts(
        self,
        url: VideoUrl,
        directory: Path,
        windows: Sequence[tuple[float, float]],
        *,
        progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> tuple[Path, list[Part]]:
        """Download the chosen windows one by one and join them without re-encoding."""
        if not self.ffmpeg or not self.ffprobe:
            raise ExternalToolError("FFmpeg and ffprobe are needed to fetch parts of a video.")
        directory.mkdir(parents=True, exist_ok=True)
        files: list[Path] = []
        parts: list[Part] = []
        position = 0.0
        total = len(windows)
        for index, (start, end) in enumerate(windows):
            if cancel is not None and cancel.is_set():
                raise JobCancelledError("Download cancelled")

            def step(fraction: float, _message: str, i: int = index) -> None:
                if progress is not None:
                    progress((i + fraction) / total, f"Downloading part {i + 1} of {total}")

            step(0.0, "")
            # named by what it holds, so a retry recognises the parts it already has
            name = f"part-{round(start * 10)}-{round(end * 10)}"
            file = directory / f"{name}.mp4"
            length = self._finished_length(file)
            if length is None:
                args = [
                    "-f",
                    _PART_FORMAT,
                    "--merge-output-format",
                    "mp4",
                    "--download-sections",
                    f"*{start:.1f}-{end:.1f}",
                    "-o",
                    str(directory / f"{name}.%(ext)s"),
                ]
                self._fetch(args, url, step, cancel)
                if not file.is_file():
                    raise SourceDownloadError(f"Part {index + 1} of the video was not downloaded.")
                length = self._duration(file)
            step(1.0, "")
            files.append(file)
            parts.append(Part(start, end, round(position, 3), round(position + length, 3)))
            position += length
        if not files:
            raise SourceDownloadError("No parts of the video were chosen.")
        return self._join(files, directory / f"{url.video_id}.mp4", cancel), parts

    def _finished_length(self, file: Path) -> float | None:
        """The length of a part kept from an earlier try, or None when it must be fetched."""
        if not file.is_file():
            return None
        try:
            return self._duration(file)
        except SourceDownloadError:
            file.unlink(missing_ok=True)
            return None

    def _duration(self, file: Path) -> float:
        args = [str(self.ffprobe), "-v", "error", "-show_entries", "format=duration"]
        args += ["-of", "default=noprint_wrappers=1:nokey=1", str(file)]
        try:
            done = subprocess.run(  # noqa: S603 - fixed argv, no shell
                args, capture_output=True, text=True, timeout=60, check=True
            )
            return float(done.stdout.strip())
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise SourceDownloadError("A downloaded part could not be read.") from exc

    def _join(self, files: list[Path], target: Path, cancel: threading.Event | None) -> Path:
        listing = target.with_suffix(".txt")
        # the names are our own (partNNN.mp4), so they need no quoting
        listing.write_text("".join(f"file '{f.name}'\n" for f in files), encoding="utf-8")
        args = [str(self.ffmpeg), "-v", "error", "-nostdin", "-y", "-f", "concat", "-safe", "0"]
        args += ["-fflags", "+genpts", "-i", str(listing), "-c", "copy"]
        args += ["-movflags", "+faststart", str(target)]
        if cancel is not None and cancel.is_set():
            raise JobCancelledError("Download cancelled")
        try:
            subprocess.run(args, capture_output=True, text=True, timeout=1800, check=True)  # noqa: S603
        except subprocess.CalledProcessError as exc:
            raise SourceDownloadError(
                f"The parts could not be joined: {exc.stderr[-300:]}"
            ) from exc
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SourceDownloadError(f"The parts could not be joined: {exc}") from exc
        return target  # the parts stay until the caller has stored the joined file

    def _fetch(
        self,
        extra: list[str],
        url: VideoUrl,
        progress: Callable[[float, str], None] | None,
        cancel: threading.Event | None,
    ) -> None:
        """Run one yt-dlp download with progress, a time limit and cancellation."""
        args = [
            *self._base(),
            "--newline",
            "--no-mtime",
            "--progress-template",
            f"download:{_PROGRESS_PREFIX}%(progress._percent_str)s",
            *extra,
            url.canonical,
        ]
        try:
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError as exc:
            raise ExternalToolError(f"yt-dlp could not run: {exc}") from exc
        timer = threading.Timer(self.timeout_s, proc.kill)
        timer.start()
        stop_watch = threading.Event()
        cancelled = threading.Event()

        def watch_cancel() -> None:
            # A stalled download prints nothing, so cancel must not wait for the next line.
            while not stop_watch.wait(0.2):
                if cancel is not None and cancel.is_set():
                    cancelled.set()
                    proc.kill()
                    return

        watcher = threading.Thread(target=watch_cancel, daemon=True)
        watcher.start()
        errors: list[str] = []
        collector = threading.Thread(
            target=lambda: errors.extend(proc.stderr.readlines()) if proc.stderr else None,
            daemon=True,
        )
        collector.start()
        try:
            for line in proc.stdout or ():
                if cancelled.is_set():
                    break
                if line.startswith(_PROGRESS_PREFIX) and progress is not None:
                    text = line[len(_PROGRESS_PREFIX) :].strip().rstrip("%")
                    try:
                        fraction = max(0.0, min(1.0, float(text) / 100.0))
                    except ValueError:
                        continue
                    progress(fraction, f"Downloading {fraction:.0%}")
            code = proc.wait()
        finally:
            stop_watch.set()
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            collector.join(timeout=5)
            watcher.join(timeout=5)
        if cancelled.is_set() or (cancel is not None and cancel.is_set()):
            raise JobCancelledError("Download cancelled")
        if code != 0:
            raise SourceDownloadError(explain_failure("".join(errors)))
