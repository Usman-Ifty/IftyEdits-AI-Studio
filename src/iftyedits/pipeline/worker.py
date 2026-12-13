"""Background worker process. Runs heavy jobs outside the Streamlit request lifecycle.

One job runs at a time. A heartbeat thread records progress, notices cancellation
requests and detects lost ownership (another worker recovered the job); either one
sets the job's cancel flag so the running stage stops cooperatively.
"""

from __future__ import annotations

import logging
import os
import socket
import sqlite3
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iftyedits.adapters.faces import load_face_detector
from iftyedits.adapters.faster_whisper import FasterWhisperTranscriber
from iftyedits.adapters.ffmpeg import FFmpeg
from iftyedits.adapters.ffprobe import FFprobe
from iftyedits.adapters.model_store import build_model_store
from iftyedits.adapters.scenes import FFmpegSceneDetector
from iftyedits.adapters.ytdlp import YtDlpDownloader
from iftyedits.config import Settings
from iftyedits.core.clip_models import ClipCandidate
from iftyedits.core.errors import (
    IftyEditsError,
    ImportRecordError,
    JobCancelledError,
    JobOwnershipError,
)
from iftyedits.core.highlights import heat_at
from iftyedits.core.models import ALL_STAGES, Artifact, Job, Stage
from iftyedits.core.moments import Limits
from iftyedits.core.protocols import (
    CancelToken,
    MediaProber,
    MediaTranscoder,
    SceneDetector,
    SourceDownloader,
    SpeechModelStore,
    SpeechTranscriber,
)
from iftyedits.pipeline.jobs import (
    ANALYZE_CLIPS,
    DOWNLOAD_MODEL,
    FETCH_URL,
    IMPORT_FILE,
    PROCESS_VIDEO,
    PRODUCE_VIDEO,
    RENDER_SHORT,
    TRANSCRIBE_VIDEO,
    UPLOAD_YOUTUBE,
    WATCH_CLIP,
    JobQueue,
)
from iftyedits.services import highlights
from iftyedits.services.ai_clips import ClipRanker, SceneChooser, load_picks
from iftyedits.services.clip_analysis import ClipAnalysisService
from iftyedits.services.daily_queue import DailyQueueService, TickReport
from iftyedits.services.ingest import IngestService, build_vault
from iftyedits.services.media_prep import MediaPrepService, clean_partials
from iftyedits.services.production import (
    HOT,
    ProductionOptions,
    ProductionService,
    Stages,
    scene_ranges,
)
from iftyedits.services.publishing import build_publishing_service
from iftyedits.services.quality_review import QualityReviewService
from iftyedits.services.shorts import ShortService, subtitle_writer
from iftyedits.services.transcription import TranscriptionService, options_from_settings
from iftyedits.services.translation import LocalTranslator
from iftyedits.services.url_ingest import UrlIngestService
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.db import open_database
from iftyedits.storage.originals import assert_safe_output_path
from iftyedits.storage.processing import ProcessingRepository
from iftyedits.storage.shorts import ShortRepository
from iftyedits.storage.transcripts import TranscriptRepository
from iftyedits.storage.video_urls import VideoUrlRepository
from iftyedits.storage.videos import VideoRepository

logger = logging.getLogger(__name__)

ProberFactory = Callable[[Settings], MediaProber]
TranscoderFactory = Callable[[Settings], MediaTranscoder]
TranscriberFactory = Callable[[Settings], SpeechTranscriber]
ModelStoreFactory = Callable[[Settings], SpeechModelStore]
DownloaderFactory = Callable[[Settings], SourceDownloader]


def default_prober(settings: Settings) -> MediaProber:
    """ffprobe configured from settings."""
    return FFprobe(settings.ffprobe_path, settings.probe_timeout_s)


def default_transcoder(settings: Settings) -> MediaTranscoder:
    """ffmpeg configured from settings. Raises ``ExternalToolError`` if missing."""
    return FFmpeg(settings.ffmpeg_path, settings.ffmpeg_timeout_s, encoder=settings.proxy_encoder)


