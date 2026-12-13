"""Optional YouTube upload with explicit, exact approval.

Flow: ``prepare`` (needs the Phase 6 checklist confirmed) saves a draft of the exact details,
``approve`` (needs the owner's typed approval) queues a background job, and ``run_upload`` (the
worker) re-checks everything against the approved fingerprint before any byte leaves the machine.
The visibility is the approved one; nothing is scheduled or made public without that approval.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from iftyedits.adapters.youtube import (
    TokenStore,
    YouTubeClient,
    default_token_path,
    load_client_config,
)
from iftyedits.config import Settings, project_home
from iftyedits.core import clock
from iftyedits.core import readiness as rd
from iftyedits.core import schedule as sc
from iftyedits.core import youtube as yt
from iftyedits.core.errors import (
    JobCancelledError,
    PublishError,
    UploadNotApprovedError,
    YouTubeError,
    YouTubeNotConfiguredError,
    YouTubeQuotaError,
)
from iftyedits.core.reach import parse_time
from iftyedits.pipeline.jobs import UPLOAD_YOUTUBE, JobQueue
from iftyedits.services.publishing import PublishingService
from iftyedits.services.upload_package import build_package
from iftyedits.storage.thumbnails import thumbnail_path
from iftyedits.storage.youtube import UploadRecord, YouTubeRepository

ClientFactory = Callable[[], YouTubeClient]

PROCESSING_CHECKS = 20
PROCESSING_WAIT_S = 15.0
SCHEDULE_KEPT = "YouTube confirmed the publish time."
SCHEDULE_MISSING = "Schedule not confirmed: YouTube did not keep the publish time."
SCHEDULE_UNCHECKED = "Schedule not checked: YouTube could not be asked."
THUMBNAIL_SET = "Thumbnail set."
THUMBNAIL_EARLY = "Thumbnail sent while YouTube was still processing. Check it in YouTube Studio."


@dataclass(frozen=True, slots=True)
class Connection:
    """What the Settings and Publish screens show about the YouTube connection."""

    configured: bool
    connected: bool
    problem: str = ""
    token_location: str = ""


@dataclass(frozen=True, slots=True)
class DraftResult:
    """Outcome of preparing an upload."""

    record: UploadRecord | None
    details: yt.UploadDetails | None
    problems: tuple[str, ...] = field(default=())


def sha256_file(path: Path) -> str:
    """Streamed SHA-256 of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def thumbnail_fields(settings: Settings, project_id: int, name: str) -> tuple[str, int, str]:
    """``(name, size, SHA-256)`` of a stored thumbnail, or empty values when there is none."""
    path = thumbnail_path(settings, project_id, name) if name else None
    if path is None:
        return "", 0, ""
    return name, path.stat().st_size, sha256_file(path)


