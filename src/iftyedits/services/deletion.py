"""Deleting videos and Shorts the owner chose.

Files go to the Trash (never erased here) and the matching records are removed in one database
transaction: if a file cannot be moved, nothing changes. Only files below the vault, derived and
export folders are touched, so a file the owner imported from their own folders stays where it
is. Work in progress blocks deletion. Videos already on YouTube are not changed.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

from iftyedits.adapters.trash import TrashMove
from iftyedits.config import Settings
from iftyedits.core.models import Job, Video
from iftyedits.pipeline.jobs import JobQueue
from iftyedits.services.ai_clips import picks_path
from iftyedits.services.highlights import parts_path
from iftyedits.services.shorts import SHORTS_DIR, source_folder
from iftyedits.storage.db import transaction
from iftyedits.storage.originals import is_within
from iftyedits.storage.shorts import ShortProject, ShortRender, ShortRepository
from iftyedits.storage.thumbnails import thumbnail_folder
from iftyedits.storage.video_urls import VideoUrlRepository
from iftyedits.storage.videos import VideoRepository


@dataclass(frozen=True, slots=True)
class LibraryShort:
    """One Short that can be deleted."""

    project_id: int
    title: str


@dataclass(frozen=True, slots=True)
class LibraryVideo:
    """One video that can be deleted, with its Shorts."""

    video_id: int
    name: str
    link: str
    """The link it was downloaded from; empty for a file imported from this Mac."""
    shorts: tuple[LibraryShort, ...]


@dataclass(frozen=True, slots=True)
class DeletePlan:
    """What a deletion would do, for the confirmation."""

    video_ids: tuple[int, ...]
    project_ids: tuple[int, ...]
    """Every Short that goes, including those of the chosen videos."""
    names: tuple[str, ...]
    paths: tuple[Path, ...]
    size_bytes: int
    busy: tuple[str, ...]
    """Chosen items that are left alone because something is still working on them."""
    on_youtube: int
    """Uploads of these Shorts that stay on YouTube."""

    @property
    def empty(self) -> bool:
        """True when nothing would be deleted."""
        return not self.video_ids and not self.project_ids


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


class DeletionService:
    """Plans and carries out deletions."""

    def __init__(self, settings: Settings, conn: sqlite3.Connection) -> None:
        self.settings = settings
        self.conn = conn
        self.videos = VideoRepository(conn)
        self.shorts = ShortRepository(conn)
        self.urls = VideoUrlRepository(conn)
        self.jobs = JobQueue(conn)

    def library(self) -> list[LibraryVideo]:
        """Every video, newest first."""
        found = []
        for video in self.videos.list_recent(-1):  # SQLite: a negative limit means all
            record = self.urls.for_video(video.id)
            shorts = tuple(LibraryShort(p.id, p.title) for p in self.shorts.list_projects(video.id))
            name = (record.title if record else "") or video.original_filename
            found.append(LibraryVideo(video.id, name, record.url if record else "", shorts))
        return found

    def plan(
        self, video_ids: Collection[int] = (), project_ids: Collection[int] = ()
    ) -> DeletePlan:
        """What deleting these would move and remove. Changes nothing."""
        active = self.jobs.list_active()
        videos: list[Video] = []
        projects: dict[int, ShortProject] = {}
        names: list[str] = []
        busy: list[str] = []
        for video_id in sorted(set(video_ids)):
            video = self.videos.get(video_id)
            if video is None:
                continue
            record = self.urls.for_video(video_id)
            name = (record.title if record else "") or video.original_filename
            own = self.shorts.list_projects(video_id)
            if self._working(active, video_id, own):
                busy.append(name)
                continue
            videos.append(video)
            names.append(name)
            projects.update({p.id: p for p in own})
        for project_id in sorted(set(project_ids)):
            project = self.shorts.get_project(project_id)
            if project is None or project_id in projects:
                continue
            if self._working(active, project.video_id, [project], whole_video=False):
                busy.append(project.title)
                continue
            projects[project_id] = project
            names.append(project.title)
        paths: list[Path] = []
        on_youtube = 0
        for project in projects.values():
            paths.extend(self._project_files(project))
            on_youtube += self.conn.execute(
                "SELECT COUNT(*) FROM youtube_uploads WHERE project_id = ? "
                "AND youtube_video_id IS NOT NULL",
                (project.id,),
            ).fetchone()[0]
        for video in videos:
            paths.extend(self._video_files(video))
        safe = self._safe_paths(paths)
        return DeletePlan(
            tuple(v.id for v in videos),
            tuple(sorted(projects)),
            tuple(names),
            safe,
            sum(_size(p) for p in safe),
            tuple(busy),
            on_youtube,
        )

    def delete(
        self, video_ids: Collection[int] = (), project_ids: Collection[int] = ()
    ) -> DeletePlan:
        """Move the files to the Trash and remove the records; returns what was done.

        The plan is made again inside the transaction, so work started since the confirmation
        still blocks the deletion.
        """
        mover = TrashMove(self.settings.trash_path, self.settings.data_dir)
        try:
            with transaction(self.conn):
                plan = self.plan(video_ids, project_ids)
                if plan.empty:
                    return plan
                self._remove_records(plan)
                mover.move(plan.paths)
        except BaseException:
            mover.undo()
            raise
        return plan

    # ------------------------------------------------------------------ details

    def _working(
        self,
        active: Iterable[Job],
        video_id: int,
        projects: Iterable[ShortProject],
        *,
        whole_video: bool = True,
    ) -> bool:
        """True when a queued or running job uses this video or one of these Shorts."""
        record = self.urls.for_video(video_id)
        ids = [p.id for p in projects]
        renders = {r.id for pid in ids for r in self.shorts.list_renders(pid)}
        uploads = {
            row[0]
            for pid in ids
            for row in self.conn.execute(
                "SELECT id FROM youtube_uploads WHERE project_id = ?", (pid,)
            )
        }
        for job in active:
            payload = job.payload
            if payload.get("render_id") in renders or payload.get("upload_id") in uploads:
                return True
            if record is not None and payload.get("url") == record.url:
                return True
            # rendering another Short of the same video does not block a single Short
            if payload.get("video_id") == video_id and (whole_video or "render_id" not in payload):
                return True
        return False

    def _project_files(self, project: ShortProject) -> list[Path]:
        shorts = self.settings.derived_dir / SHORTS_DIR
        found: list[Path] = []
        renders: list[ShortRender] = self.shorts.list_renders(project.id)
        for render in renders:
            if render.output_path:
                found.append(Path(render.output_path))
            found.extend((shorts / "thumbs").glob(f"r{render.id}_*"))
            found.append(shorts / "work" / f"render_{render.id}")
        found.extend((shorts / "previews").glob(f"preview_p{project.id}_*"))
        found.append(thumbnail_folder(self.settings, project.id))
        found.extend((self.settings.exports_dir / "metadata").glob(f"*_p{project.id}_metadata*"))
        return found

    def _video_files(self, video: Video) -> list[Path]:
        settings = self.settings
        short = video.sha256[:16]
        shorts = settings.derived_dir / SHORTS_DIR
        return [
            settings.originals_dir / video.vault_relpath,
            settings.derived_dir / video.sha256[:2] / video.sha256,
            parts_path(settings, video.sha256),
            picks_path(settings, video.sha256),
            *(shorts / "translations").glob(f"{short}_*"),
            *(shorts / "stills").glob(f"v{video.id}_*"),
            settings.exports_dir / SHORTS_DIR / source_folder(video),
            settings.exports_dir / "transcripts" / video.sha256[:12],
        ]

    def _safe_paths(self, paths: Iterable[Path]) -> tuple[Path, ...]:
        """Existing paths strictly inside the studio's media folders, without nested repeats.

        Links, the folders themselves and anything outside them are never included.
        """
        roots = (self.settings.originals_dir, *self.settings.output_roots)
        keep: list[Path] = []
        for path in sorted(set(paths), key=lambda p: len(p.parts)):
            if path.is_symlink() or not path.exists():
                continue
            if not any(is_within(path, r) and path.resolve() != r.resolve() for r in roots):
                continue
            if any(parent in keep for parent in path.parents):
                continue
            keep.append(path)
        return tuple(keep)

    def _remove_records(self, plan: DeletePlan) -> None:
        renders = [r.id for pid in plan.project_ids for r in self.shorts.list_renders(pid)]
        uploads: list[int] = []
        for pid in plan.project_ids:
            uploads += [
                row[0]
                for row in self.conn.execute(
                    "SELECT id FROM youtube_uploads WHERE project_id = ?", (pid,)
                )
            ]
        # ids can be used again later, so old job rows must not point at new items
        for key, values in (("render_id", renders), ("upload_id", uploads)):
            for value in values:
                self.conn.execute(
                    "DELETE FROM jobs WHERE json_extract(payload, ?) = ?", (f"$.{key}", value)
                )
        for pid in plan.project_ids:
            self.conn.execute("DELETE FROM youtube_uploads WHERE project_id = ?", (pid,))
            self.conn.execute("DELETE FROM short_projects WHERE id = ?", (pid,))
        for video_id in plan.video_ids:
            record = self.urls.for_video(video_id)
            self.conn.execute(
                "DELETE FROM jobs WHERE json_extract(payload, '$.video_id') = ? "
                "OR json_extract(result, '$.video_id') = ? OR json_extract(payload, '$.url') = ?",
                (video_id, video_id, record.url if record else None),
            )
            self.conn.execute("DELETE FROM video_urls WHERE video_id = ?", (video_id,))
            self.conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))