def default_export_transcoder(settings: Settings) -> MediaTranscoder:
    """ffmpeg for Short previews and exports (``IFTYEDITS_EXPORT_ENCODER`` picks the encoder)."""
    return FFmpeg(settings.ffmpeg_path, settings.ffmpeg_timeout_s, encoder=settings.export_encoder)


def default_transcriber(settings: Settings) -> SpeechTranscriber:
    """faster-whisper on the CPU (imported lazily on first use)."""
    return FasterWhisperTranscriber()


def default_downloader(settings: Settings) -> SourceDownloader:
    return YtDlpDownloader(
        ffprobe_path=settings.ffprobe_path,
        ffmpeg_path=settings.ffmpeg_path,
        timeout_s=settings.url_download_timeout_s,
        max_filesize_mb=settings.url_max_filesize_mb,
    )


def default_model_store(settings: Settings) -> SpeechModelStore:
    """Speech models under ``IFTYEDITS_MODELS_DIR``, never inside the originals vault."""
    return build_model_store(settings)


class _LinkMoments:
    """Asked-for moments of a link, through the worker's download service.

    The service is only created when a link really is involved.
    """

    def __init__(self, service: Callable[[], UrlIngestService]) -> None:
        self._service = service

    def fetch(
        self,
        url: str,
        include: Sequence[tuple[float, float]],
        progress: Callable[[float, str], None],
        cancel: CancelToken | None,
    ) -> int:
        """Download the video (or reuse it), asking for these stretches of a long one."""
        return (
            self._service()
            .fetch(url, progress=progress, cancel=_event(cancel), include=include)
            .video.id
        )

    def locate(self, url: str, start_s: float, end_s: float) -> tuple[int, float, float] | None:
        """Where this moment of the source video is stored, if it is."""
        return self._service().locate(url, start_s, end_s)

    def section(
        self,
        url: str,
        start_s: float,
        end_s: float,
        progress: Callable[[float, str], None],
        cancel: CancelToken | None,
    ) -> None:
        """Download only the stretch around this moment."""
        self._service().fetch_section(url, start_s, end_s, progress=progress, cancel=_event(cancel))


def _event(cancel: CancelToken | None) -> threading.Event | None:
    return cancel if isinstance(cancel, threading.Event) else None


@dataclass(slots=True)
class _Progress:
    fraction: float = 0.0
    message: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    lost: threading.Event = field(default_factory=threading.Event)