class YouTubeUploadService:
    """Use cases for connecting, approving and uploading."""

    def __init__(
        self,
        settings: Settings,
        conn: sqlite3.Connection,
        publishing: PublishingService,
        client_factory: ClientFactory | None = None,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self.conn = conn
        self.publishing = publishing
        self.repo = YouTubeRepository(conn)
        self.queue = JobQueue(conn)
        self._factory = client_factory or self._default_client
        self._now = now
        self._sleep = sleep

    # ------------------------------------------------------------------ connection

    def _store(self) -> TokenStore:
        return TokenStore(
            self.settings.youtube_token_path or default_token_path(),
            forbidden_root=project_home(),
        )

    def _default_client(self) -> YouTubeClient:
        client = load_client_config(self.settings.youtube_client_secrets)
        return YouTubeClient(
            client,
            self._store(),
            chunk_bytes=self.settings.youtube_chunk_mb * 1024 * 1024,
            api_base=self.settings.youtube_api_base,
            upload_base=self.settings.youtube_upload_base,
            analytics_base=self.settings.youtube_analytics_base,
        )

    def connection(self) -> Connection:
        """Configured / connected, with the reason when not. Makes no network call."""
        try:
            load_client_config(self.settings.youtube_client_secrets)
            store = self._store()
        except YouTubeNotConfiguredError as exc:
            return Connection(False, False, str(exc))
        return Connection(True, store.load() is not None, "", str(store.path))

    def client(self) -> YouTubeClient:
        """A client for the saved connection (also used for reading analytics)."""
        return self._factory()

    def connect(self, on_url: Callable[[str], None] | None = None) -> None:
        """Browser sign-in. Blocks until finished."""
        self._factory().authorize(on_url=on_url)

    def disconnect(self) -> None:
        """Forget the saved sign-in."""
        self._factory().disconnect()

    # ------------------------------------------------------------------ details

    def _details(
        self, project_id: int, channel_id: str, channel_title: str
    ) -> yt.UploadDetails | None:
        render = self.publishing.latest_export(project_id)
        if render is None or render.output_path is None or not render.output_path.is_file():
            return None
        package = build_package(self.publishing, project_id)
        settings, _ = self.publishing.choices(project_id)
        path = render.output_path
        category = settings.get("category", yt.DEFAULT_CATEGORY_ID)
        thumbnail = thumbnail_fields(self.settings, project_id, settings.get("thumbnail", ""))
        return yt.UploadDetails(
            thumbnail_name=thumbnail[0],
            thumbnail_size=thumbnail[1],
            thumbnail_sha256=thumbnail[2],
            category_id=category,
            project_id=project_id,
            render_id=render.id,
            file_name=path.name,
            file_size=path.stat().st_size,
            file_sha256=sha256_file(path),
            title=str(package["title"]),
            description=str(package["description"]),
            tags=tuple(str(t) for t in package["search_tags"]),
            visibility=settings.get("visibility", ""),
            made_for_kids=settings.get("audience", "") == "for_kids",
            publish_at=settings.get("publish_at", ""),
            channel_id=channel_id,
            channel_title=channel_title,
        )

    def _require_ready(self, project_id: int) -> None:
        report = self.publishing.readiness(project_id)
        if report.status != rd.READY:
            raise PublishError(
                f"This Short is not ready for upload (“{report.label}”). Finish and confirm the "
                "checklist in the Upload package first."
            )

    # ------------------------------------------------------------------ prepare / approve

    def prepare(self, project_id: int) -> DraftResult:
        """Save a draft of exactly what would be uploaded (reads the channel from YouTube)."""
        self._require_ready(project_id)
        client = self._factory()
        if not client.connected():
            raise YouTubeNotConfiguredError(
                "YouTube is not connected. Connect your account in Settings.", yt.KIND_AUTH
            )
        channel_id, channel_title = client.channel()
        details = self._details(project_id, channel_id, channel_title)
        if details is None:
            raise PublishError("There is no finished export file to upload.")
        problems = yt.validate(details)
        wrong = self.channel_problem(channel_id, channel_title)
        if wrong:
            problems.append(wrong)
        if problems:
            return DraftResult(None, details, tuple(problems))
        return DraftResult(self.repo.create_draft(details), details)

    def channel_problem(self, channel_id: str, channel_title: str) -> str:
        """Why uploads may not go to this channel (empty when they may)."""
        return yt.wrong_channel(self.settings.youtube_channel_id, channel_id, channel_title)

    def now(self) -> datetime:
        """The current time (replaceable in tests)."""
        return self._now()

    def uploads_today(self) -> int:
        """Uploads started since local midnight (``IFTYEDITS_TIMEZONE``)."""
        start = clock.day_start_utc(self._now(), self.settings.timezone)
        return self.repo.started_since(start.isoformat())

    def already_uploaded(self, project_id: int, file_sha256: str) -> bool:
        """True when this exact file was uploaded before for this Short."""
        return any(
            other.status == yt.UPLOADED and other.details.get("file_sha256") == file_sha256
            for other in self.repo.list_for_project(project_id, 50)
        )

    def limit_problem(self) -> str:
        """Why another upload cannot start today (empty when it can)."""
        limit = self.settings.youtube_daily_upload_limit
        if limit and self.uploads_today() + self.repo.waiting() >= limit:
            return (
                f"The studio's own daily limit of {limit} uploads is reached (it protects your "
                "YouTube quota). Try tomorrow or raise IFTYEDITS_YOUTUBE_DAILY_UPLOAD_LIMIT."
            )
        return ""

    def approve(self, upload_id: int, typed: str, *, allow_duplicate: bool = False) -> int:
        """The owner's typed approval of a draft. Queues the upload and returns the job id."""
        record = self._draft(upload_id)
        if typed.strip() != yt.APPROVAL_TEXT:
            raise UploadNotApprovedError(f"Type exactly “{yt.APPROVAL_TEXT}” to approve.")
        return self._queue_approved(record, allow_duplicate)

    def approve_shown(
        self, upload_id: int, shown_fingerprint: str, *, allow_duplicate: bool = False
    ) -> int:
        """The owner's approval by button, on a screen that showed exactly these details.

        ``shown_fingerprint`` is the fingerprint of what was on screen when the button was
        pressed. A draft that differs from it in any field is refused.
        """
        record = self._draft(upload_id)
        if record.fingerprint != shown_fingerprint:
            raise UploadNotApprovedError(
                "The details are not the ones you saw, so nothing was approved."
            )
        return self._queue_approved(record, allow_duplicate)

    def _draft(self, upload_id: int) -> UploadRecord:
        record = self.repo.get(upload_id)
        if record is None or record.status != yt.DRAFT:
            raise UploadNotApprovedError("That upload is not waiting for approval.")
        return record

    def _queue_approved(self, record: UploadRecord, allow_duplicate: bool) -> int:
        upload_id = record.id
        self._require_ready(record.project_id)
        locked = self._private_only_problem(record)
        if locked:
            raise UploadNotApprovedError(locked)
        wrong = self.channel_problem(
            str(record.details["channel_id"]), str(record.details["channel_title"])
        )
        if wrong:
            raise UploadNotApprovedError(wrong)
        current = self._details(
            record.project_id,
            str(record.details["channel_id"]),
            str(record.details["channel_title"]),
        )
        if current is None or current.fingerprint() != record.fingerprint:
            raise UploadNotApprovedError(
                "The video, title, description or settings changed after this draft was made, "
                "so it was not approved. Discard this draft, then press “Review upload "
                "details” again."
            )
        if not allow_duplicate and self.already_uploaded(
            record.project_id, str(record.details["file_sha256"])
        ):
            raise UploadNotApprovedError(
                "This exact video was already uploaded. Tick “upload again” if you "
                "really want a second copy."
            )
        late = self._schedule_problem(record, sc.APPROVAL_LEAD)
        if late:
            raise UploadNotApprovedError(late)
        problem = self.limit_problem()
        if problem:
            raise YouTubeQuotaError(problem, yt.KIND_QUOTA)
        if not self.repo.approve(upload_id, record.fingerprint):
            raise UploadNotApprovedError("That upload is no longer waiting for approval.")
        job_id = self.queue.enqueue(UPLOAD_YOUTUBE, {"upload_id": upload_id})
        self.repo.set_job(upload_id, job_id)
        return job_id

    def _schedule_problem(self, record: UploadRecord, lead: timedelta) -> str:
        stamp = str(record.details.get("publish_at", ""))
        return sc.problem(stamp, self._now(), lead) if stamp else ""

    def remaining_today(self) -> int | None:
        """Uploads that can still be approved today, or None when there is no limit."""
        limit = self.settings.youtube_daily_upload_limit
        if not limit:
            return None
        return max(0, limit - self.uploads_today() - self.repo.waiting())

    def retry(self, upload_id: int) -> int:
        """Retry an approved upload that failed. Everything is re-verified when it runs."""
        record = self.repo.get(upload_id)
        if record is None or not self.repo.reapprove_after_failure(upload_id):
            raise UploadNotApprovedError("Only a failed, approved upload can be retried.")
        job_id = self.queue.enqueue(UPLOAD_YOUTUBE, {"upload_id": upload_id})
        self.repo.set_job(upload_id, job_id)
        return job_id

    def cancel(self, upload_id: int) -> bool:
        """Cancel before it starts, or ask a running upload to stop between chunks."""
        record = self.repo.get(upload_id)
        if record is None:
            return False
        done = self.repo.cancel(upload_id)
        if done and record.job_id:
            self.queue.request_cancel(record.job_id)
        if not done and record.status == yt.UPLOADING and record.job_id:
            self.queue.request_cancel(record.job_id)  # the worker stops between chunks
            return True
        return done

    def records(self, project_id: int) -> list[UploadRecord]:
        """Upload history for a Short, newest first."""
        return self.repo.list_for_project(project_id)

    # ------------------------------------------------------------------ worker side

    def run_upload(
        self,
        upload_id: int,
        *,
        on_progress: Callable[[float, str], None] | None = None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> UploadRecord:
        """Upload an approved record after re-verifying every approved detail."""
        record = self.repo.get(upload_id)
        if record is None or record.status != yt.APPROVED or not record.approved_at:
            raise UploadNotApprovedError("This upload has not been approved.")
        if not self.repo.start(upload_id):
            raise UploadNotApprovedError("This upload is already running or finished.")
        try:
            self._verify(record)
            client = self._factory()
            resource = yt.video_resource(self._as_details(record))
            path = self._export_path(record)

            def progress(sent: int, total: int) -> None:
                self.repo.progress(upload_id, sent)
                if on_progress:
                    on_progress(sent / total if total else 1.0, "Uploading to YouTube")

            video_id = client.upload(path, resource, on_progress=progress, cancelled=cancelled)
        except JobCancelledError:
            self.repo.fail(
                upload_id, yt.KIND_CANCELLED, "You cancelled this upload. Nothing was published."
            )
            raise
        except UploadNotApprovedError as exc:
            self.repo.fail(upload_id, yt.KIND_OTHER, str(exc))
            raise
        except YouTubeError as exc:
            self.repo.fail(upload_id, exc.kind, str(exc))
            raise
        self.repo.succeed(upload_id, video_id)
        approved = self._as_details(record)
        self.repo.note_verification(upload_id, self._check_on_youtube(client, video_id, approved))
        if approved.publish_at:
            self.repo.note_schedule(
                upload_id, self._read_schedule(client, video_id, approved.publish_at)
            )
        if approved.thumbnail_name:
            # the video is up whatever happens to its picture
            if on_progress:
                on_progress(1.0, "Setting the thumbnail")
            note = self._send_thumbnail(client, video_id, approved, cancelled)
            self.repo.note_thumbnail(upload_id, note)
        done = self.repo.get(upload_id)
        if done is None:
            raise UploadNotApprovedError("The upload record disappeared.")
        return done

    @staticmethod
    def _check_on_youtube(
        client: YouTubeClient, video_id: str, approved: yt.UploadDetails
    ) -> yt.UploadCheck:
        """Ask YouTube for its own record of the new video and compare it with the approval."""
        try:
            item = client.video_record(video_id)
        except YouTubeError as exc:
            return yt.UploadCheck(
                False, False, "", "", "", (f"Could not read the video back from YouTube: {exc}",)
            )
        return yt.check_uploaded_video(item, approved)

    @staticmethod
    def _read_schedule(client: YouTubeClient, video_id: str, wanted: str) -> str:
        """Ask YouTube whether it kept the publish time. Says what it answered."""
        try:
            items = client.video_list([video_id]).get("items") or []
            status = items[0]["status"]
            kept = str(status.get("publishAt", ""))
        except (YouTubeError, AttributeError, IndexError, KeyError, TypeError):
            return f"{SCHEDULE_UNCHECKED} Check it in YouTube Studio."
        moment = parse_time(kept)
        if moment is not None and moment == sc.parse_utc(wanted):
            return SCHEDULE_KEPT
        if status.get("privacyStatus") == "public":
            return f"{SCHEDULE_MISSING} The video is already public. Check it in YouTube Studio."
        return f"{SCHEDULE_MISSING} Set the time in YouTube Studio."

    def _send_thumbnail(
        self,
        client: YouTubeClient,
        video_id: str,
        approved: yt.UploadDetails,
        cancelled: Callable[[], bool],
    ) -> str:
        """Set the approved picture once YouTube has processed the video. Says what happened."""
        path = thumbnail_path(self.settings, approved.project_id, approved.thumbnail_name)
        try:
            picture = path.read_bytes() if path else b""
        except OSError:
            picture = b""
        if hashlib.sha256(picture).hexdigest() != approved.thumbnail_sha256:
            return "Thumbnail not sent: the approved picture changed or is gone."
        state = ""
        for check in range(PROCESSING_CHECKS):
            if cancelled():
                return "Thumbnail not sent because you cancelled. Set it in YouTube Studio."
            try:
                state = client.processing_status(video_id)
            except YouTubeError:
                break  # try the picture anyway
            if state in ("succeeded", "failed", "terminated"):
                break
            if check + 1 < PROCESSING_CHECKS:
                self._sleep(PROCESSING_WAIT_S)
        try:
            client.set_thumbnail(video_id, picture)
        except YouTubeError as exc:
            return (
                f"Thumbnail not set. {exc} Custom thumbnails need a verified channel "
                "(youtube.com/verify). You can add the picture in YouTube Studio."
            )
        return THUMBNAIL_SET if state == "succeeded" else THUMBNAIL_EARLY

    @staticmethod
    def _as_details(record: UploadRecord) -> yt.UploadDetails:
        d = record.details
        return yt.UploadDetails(
            category_id=str(d.get("category_id", yt.DEFAULT_CATEGORY_ID)),
            project_id=int(d["project_id"]),
            render_id=int(d["render_id"]),
            file_name=str(d["file_name"]),
            file_size=int(d["file_size"]),
            file_sha256=str(d["file_sha256"]),
            title=str(d["title"]),
            description=str(d["description"]),
            tags=tuple(str(t) for t in d["tags"]),
            visibility=str(d["visibility"]),
            made_for_kids=bool(d["made_for_kids"]),
            channel_id=str(d["channel_id"]),
            channel_title=str(d["channel_title"]),
            thumbnail_name=str(d.get("thumbnail_name", "")),
            thumbnail_size=int(d.get("thumbnail_size", 0)),
            thumbnail_sha256=str(d.get("thumbnail_sha256", "")),
            publish_at=str(d.get("publish_at", "")),
        )

    def _export_path(self, record: UploadRecord) -> Path:
        render = self.publishing.latest_export(record.project_id)
        if render is None or render.output_path is None:
            raise UploadNotApprovedError("The approved export no longer exists.")
        return render.output_path

    def _verify(self, record: UploadRecord) -> None:
        """Everything approved must still be true, including the destination channel."""
        self._require_ready_for_worker(record.project_id)
        locked = self._private_only_problem(record)
        if locked:
            raise UploadNotApprovedError(f"Nothing was uploaded. {locked}")
        late = self._schedule_problem(record, sc.UPLOAD_LEAD)
        if late:
            raise UploadNotApprovedError(f"Nothing was uploaded. {late}")
        approved = self._as_details(record)
        current = self._details(approved.project_id, approved.channel_id, approved.channel_title)
        if current is None or current.fingerprint() != record.fingerprint:
            raise UploadNotApprovedError(
                "The video or its details changed after approval, so nothing was uploaded. "
                "Prepare and approve the upload again."
            )
        channel_id, channel_title = self._factory().channel()
        wrong = self.channel_problem(channel_id, channel_title)
        if wrong:
            raise UploadNotApprovedError(f"Nothing was uploaded. {wrong}")
        if channel_id != approved.channel_id:
            raise UploadNotApprovedError(
                "The connected YouTube channel is not the one you approved, so nothing was "
                "uploaded."
            )

    def _private_only_problem(self, record: UploadRecord) -> str:
        """Why a non-private or scheduled upload is refused while private-only mode is on."""
        if not self.settings.youtube_private_only:
            return ""
        if record.details.get("visibility") != "private" or record.details.get("publish_at"):
            return (
                "Private-only mode is on (IFTYEDITS_YOUTUBE_PRIVATE_ONLY): only Private "
                "uploads without a publish time are allowed."
            )
        return ""

    def _require_ready_for_worker(self, project_id: int) -> None:
        try:
            self._require_ready(project_id)
        except PublishError as exc:
            raise UploadNotApprovedError(str(exc)) from exc


def build_youtube_service(settings: Settings, conn: sqlite3.Connection) -> YouTubeUploadService:
    """A service wired to the publishing service and the configured credentials."""
    from iftyedits.services.publishing import build_publishing_service

    return YouTubeUploadService(settings, conn, build_publishing_service(settings, conn))
