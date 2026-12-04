"""Let Gemini watch an exported Short and write its upload text from what happens in it.

The export is only read. A small copy is made in the derived folder, sent to Google, and
deleted again. This sends the video to an outside service, so it runs only when the owner asks.
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Protocol

from iftyedits.adapters.ffmpeg import FFmpeg
from iftyedits.adapters.gemini_video import MAX_VIDEO_BYTES, GeminiVideoModel
from iftyedits.config import Settings
from iftyedits.core import metadata as md
from iftyedits.core import prompts
from iftyedits.core.errors import PublishError
from iftyedits.services.publishing import PublishingService, build_publishing_service
from iftyedits.storage.originals import assert_safe_output_path

GOOGLE_HOST = "generativelanguage.googleapis.com"
LONGEST_S = 600.0
WORK_DIR = "watch"
AUDIO_BPS = 64_000
VIDEO_BPS_MOST = 600_000
NOT_SET_UP = (
    "Watching a clip needs a Gemini API key. Put it in IFTYEDITS_VIDEO_API_KEY, or use Gemini "
    "as the writing model."
)

Progress = Callable[[float, str], None]


class VideoModel(Protocol):
    """Something that can answer about a video."""

    answered_by: str

    def watch(self, prompt: str, video_mp4: bytes) -> str:
        """The reply to ``prompt`` about the video."""
        ...


def api_key(settings: Settings) -> str:
    """The key to watch with, or empty."""
    own = settings.video_api_key.get_secret_value()
    if own:
        return own
    return settings.llm_api_key.get_secret_value() if GOOGLE_HOST in settings.llm_base_url else ""


def model_names(settings: Settings) -> tuple[str, ...]:
    """The models asked, in order."""
    chosen = settings.video_models or f"{settings.llm_model},{settings.llm_fallback_models}"
    return tuple(dict.fromkeys(n.strip() for n in chosen.split(",") if n.strip()))


def build_video_model(settings: Settings) -> GeminiVideoModel | None:
    """The configured watcher, or None without a key or a model."""
    key, names = api_key(settings), model_names(settings)
    if not key or not names:
        return None
    return GeminiVideoModel(settings.video_base_url, names, key, settings.video_timeout_s)


def video_bitrate(duration_s: float) -> int:
    """Video bits per second that keep a copy of this length under the request limit."""
    room = MAX_VIDEO_BYTES * 8 * 0.85 / max(duration_s, 1.0) - AUDIO_BPS
    return int(min(VIDEO_BPS_MOST, max(room, 40_000)))


class VideoWatchService:
    """Watch a Short and save what the model wrote."""

    def __init__(
        self,
        publishing: PublishingService,
        model: VideoModel | None,
        ffmpeg: Callable[[], FFmpeg],
    ) -> None:
        self.publishing = publishing
        self.settings = publishing.settings
        self.model = model
        self._ffmpeg = ffmpeg

    @property
    def available(self) -> bool:
        """True when a model is set up."""
        return self.model is not None

    def small_copy(self, source: Path, duration_s: float, cancel: Event | None) -> bytes:
        """A small MP4 of ``source``: enough to see and hear what happens."""
        folder = assert_safe_output_path(
            self.settings.derived_dir / WORK_DIR,
            originals_root=self.settings.originals_dir,
            allowed_roots=self.settings.output_roots,
        )
        folder.mkdir(parents=True, exist_ok=True)
        rate = video_bitrate(duration_s)
        with tempfile.TemporaryDirectory(dir=folder) as work:
            target = Path(work) / "small.mp4"
            self._ffmpeg().run(
                [
                    "-i",
                    str(source),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0?",
                    "-vf",
                    "scale=360:-2,fps=10",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-b:v",
                    str(rate),
                    "-maxrate",
                    str(rate),
                    "-bufsize",
                    str(rate * 2),
                    "-c:a",
                    "aac",
                    "-ac",
                    "1",
                    "-b:a",
                    str(AUDIO_BPS),
                    str(target),
                ],
                cancel=cancel,
                timeout_s=600.0,
                redact=[source, target],
            )
            return target.read_bytes()

    def watch(
        self, project_id: int, *, progress: Progress | None = None, cancel: Event | None = None
    ) -> str:
        """Send the newest export to the model and save its metadata. Returns what it saw."""
        if self.model is None:
            raise PublishError(NOT_SET_UP)
        publishing = self.publishing
        project = publishing.project(project_id)
        render = publishing.latest_export(project_id)
        _, file_ok, current = publishing.export_checks(project, render)
        if render is None or render.output_path is None or not file_ok:
            raise PublishError("Export this Short first.")
        if not current:
            raise PublishError("The clip changed after the last export. Export it again.")
        context = publishing.context(project_id)
        if context.duration_s > LONGEST_S:
            raise PublishError("Only clips up to 10 minutes can be watched.")
        if progress:
            progress(0.1, "Making a small copy")
        video = self.small_copy(render.output_path, context.duration_s, cancel)
        wanted = list(md.GROUPS)
        request = prompts.metadata_prompt(
            wanted,
            transcript=context.transcript,
            duration_s=context.duration_s,
            source_title=context.source_title,
            source_channel=context.source_channel,
            topic_hint="",
            channel=self.settings.channel_profile,
            language=self.settings.metadata_language,
        )
        if progress:
            progress(0.4, "Gemini is watching the clip")
        reply = self.model.watch(prompts.watch_prompt(request), video)
        values, _ = md.parse_metadata(
            reply, wanted, clip_duration_s=context.duration_s, allowed_urls=[context.source_url]
        )
        publishing.save_generated(
            project_id,
            wanted,
            values,
            f"watched:{self.model.answered_by}",
            context.context_hash,
            replace_title=True,
        )
        return str(values.get("summary", ""))


def build_video_watch_service(settings: Settings, conn: sqlite3.Connection) -> VideoWatchService:
    """A service wired to Gemini and FFmpeg."""
    return VideoWatchService(
        build_publishing_service(settings, conn),
        build_video_model(settings),
        lambda: FFmpeg(settings.ffmpeg_path, settings.ffmpeg_timeout_s),
    )
