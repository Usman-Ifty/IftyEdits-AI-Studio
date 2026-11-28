"""Deleting videos and Shorts: files go to a Trash folder, records go, nothing else changes."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from iftyedits.adapters.trash import TrashMove
from iftyedits.config import Settings
from iftyedits.core.errors import DeletionError
from iftyedits.core.models import Video
from iftyedits.core.shorts import ShortConfig
from iftyedits.core.sources import SourceMetadata
from iftyedits.pipeline.jobs import JobQueue
from iftyedits.services.deletion import DeletionService
from iftyedits.services.highlights import parts_path
from iftyedits.services.ingest import IngestService
from iftyedits.services.shorts import source_folder
from iftyedits.storage.shorts import KIND_EXPORT, ShortProject, ShortRepository
from iftyedits.storage.thumbnails import thumbnail_folder
from iftyedits.storage.video_urls import VideoUrlRepository
from iftyedits.storage.videos import VideoRepository
from tests.conftest import MakeMedia

LINK = "https://www.youtube.com/watch?v=abcdefghijk"
CONFIG = ShortConfig(start_s=0.0, end_s=20.0)


def _file(path: Path, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


class Library:
    """One imported video with a link and two exported Shorts, with every kind of file."""

    def __init__(
        self, settings: Settings, conn: sqlite3.Connection, ingest: IngestService, source: Path
    ) -> None:
        self.settings, self.conn, self.source = settings, conn, source
        self.video: Video = ingest.import_video(source).video
        urls = VideoUrlRepository(conn)
        urls.start(
            SourceMetadata(
                "youtube:abcdefghijk", LINK, "My <stream>", "Them", 20.0, None, None, False
            )
        )
        urls.mark_downloaded("youtube:abcdefghijk", self.video.id)
        self.original = settings.originals_dir / self.video.vault_relpath
        self.derived = _file(
            settings.derived_dir / self.video.sha256[:2] / self.video.sha256 / "proxy.mp4"
        )
        self.parts = _file(parts_path(settings, self.video.sha256))
        self.folder = settings.exports_dir / "shorts" / source_folder(self.video)
        self.audit = _file(settings.exports_dir / "audit" / "log.jsonl")
        self.first, self.first_files = self._short("a", "First")
        self.second, self.second_files = self._short("b", "Second")

    def _short(self, key: str, title: str) -> tuple[ShortProject, list[Path]]:
        repo = ShortRepository(self.conn)
        project = repo.create_project(self.video.id, key, title, 0.0, 20.0, CONFIG)
        digest = CONFIG.config_hash(
            video_sha256=self.video.sha256 + key, kind=KIND_EXPORT, has_audio=True
        )
        render = repo.create_render(project.id, KIND_EXPORT, digest, CONFIG)
        repo.mark_running(render.id)
        out = _file(self.folder / f"{key}.mp4", 100)
        repo.mark_succeeded(
            render.id,
            output_path=out,
            width=1080,
            height=1920,
            duration_s=20.0,
            size_bytes=100,
            has_audio=True,
            encoder="libx264",
        )
        shorts = self.settings.derived_dir / "shorts"
        files = [
            out,
            _file(shorts / "thumbs" / f"r{render.id}_1.jpg"),
            _file(shorts / "previews" / f"preview_p{project.id}_1.mp4"),
            _file(self.settings.exports_dir / "metadata" / f"{key}_p{project.id}_metadata.txt"),
        ]
        return project, files

    def upload(self, project_id: int, youtube_id: str | None) -> int:
        cursor = self.conn.execute(
            "INSERT INTO youtube_uploads (project_id, render_id, status, details, fingerprint, "
            "youtube_video_id, created_at, updated_at) VALUES (?, 1, ?, '{}', 'f', ?, 'n', 'n')",
            (project_id, "uploaded" if youtube_id else "draft", youtube_id),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def count(self, table: str) -> int:
        row = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()  # noqa: S608
        return int(row[0])


@pytest.fixture
def library(
    settings: Settings, db_conn: sqlite3.Connection, ingest: IngestService, make_media: MakeMedia
) -> Library:
    return Library(settings, db_conn, ingest, make_media("Show.mp4"))


def _trashed(settings: Settings, path: Path) -> list[Path]:
    relative = path.relative_to(settings.data_dir)
    return list(settings.trash_path.glob(f"IftyClips */{relative}"))


def test_tests_never_use_the_real_trash(settings: Settings, tmp_path: Path) -> None:
    assert settings.trash_path.is_relative_to(tmp_path)
    assert Settings.from_env(base_dir=tmp_path).trash_path.is_relative_to(tmp_path)


def test_the_mac_trash_is_the_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("IFTYEDITS_TRASH_DIR")
    loaded = Settings.from_env({}, base_dir=tmp_path)
    assert loaded.trash_path == Path.home() / ".Trash"


def test_an_empty_trash_setting_means_the_mac_trash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IFTYEDITS_TRASH_DIR", " ")
    assert Settings().trash_path == Path.home() / ".Trash"


def test_a_relative_trash_folder_is_refused() -> None:
    with pytest.raises(ValueError, match="full path"):
        Settings(trash_dir=Path("bin"))


def test_the_library_lists_each_video_with_its_link_and_shorts(library: Library) -> None:
    [entry] = DeletionService(library.settings, library.conn).library()
    assert (entry.name, entry.link) == ("My <stream>", LINK)
    assert sorted(s.title for s in entry.shorts) == ["First", "Second"]


def test_planning_changes_nothing(library: Library) -> None:
    plan = DeletionService(library.settings, library.conn).plan([library.video.id])
    assert plan.video_ids == (library.video.id,) and len(plan.project_ids) == 2
    assert plan.size_bytes > 200 and not plan.busy and plan.on_youtube == 0
    assert library.original.exists() and library.count("short_projects") == 2
    assert not library.settings.trash_path.exists()


def test_deleting_a_video_moves_everything_it_made_to_the_trash(library: Library) -> None:
    settings = library.settings
    library.upload(library.first.id, "yt123")
    queue = JobQueue(library.conn)
    job_id, _ = queue.enqueue_production({}, url=LINK)
    queue.claim("w")
    assert queue.fail(job_id, "x", worker_id="w")
    content = library.original.read_bytes()
    done = DeletionService(settings, library.conn).delete([library.video.id])
    assert done.on_youtube == 1
    gone = [library.original, library.derived, library.parts, library.folder]
    for path in [*gone, *library.first_files, *library.second_files]:
        assert not path.exists(), path
    assert _trashed(settings, library.original)[0].read_bytes() == content
    assert _trashed(settings, library.derived) and _trashed(settings, library.first_files[3])
    for table in ("videos", "short_projects", "short_renders", "youtube_uploads",
                  "video_urls", "video_sources", "jobs"):  # fmt: skip
        assert library.count(table) == 0, table
    # the owner's own file, the audit log and the folders themselves stay
    assert library.source.exists() and library.audit.exists()
    assert settings.originals_dir.is_dir() and settings.exports_dir.is_dir()
    assert not library.conn.execute("PRAGMA foreign_key_check").fetchall()


def test_a_deleted_link_can_be_imported_again(library: Library, ingest: IngestService) -> None:
    DeletionService(library.settings, library.conn).delete([library.video.id])
    assert VideoUrlRepository(library.conn).get("youtube:abcdefghijk") is None
    again = ingest.import_video(library.source)
    assert (library.settings.originals_dir / again.video.vault_relpath).exists()


def test_deleting_one_short_keeps_the_video_and_the_other(library: Library) -> None:
    library.upload(library.first.id, None)
    done = DeletionService(library.settings, library.conn).delete(project_ids=[library.first.id])
    assert done.project_ids == (library.first.id,) and done.video_ids == ()
    assert not any(p.exists() for p in library.first_files)
    assert all(p.exists() for p in library.second_files)
    assert library.original.exists() and library.derived.exists()
    assert library.count("videos") == 1 and library.count("short_projects") == 1
    assert library.count("youtube_uploads") == 0


def test_some_videos_can_be_deleted_and_the_rest_kept(
    library: Library, ingest: IngestService, make_media: MakeMedia
) -> None:
    other = ingest.import_video(make_media("Other.mp4")).video
    DeletionService(library.settings, library.conn).delete([other.id, 999])
    assert [v.id for v in VideoRepository(library.conn).list_recent()] == [library.video.id]
    assert library.original.exists() and all(p.exists() for p in library.first_files)


@pytest.mark.parametrize("payload", ["url", "video", "render", "upload"])
def test_work_in_progress_blocks_deletion(library: Library, payload: str) -> None:
    queue = JobQueue(library.conn)
    render = ShortRepository(library.conn).list_renders(library.first.id)[0]
    if payload == "url":
        queue.enqueue_production({}, url=LINK)
    elif payload == "video":
        queue.enqueue_clip_analysis(library.video.id)
    elif payload == "render":
        queue.enqueue_short_render(render.id, library.video.id)
    else:
        upload_id = library.upload(library.first.id, None)
        queue.enqueue("upload_youtube", {"upload_id": upload_id})
    service = DeletionService(library.settings, library.conn)
    done = service.delete([library.video.id], [library.first.id])
    assert done.empty and done.busy
    assert library.original.exists() and all(p.exists() for p in library.first_files)
    assert library.count("short_projects") == 2


def test_rendering_one_short_does_not_block_another(library: Library) -> None:
    render = ShortRepository(library.conn).list_renders(library.first.id)[0]
    JobQueue(library.conn).enqueue_short_render(render.id, library.video.id)
    done = DeletionService(library.settings, library.conn).delete(project_ids=[library.second.id])
    assert done.project_ids == (library.second.id,) and not done.busy


def test_a_failed_move_changes_nothing(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    real = TrashMove.move

    def half(self: TrashMove, paths: list[Path]) -> None:
        real(self, paths[:2])
        raise DeletionError("disk says no")

    monkeypatch.setattr(TrashMove, "move", half)
    with pytest.raises(DeletionError):
        DeletionService(library.settings, library.conn).delete([library.video.id])
    for path in [library.original, library.derived, library.parts, *library.first_files]:
        assert path.exists(), path
    assert library.count("videos") == 1 and library.count("short_projects") == 2


def test_an_unusable_trash_folder_changes_nothing(library: Library) -> None:
    _file(library.settings.trash_path)  # a file where the folder should be
    with pytest.raises(DeletionError, match="to the Trash"):
        DeletionService(library.settings, library.conn).delete([library.video.id])
    assert library.original.exists() and library.count("videos") == 1


def test_only_files_inside_the_media_folders_are_moved(library: Library, tmp_path: Path) -> None:
    outside = _file(tmp_path / "mine" / "keep.mp4")
    link = library.settings.derived_dir / "shorts" / "thumbs" / "r1_link.jpg"
    link.symlink_to(outside)
    library.conn.execute("UPDATE short_renders SET output_path = ?", (str(outside),))
    sneaky = library.settings.exports_dir / ".." / ".." / "mine" / "keep.mp4"
    service = DeletionService(library.settings, library.conn)
    assert service._safe_paths([outside, link, sneaky, library.settings.exports_dir]) == ()
    service.delete([library.video.id])
    assert outside.read_bytes() == b"x" * 10 and link.is_symlink()


def test_a_missing_file_does_not_stop_the_rest(library: Library) -> None:
    library.first_files[0].unlink()
    DeletionService(library.settings, library.conn).delete([library.video.id])
    assert library.count("videos") == 0 and not library.original.exists()


def test_a_deleted_shorts_thumbnails_go_with_it(library: Library) -> None:
    picture = _file(
        thumbnail_folder(library.settings, library.first.id) / "design-0123456789ab.jpg"
    )
    kept = _file(thumbnail_folder(library.settings, library.second.id) / "design-0123456789ab.jpg")
    service = DeletionService(library.settings, library.conn)
    service.delete(project_ids=[library.first.id])
    assert not picture.exists() and kept.exists()