class Worker:
    """Claims queued jobs one at a time and executes them."""

    def __init__(
        self,
        settings: Settings,
        *,
        prober_factory: ProberFactory = default_prober,
        transcoder_factory: TranscoderFactory = default_transcoder,
        export_transcoder_factory: TranscoderFactory = default_export_transcoder,
        transcriber_factory: TranscriberFactory = default_transcriber,
        model_store_factory: ModelStoreFactory = default_model_store,
        downloader_factory: DownloaderFactory = default_downloader,
        worker_id: str | None = None,
        poll_interval_s: float = 1.0,
        heartbeat_interval_s: float = 2.0,
        stale_after_s: float = 60.0,
        max_attempts: int = 3,
        daily_interval_s: float = 60.0,
    ) -> None:
        self.settings = settings
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.poll_interval_s = poll_interval_s
        self.heartbeat_interval_s = heartbeat_interval_s
        self.stale_after_s = stale_after_s
        self.max_attempts = max_attempts
        self.daily_interval_s = daily_interval_s
        self.conn = open_database(settings.db_path)
        self.queue = JobQueue(self.conn)
        self.processing = ProcessingRepository(self.conn)
        self.prober = prober_factory(settings)
        self.transcoder_factory = transcoder_factory
        self.export_transcoder_factory = export_transcoder_factory
        self.transcriber_factory = transcriber_factory
        self.models = model_store_factory(settings)
        self._media: MediaPrepService | None = None
        self._transcription: TranscriptionService | None = None
        self._clips: ClipAnalysisService | None = None
        self._shorts: ShortService | None = None
        self._url_ingest: UrlIngestService | None = None
        self._pause: Callable[[float], None] | None = None
        """Waits while the AI service is rate limiting; set while a production runs."""
        self.downloader_factory = downloader_factory
        self.ingest = IngestService(
            settings, VideoRepository(self.conn), self.prober, build_vault(settings)
        )

    def media(self) -> MediaPrepService:
        """Media preparation service, created on first use (needs ffmpeg)."""
        if self._media is None:
            self._media = MediaPrepService(
                self.settings,
                VideoRepository(self.conn),
                self.processing,
                self.transcoder_factory(self.settings),
                self.prober,
            )
        return self._media

    def transcription(self) -> TranscriptionService:
        """Transcription service, created on first use (the engine loads lazily)."""
        if self._transcription is None:
            self._transcription = TranscriptionService(
                self.settings,
                VideoRepository(self.conn),
                self.processing,
                TranscriptRepository(self.conn),
                self.transcriber_factory(self.settings),
                self.models,
                self.media,
            )
        return self._transcription

    def clips(self) -> ClipAnalysisService:
        """Clip analysis service, created on first use (FFmpeg is only needed for scenes)."""
        if self._clips is None:
            settings = self.settings

            def safe(path: Path) -> Path:
                return assert_safe_output_path(
                    path,
                    originals_root=settings.originals_dir,
                    allowed_roots=(settings.derived_dir,),
                )

            def resolve(artifact: Artifact) -> Path:
                return safe(settings.derived_dir / artifact.relpath)

            def scene_detector() -> SceneDetector:
                return FFmpegSceneDetector(
                    self.transcoder_factory(settings),
                    settings.derived_dir / ".clip_analysis_work",
                    safe,
                )

            self._clips = ClipAnalysisService(
                settings,
                VideoRepository(self.conn),
                self.processing,
                TranscriptRepository(self.conn),
                ClipRepository(self.conn),
                resolve,
                scene_detector,
            )
        return self._clips

    def shorts(self) -> ShortService:
        """Short render service, created on first use (FFmpeg is only started per render)."""
        if self._shorts is None:
            self._shorts = self._build_shorts(self.conn, self.queue)
        return self._shorts

    def _build_shorts(self, conn: sqlite3.Connection, queue: JobQueue) -> ShortService:
        settings = self.settings
        return ShortService(
            settings,
            VideoRepository(conn),
            TranscriptRepository(conn),
            ClipRepository(conn),
            ShortRepository(conn),
            queue,
            self.prober,
            lambda: self.export_transcoder_factory(settings),
            load_face_detector(settings),
            LocalTranslator(settings),
            subtitle_writer(settings, conn),
        )

    def run(self, stop: threading.Event | None = None, *, once: bool = False) -> int:
        """Process jobs until ``stop`` is set (or the queue is empty with ``once``)."""
        stop = stop or threading.Event()
        processed = 0
        planner = threading.Thread()
        self.queue.register_worker(self.worker_id, os.getpid())
        try:
            self.ingest.vault.clean_staging()
            recovered = self.queue.recover_stale(self.stale_after_s, self.max_attempts)
            if recovered:
                logger.warning("Recovered %d interrupted job(s)", recovered)
            orphaned = self.processing.fail_orphaned_running()
            if orphaned:
                logger.warning("Marked %d interrupted stage(s) as failed", orphaned)
            clean_partials(self.settings.derived_dir)
            stale_renders = ShortRepository(self.conn).reconcile()
            if stale_renders:
                logger.warning("Marked %d interrupted Short render(s) as failed", stale_renders)
            self.models.clean_staging()
            planner = threading.Thread(
                target=self._planner_loop, args=(stop, once), name="daily-planner", daemon=True
            )
            if not once:
                planner.start()
            else:
                self.daily_tick()
            while not stop.is_set():
                if self.process_one():
                    processed += 1
                    continue
                if once:
                    break
                self.queue.touch_worker(self.worker_id)
                stop.wait(self.poll_interval_s)
        finally:
            stop.set()  # lets the planner thread finish before the connections close
            if planner.is_alive():
                planner.join(timeout=30)
            self.queue.remove_worker(self.worker_id)
        return processed

    def _planner_loop(self, stop: threading.Event, once: bool) -> None:
        """Plan and follow the daily queue on its own connection, even while a long job runs.

        A render that takes minutes must not stop the queue from being followed, so this runs in
        its own thread with its own SQLite connection and renderer. It never raises.
        """
        conn: sqlite3.Connection | None = None
        try:
            conn = open_database(self.settings.db_path)
            queue = JobQueue(conn)
            shorts: ShortService | None = None
            while not stop.is_set():
                try:
                    service = DailyQueueService(
                        conn,
                        tz=self.settings.timezone,
                        reviewer=QualityReviewService(conn, self.settings),
                    )
                    if service.config().enabled or service.repo.with_status("proposed"):
                        shorts = shorts or self._build_shorts(conn, queue)
                        service.shorts = shorts
                    self._log_report(service.tick())
                except Exception:
                    logger.exception("Daily queue tick failed")
                if once:
                    break
                stop.wait(self.daily_interval_s)
        except Exception:
            logger.exception("The daily planner could not start")
        finally:
            if conn is not None:
                conn.close()

    @staticmethod
    def _log_report(report: TickReport) -> None:
        if report.proposed or report.ready or report.failed:
            logger.info(
                "Daily queue: %d proposed, %d ready, %d failed",
                len(report.proposed),
                len(report.ready),
                len(report.failed),
            )
        for error in report.errors:
            logger.warning("Daily queue: %s", error)

    def daily_tick(self) -> None:
        """Run one planner pass on the worker's own connection (used once at start and by tests)."""
        try:
            service = DailyQueueService(
                self.conn,
                tz=self.settings.timezone,
                reviewer=QualityReviewService(self.conn, self.settings),
            )
            if service.config().enabled or service.repo.with_status("proposed"):
                service.shorts = self.shorts()  # built only when the queue has work to do
            report = service.tick()
        except Exception:
            logger.exception("Daily queue tick failed")
            return
        self._log_report(report)

    def process_one(self) -> bool:
        """Claim and run one job. Returns False if the queue was empty."""
        job = self.queue.claim(self.worker_id)
        if job is None:
            return False
        logger.info("Job %d (%s) started", job.id, job.kind)
        progress = _Progress()
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat_loop, args=(job.id, progress, done))
        beat.start()
        owner = self.worker_id
        try:
            result, message = self._execute(job, progress)
        except JobOwnershipError as exc:
            logger.warning("Job %d: %s; result discarded", job.id, exc)
        except JobCancelledError:
            if progress.lost.is_set():
                logger.warning("Job %d stopped: another worker took it over", job.id)
            elif self.queue.mark_cancelled(job.id, worker_id=owner):
                logger.info("Job %d cancelled", job.id)
        except ImportRecordError as exc:
            self._fail(job.id, f"{exc} [sha256={exc.sha256}]")
        except IftyEditsError as exc:
            self._fail(job.id, str(exc))
        except Exception as exc:
            logger.exception("Job %d crashed", job.id)
            self._fail(job.id, f"Unexpected error: {type(exc).__name__}: {exc}")
        except BaseException:
            self.queue.requeue(job.id, worker_id=owner)
            raise
        else:
            if not self.queue.succeed(job.id, result, message, worker_id=owner):
                logger.warning("Job %d finished but is no longer owned; result discarded", job.id)
        finally:
            done.set()
            beat.join()
        return True

    def close(self) -> None:
        """Close the database connection."""
        self.conn.close()

    # ------------------------------------------------------------------ jobs

    def _fail(self, job_id: int, error: str) -> None:
        if not self.queue.fail(job_id, error, worker_id=self.worker_id):
            logger.warning("Job %d failed but is no longer owned: %s", job_id, error)

    def _execute(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        if job.kind == IMPORT_FILE:
            return self._import(job, progress)
        if job.kind == PROCESS_VIDEO:
            return self._process(job, progress)
        if job.kind == TRANSCRIBE_VIDEO:
            return self._transcribe(job, progress)
        if job.kind == ANALYZE_CLIPS:
            return self._analyze_clips(job, progress)
        if job.kind == DOWNLOAD_MODEL:
            return self._download_model(job, progress)
        if job.kind == RENDER_SHORT:
            return self._render_short(job, progress)
        if job.kind == FETCH_URL:
            return self._fetch_url(job, progress)
        if job.kind == PRODUCE_VIDEO:
            return self._produce(job, progress)
        if job.kind == UPLOAD_YOUTUBE:
            return self._upload_youtube(job, progress)
        if job.kind == WATCH_CLIP:
            return self._watch_clip(job, progress)
        raise IftyEditsError(f"Unknown job kind: {job.kind}")

    def _import(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        source = Path(str(job.payload["path"]))
        progress.message = f"Importing {source.name}"

        def on_progress(copied: int, total: int) -> None:
            if progress.cancel.is_set():
                raise JobCancelledError("Import cancelled; the partial copy was removed")
            progress.fraction = copied / total if total else 1.0

        outcome = self.ingest.import_video(source, progress=on_progress)
        video = outcome.video
        result: dict[str, Any] = {
            "video_id": video.id,
            "sha256": video.sha256,
            "outcome": outcome.outcome.value,
            "status": video.status.value,
        }
        message = f"{outcome.outcome.value}: {source.name}"
        if job.payload.get("process"):
            process_id, created = self.queue.enqueue_processing(video.id, ALL_STAGES)
            result["process_job_id"] = process_id
            message += f"; media preparation {'queued' if created else 'already queued'}"
        return result, message

    def _process(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        video_id = job.video_id
        if video_id is None:
            raise IftyEditsError("Processing job has no video_id")
        stages = [Stage(s) for s in job.payload.get("stages", [s.value for s in ALL_STAGES])]
        progress.message = "Preparing media"

        def on_progress(fraction: float, message: str) -> None:
            progress.fraction = fraction
            progress.message = message

        report = self.media().prepare(
            video_id,
            stages,
            force=bool(job.payload.get("force", False)),
            job_id=job.id,
            worker_id=self.worker_id,
            progress=on_progress,
            cancel=progress.cancel,
        )
        return report.as_result(), report.summary()

    def _transcribe(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        video_id = job.video_id
        if video_id is None:
            raise IftyEditsError("Transcription job has no video_id")
        model = job.payload.get("model")
        language = job.payload.get("language")
        options = options_from_settings(
            self.settings,
            model=str(model) if model else None,
            language=str(language) if language else "auto",
        )
        progress.message = f"Transcribing with {options.model}"

        def on_progress(fraction: float, message: str) -> None:
            progress.fraction = fraction
            progress.message = message

        report = self.transcription().transcribe(
            video_id,
            options,
            force=bool(job.payload.get("force", False)),
            job_id=job.id,
            worker_id=self.worker_id,
            progress=on_progress,
            cancel=progress.cancel,
        )
        return report.as_result(), report.summary()

    def _analyze_clips(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        video_id = job.video_id
        if video_id is None:
            raise IftyEditsError("Clip analysis job has no video_id")
        progress.message = "Analysing clips"

        def on_progress(fraction: float, message: str) -> None:
            progress.fraction = fraction
            progress.message = message

        report = self.clips().analyze(
            video_id,
            force=bool(job.payload.get("force", False)),
            job_id=job.id,
            worker_id=self.worker_id,
            progress=on_progress,
            cancel=progress.cancel,
        )
        return report.as_result(), report.summary()

    def url_ingest(self) -> UrlIngestService:
        """URL download service, created on first use."""
        if self._url_ingest is None:
            self._url_ingest = UrlIngestService(
                self.settings,
                self.ingest,
                VideoRepository(self.conn),
                VideoUrlRepository(self.conn),
                self.downloader_factory(self.settings),
            )
        return self._url_ingest

    def _fetch_url(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        url = str(job.payload.get("url", ""))
        progress.message = "Fetching the video"

        def on_progress(fraction: float, message: str) -> None:
            progress.fraction = fraction
            progress.message = message

        fetched = self.url_ingest().fetch(url, progress=on_progress, cancel=progress.cancel)
        result: dict[str, Any] = {
            "video_id": fetched.video.id,
            "sha256": fetched.video.sha256,
            "outcome": fetched.outcome.value,
            "reused": fetched.reused,
        }
        message = (
            "Already stored" if fetched.reused else f"Downloaded {fetched.video.original_filename}"
        )
        if job.payload.get("process"):
            process_id, created = self.queue.enqueue_processing(fetched.video.id, ALL_STAGES)
            result["process_job_id"] = process_id
            message += f"; media preparation {'queued' if created else 'already queued'}"
        return result, message

    def production(self) -> ProductionService:
        """The one-click pipeline, wired to this worker's services."""

        def fetch(
            url: str, report: Callable[[float, str], None], cancel: CancelToken | None
        ) -> int:
            fetched = self.url_ingest().fetch(
                url, progress=report, cancel=cancel if isinstance(cancel, threading.Event) else None
            )
            return fetched.video.id

        def prepare(
            video_id: int,
            options: ProductionOptions,
            report: Callable[[float, str], None],
            cancel: CancelToken | None,
        ) -> None:
            self.media().prepare(
                video_id,
                ALL_STAGES,
                force=options.force,
                worker_id=self.worker_id,
                progress=report,
                cancel=cancel,
            )

        def transcribe(
            video_id: int,
            options: ProductionOptions,
            report: Callable[[float, str], None],
            cancel: CancelToken | None,
        ) -> None:
            self.transcription().transcribe(
                video_id,
                options_from_settings(
                    self.settings, model=options.model, language=options.language or "auto"
                ),
                force=options.force,
                worker_id=self.worker_id,
                progress=report,
                cancel=cancel,
            )

        def analyze(
            video_id: int,
            options: ProductionOptions,
            report: Callable[[float, str], None],
            cancel: CancelToken | None,
        ) -> None:
            self.clips().analyze(
                video_id,
                force=options.force,
                worker_id=self.worker_id,
                progress=report,
                cancel=cancel,
            )

        def joins(video_id: int) -> list[float]:
            video = VideoRepository(self.conn).get(video_id)
            return highlights.joins(self.settings, video.sha256) if video else []

        publishing = build_publishing_service(self.settings, self.conn)
        model = publishing.model

        def rank(video_id: int, found: list[ClipCandidate]) -> dict[str, int]:
            video = VideoRepository(self.conn).get(video_id)
            if model is None or video is None:
                return {}
            link = VideoUrlRepository(self.conn).for_video(video_id)
            transcripts = TranscriptRepository(self.conn)
            transcript = transcripts.current(video_id)
            segments = transcripts.segments(transcript.id) if transcript else []
            hot = {key for key, level in heat(video_id, found).items() if level >= HOT}
            picks = ClipRanker(self.settings, model, self._pause).rank(
                video.sha256,
                link.title if link else video.original_filename,
                found,
                segments,
                hot,
            )
            return {key: pick.score for key, pick in picks.items()}

        def heat(video_id: int, found: list[ClipCandidate]) -> dict[str, float]:
            video = VideoRepository(self.conn).get(video_id)
            rows = highlights.load_heat(self.settings, video.sha256) if video else []
            if not rows:
                return {}
            return {c.key: heat_at(rows, c.effective_start_s, c.effective_end_s) for c in found}

        def titles(video_id: int) -> dict[str, str]:
            video = VideoRepository(self.conn).get(video_id)
            if video is None:
                return {}
            picks = load_picks(self.settings, video.sha256)
            return {key: pick.title for key, pick in picks.items() if pick.title}

        def bounds(
            video_id: int, chosen: list[ClipCandidate], max_length_s: float
        ) -> dict[str, tuple[float, float]]:
            video = VideoRepository(self.conn).get(video_id)
            transcripts = TranscriptRepository(self.conn)
            transcript = transcripts.current(video_id)
            if video is None or video.duration_s is None or transcript is None:
                return {}
            link = VideoUrlRepository(self.conn).for_video(video_id)
            return scene_ranges(
                chosen,
                transcripts.segments(transcript.id),
                Limits(
                    video.duration_s,
                    max_length_s,
                    tuple(highlights.joins(self.settings, video.sha256)),
                ),
                SceneChooser(model, self._pause) if model else None,
                link.title if link else video.original_filename,
            )

        def describe(project_id: int) -> None:
            if model is not None and publishing.metadata(project_id) is None:
                result = publishing.generate_metadata(project_id)
                if not result.ok and "rate limit" in result.message.lower() and self._pause:
                    self._pause(60.0)
                    result = publishing.generate_metadata(project_id)
                if not result.ok:
                    logger.warning("Upload text not written: %s", result.message)

        return ProductionService(
            Stages(fetch, prepare, transcribe, analyze),
            self.shorts(),
            ClipRepository(self.conn),
            rank=rank if model is not None else None,
            heat=heat,
            moments=_LinkMoments(self.url_ingest),
            joins=joins,
            describe=describe,
            bounds=bounds,
            titles=titles,
        )

    def _produce(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        options = ProductionOptions.from_payload(dict(job.payload.get("options") or {}))
        url = job.payload.get("url")
        progress.message = "Starting production"

        def on_progress(fraction: float, message: str) -> None:
            progress.fraction = fraction
            if message:
                progress.message = message

        def pause(seconds: float) -> None:
            progress.message = "The AI service is busy; waiting to ask again"
            if progress.cancel.wait(seconds):
                raise JobCancelledError("Production cancelled; finished Shorts were kept")

        self._pause = pause
        report = self.production().run(
            url=str(url) if url else None,
            video_id=job.video_id,
            options=options,
            progress=on_progress,
            cancel=progress.cancel,
        )
        failure = report.failure_message()
        if failure:
            raise IftyEditsError(failure)
        return report.as_result(), report.summary()

    def _render_short(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        render_id = job.payload.get("render_id")
        if not isinstance(render_id, int):
            raise IftyEditsError("Short render job has no render_id")
        progress.message = "Rendering Short"

        def on_progress(fraction: float, message: str) -> None:
            progress.fraction = fraction
            progress.message = message

        report = self.shorts().run_render(render_id, progress=on_progress, cancel=progress.cancel)
        return report.as_result(), report.summary()

    def _watch_clip(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        project_id = job.payload.get("project_id")
        if not isinstance(project_id, int):
            raise IftyEditsError("Watching job has no project_id")
        from iftyedits.services.video_watch import build_video_watch_service

        def on_progress(fraction: float, message: str) -> None:
            progress.fraction = fraction
            progress.message = message

        service = build_video_watch_service(self.settings, self.conn)
        seen = service.watch(project_id, progress=on_progress, cancel=progress.cancel)
        return {"project_id": project_id, "summary": seen}, "Gemini watched the clip"

    def _upload_youtube(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        upload_id = job.payload.get("upload_id")
        if not isinstance(upload_id, int):
            raise IftyEditsError("YouTube upload job has no upload_id")
        from iftyedits.services.youtube_upload import build_youtube_service

        progress.message = "Checking the approval"

        def on_progress(fraction: float, message: str) -> None:
            progress.fraction = fraction
            progress.message = message

        service = build_youtube_service(self.settings, self.conn)
        record = service.run_upload(
            upload_id, on_progress=on_progress, cancelled=progress.cancel.is_set
        )
        return (
            {"upload_id": upload_id, "youtube_video_id": record.youtube_video_id},
            f"Uploaded to YouTube as {record.details.get('visibility')}",
        )

    def _download_model(self, job: Job, progress: _Progress) -> tuple[dict[str, Any], str]:
        name = str(job.payload.get("model", ""))
        spec = self.models.spec(name)
        progress.message = f"Downloading {name}"

        def on_bytes(done: int, total: int) -> None:
            progress.fraction = done / total if total else 1.0
            progress.message = (
                f"Downloading {name}: {done / 1024**2:,.0f} of {total / 1024**2:,.0f} MB"
            )

        status = self.models.install(name, progress=on_bytes, cancel=progress.cancel)
        result = {
            "model": name,
            "state": status.state.value,
            "size_bytes": spec.size_bytes,
            "revision": spec.revision,
        }
        return result, f"Model {name} installed"

    def _heartbeat_loop(self, job_id: int, progress: _Progress, done: threading.Event) -> None:
        conn = open_database(self.settings.db_path)
        queue = JobQueue(conn)
        try:
            while True:
                try:
                    owned = queue.heartbeat(
                        job_id, progress.fraction, progress.message, worker_id=self.worker_id
                    )
                    queue.touch_worker(self.worker_id)
                    if not owned and not done.is_set():
                        progress.lost.set()
                        progress.cancel.set()
                    elif queue.cancel_requested(job_id):
                        progress.cancel.set()
                except sqlite3.Error:
                    logger.warning("Heartbeat write failed for job %d", job_id, exc_info=True)
                if done.wait(self.heartbeat_interval_s):
                    break
        finally:
            conn.close()
