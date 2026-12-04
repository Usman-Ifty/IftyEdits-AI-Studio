"""Short rendering with real FFmpeg on generated media (Phase 3)."""

from __future__ import annotations

import sqlite3
import subprocess
import wave
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageStat

from iftyedits.adapters.ffmpeg import FFmpeg
from iftyedits.adapters.ffprobe import FFprobe
from iftyedits.adapters.short_render import extract_frame, framed_still
from iftyedits.config import Settings
from iftyedits.core.errors import (
    ExternalToolError,
    InsufficientSpaceError,
    JobCancelledError,
    ShortConfigError,
    ShortRenderError,
)
from iftyedits.core.framing import FaceBox
from iftyedits.core.models import JobStatus, TranscriptSegment, Video
from iftyedits.core.shorts import (
    AudioSettings,
    CaptionStyle,
    PolishSettings,
    ShortConfig,
    ViewChange,
    apply_layout,
    compute_crop,
)
from iftyedits.pipeline.jobs import RENDER_SHORT, JobQueue
from iftyedits.pipeline.worker import Worker
from iftyedits.services.ingest import IngestService, build_vault
from iftyedits.services.shorts import ShortService
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.shorts import KIND_EXPORT, KIND_PREVIEW, ShortRepository
from iftyedits.storage.transcripts import TranscriptRepository
from iftyedits.storage.videos import VideoRepository
from tests.clip_db_fakes import save_transcript
from tests.clip_fakes import line_segment
from tests.integration.conftest import run_ffmpeg

pytestmark = pytest.mark.ffmpeg

H264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]


@pytest.fixture(scope="module")
def sources(ffmpeg: str, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("short_sources")

    def make(name: str, size: str, *, audio: bool, seconds: int = 12, rate: int = 30) -> None:
        args = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}"]
        if audio:
            args += ["-f", "lavfi", "-i", f"sine=frequency=330:duration={seconds}"]
            args += [*H264, "-c:a", "aac", "-shortest"]
        else:
            args += [*H264, "-an"]
        run_ffmpeg(ffmpeg, *args, str(root / name))

    make("land.mp4", "1280x720", audio=True)
    make("hd.mp4", "1920x1080", audio=True, rate=60)
    make("square.mp4", "720x720", audio=True)
    make("portrait.mp4", "720x1280", audio=True)
    make("silent.mp4", "1280x720", audio=False)
    return {p.name: p for p in root.iterdir()}


@pytest.fixture
def real_ingest(settings: Settings, db_conn: sqlite3.Connection) -> IngestService:
    return IngestService(
        settings, VideoRepository(db_conn), FFprobe(timeout_s=60), build_vault(settings)
    )


Setup = Callable[[str], tuple[ShortService, int]]


@pytest.fixture
def make_short(
    settings: Settings,
    db_conn: sqlite3.Connection,
    real_ingest: IngestService,
    sources: dict[str, Path],
) -> Iterator[Setup]:
    """Import a generated source, give it a transcript and open a project over 2 to 8 s."""

    def build(name: str) -> tuple[ShortService, int]:
        video = real_ingest.import_video(sources[name]).video
        save_transcript(
            db_conn,
            video,
            [
                line_segment(1.0, "hello there this is a test caption"),
                line_segment(4.0, "second line with Ünïcode and 日本語 text"),
            ],
        )
        queue = JobQueue(db_conn)
        service = ShortService(
            settings,
            VideoRepository(db_conn),
            TranscriptRepository(db_conn),
            ClipRepository(db_conn),
            ShortRepository(db_conn),
            queue,
            FFprobe(timeout_s=60),
            lambda: FFmpeg(settings.ffmpeg_path, settings.ffmpeg_timeout_s, encoder="libx264"),
        )
        project = _project(service, db_conn, video)
        return service, project

    yield build


def _project(service: ShortService, conn: sqlite3.Connection, video: Video) -> int:
    """A project without running clip analysis: insert through the repository."""
    config = ShortConfig(start_s=2.0, end_s=8.0)
    return service.shorts.create_project(
        video.id, f"test-{video.id}", "Test clip", 2.0, 8.0, config
    ).id


class _Cancelled:
    def is_set(self) -> bool:
        return True


def _probe(path: Path) -> dict[str, object]:
    info = FFprobe(timeout_s=60).probe(path)
    video = info.primary_video
    assert video is not None
    return {
        "w": video.width,
        "h": video.height,
        "duration": info.duration_s,
        "audio": bool(info.audio_streams),
    }


def _decode(ffmpeg: str, path: Path) -> None:
    done = subprocess.run(
        [ffmpeg, "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert done.stderr.strip() == ""


def _run(service: ShortService, kind: str = KIND_EXPORT, project: int = 1) -> Path:
    request = service.request_render(project, kind)
    assert request.created
    report = service.run_render(request.render.id)
    return report.output_path


@pytest.mark.parametrize("name", ["land.mp4", "hd.mp4", "square.mp4", "portrait.mp4"])
def test_export_is_verified_vertical_with_audio_for_every_source_shape(
    make_short: Setup, ffmpeg: str, name: str, settings: Settings
) -> None:
    service, project = make_short(name)
    out = _run(service, project=project)
    props = _probe(out)
    assert (props["w"], props["h"]) == (1080, 1920)
    assert props["audio"] is True
    assert abs(float(props["duration"]) - 6.0) < 0.3  # type: ignore[arg-type]
    _decode(ffmpeg, out)
    assert out.parent == settings.exports_dir / "shorts" / f"{Path(name).stem}-v1"
    assert out.suffix == ".mp4" and not out.name.startswith(".")
    row = service.shorts.list_renders(project)[0]
    assert row.status == "succeeded" and row.output_path == out and row.size_bytes
    assert not list((settings.exports_dir / "shorts" / ".partial").glob("*"))
    work = settings.derived_dir / "shorts" / "work"
    assert not work.exists() or not list(work.iterdir())


def test_source_without_audio_exports_silently_and_cleanly(make_short: Setup, ffmpeg: str) -> None:
    service, project = make_short("silent.mp4")
    out = _run(service, project=project)
    props = _probe(out)
    assert props["audio"] is False and (props["w"], props["h"]) == (1080, 1920)
    _decode(ffmpeg, out)


def test_preview_is_small_and_reuses_the_same_crop(make_short: Setup, ffmpeg: str) -> None:
    service, project = make_short("land.mp4")
    out = _run(service, KIND_PREVIEW, project)
    props = _probe(out)
    assert (props["w"], props["h"]) == (540, 960)
    assert "previews" in out.parts
    _decode(ffmpeg, out)
    again = service.request_render(project, KIND_PREVIEW)
    assert not again.created and again.render.output_path == out


def test_polish_and_audio_settings_render(make_short: Setup, ffmpeg: str) -> None:
    service, project = make_short("hd.mp4")
    config = ShortConfig(
        start_s=2.0,
        end_s=8.0,
        crop_position=0.2,
        audio=AudioSettings(volume_percent=150, fade_in_s=0.5, fade_out_s=0.5, normalize=True),
        polish=PolishSettings(fade_in_s=0.4, fade_out_s=0.4, brightness=0.05, contrast=1.1),
        text_overrides={0: "Corrected caption"},
    )
    service.save_config(project, config)
    out = _run(service, project=project)
    _decode(ffmpeg, out)
    assert _probe(out)["audio"] is True


def test_captions_are_actually_drawn(make_short: Setup, ffmpeg: str, tmp_path: Path) -> None:
    service, project = make_short("land.mp4")
    base = service.project(project).config
    from dataclasses import replace

    plain = replace(base, captions=replace(base.captions, enabled=False))
    service.save_config(project, plain)
    off = _run(service, project=project)
    service.save_config(project, base)
    on = _run(service, project=project)
    frame_off, frame_on = tmp_path / "off.raw", tmp_path / "on.raw"
    for src, dst in ((off, frame_off), (on, frame_on)):
        run_ffmpeg(
            ffmpeg, "-ss", "1.5", "-i", str(src), "-frames:v", "1", "-f", "rawvideo",
            "-pix_fmt", "gray", str(dst),
        )  # fmt: skip
    assert frame_off.read_bytes() != frame_on.read_bytes()
    assert frame_on.stat().st_size == frame_off.stat().st_size == 1080 * 1920


def test_second_export_never_overwrites_the_first(make_short: Setup) -> None:
    service, project = make_short("land.mp4")
    first = _run(service, project=project)
    before = first.read_bytes()
    same = service.request_render(project, KIND_EXPORT)
    assert not same.created and same.render.output_path == first
    forced = service.request_render(project, KIND_EXPORT, force=True)
    assert forced.created
    second = service.run_render(forced.render.id).output_path
    assert second != first and second.name.endswith("-2.mp4")
    assert first.read_bytes() == before


def test_stale_collision_gets_a_new_name(make_short: Setup, settings: Settings) -> None:
    service, project = make_short("land.mp4")
    request = service.request_render(project, KIND_EXPORT)
    from iftyedits.services.shorts import export_stem

    video = service.videos.get(service.project(project).video_id)
    assert video is not None
    stem = export_stem(video, service.project(project).config, request.render.config_hash)
    squatter = settings.exports_dir / "shorts" / "land-v1" / f"{stem}.mp4"
    squatter.parent.mkdir(parents=True, exist_ok=True)
    squatter.write_bytes(b"someone else's file")
    out = service.run_render(request.render.id).output_path
    assert out != squatter and squatter.read_bytes() == b"someone else's file"


def test_failed_encode_leaves_no_partial_and_marks_the_row(
    make_short: Setup, settings: Settings
) -> None:
    service, project = make_short("land.mp4")

    class Broken(FFmpeg):
        def run(self, args, **kwargs):  # type: ignore[no-untyped-def]
            partial = next(Path(a) for a in args if a.endswith(".partial"))
            partial.write_bytes(b"half a file")
            raise ExternalToolError("ffmpeg exploded")

    service.transcoder = lambda: Broken(settings.ffmpeg_path, 30, encoder="libx264")
    request = service.request_render(project, KIND_EXPORT)
    with pytest.raises(ExternalToolError):
        service.run_render(request.render.id)
    row = service.shorts.get_render(request.render.id)
    assert row is not None and row.status == "failed" and row.error
    assert row.output_path is None
    assert not list((settings.exports_dir / "shorts").rglob("*.mp4"))
    assert not list((settings.exports_dir / "shorts" / ".partial").glob("*"))
    retry = service.request_render(project, KIND_EXPORT)
    assert retry.created and retry.render.id != request.render.id


def test_verification_failure_is_not_recorded_as_success(
    make_short: Setup, settings: Settings
) -> None:
    service, project = make_short("land.mp4")

    class Truncating(FFmpeg):
        def run(self, args, **kwargs):  # type: ignore[no-untyped-def]
            partial = next(Path(a) for a in args if a.endswith(".partial"))
            partial.write_bytes(b"not a video at all")

    service.transcoder = lambda: Truncating(settings.ffmpeg_path, 30, encoder="libx264")
    request = service.request_render(project, KIND_EXPORT)
    with pytest.raises(Exception):  # noqa: B017 - any verification error type
        service.run_render(request.render.id)
    row = service.shorts.get_render(request.render.id)
    assert row is not None and row.status == "failed"
    assert not list((settings.exports_dir / "shorts").rglob("*.mp4"))
    assert not list((settings.exports_dir / "shorts" / ".partial").glob("*"))


def test_cancel_mid_render_cleans_up(make_short: Setup, settings: Settings) -> None:
    service, project = make_short("land.mp4")
    request = service.request_render(project, KIND_EXPORT)
    with pytest.raises(JobCancelledError):
        service.run_render(request.render.id, cancel=_Cancelled())
    row = service.shorts.get_render(request.render.id)
    assert row is not None and row.status == "cancelled"
    assert not list((settings.exports_dir / "shorts").rglob("*.mp4"))


def test_out_of_range_request_is_rejected_before_queueing(make_short: Setup) -> None:
    service, project = make_short("land.mp4")
    with pytest.raises(ShortConfigError):
        service.save_config(project, ShortConfig(start_s=5.0, end_s=500.0))
    assert service.shorts.list_renders(project) == []


def test_worker_runs_a_render_job_with_progress_and_dedupes(
    make_short: Setup, settings: Settings, db_conn: sqlite3.Connection, ffmpeg: str
) -> None:
    service, project = make_short("land.mp4")
    first = service.request_render(project, KIND_EXPORT)
    second = service.request_render(project, KIND_EXPORT)
    assert first.created and not second.created and second.render.id == first.render.id
    worker = Worker(settings, worker_id="w-short", heartbeat_interval_s=0.05, poll_interval_s=0.01)
    try:
        assert worker.run(once=True) == 1
    finally:
        worker.close()
    queue = JobQueue(db_conn)
    job = queue.get(first.render.job_id or 0)
    assert job is not None and job.kind == RENDER_SHORT and job.status is JobStatus.SUCCEEDED
    assert job.result is not None and job.result["width"] == 1080
    row = ShortRepository(db_conn).get_render(first.render.id)
    assert row is not None and row.status == "succeeded" and row.output_path is not None
    _decode(ffmpeg, row.output_path)


def test_original_video_is_untouched(make_short: Setup, sources: dict[str, Path]) -> None:
    from iftyedits.storage.originals import sha256_file

    before = sha256_file(sources["land.mp4"])
    service, project = make_short("land.mp4")
    _run(service, project=project)
    assert sha256_file(sources["land.mp4"]) == before


def test_moving_crop_exports_a_valid_short(make_short: Setup, ffmpeg: str) -> None:
    service, project = make_short("land.mp4")
    service.save_config(
        project,
        ShortConfig(
            start_s=1.0, end_s=9.0, crop_path=((0.0, 0.0), (3.0, 0.0), (6.0, 1.0), (8.0, 1.0))
        ),
    )
    out = _run(service, project=project)
    props = _probe(out)
    assert (props["w"], props["h"]) == (1080, 1920)
    _decode(ffmpeg, out)


def test_suggest_path_returns_a_bounded_path_or_falls_back(make_short: Setup) -> None:
    service, project = make_short("land.mp4")
    path = service.suggest_path(project)
    assert path.method in {"follow", "steady", "center", "none"}
    assert all(0.0 <= p <= 1.0 for _, p in path.keyframes)
    portrait, pid = make_short("portrait.mp4")
    assert portrait.suggest_path(pid).method == "none"


class _RightSideFace:
    """Stands in for the model: one face on the right of every picture."""

    def detect(self, image: Path) -> list[FaceBox]:
        return [FaceBox(0.75, 0.2, 0.1, 0.25, 0.9)]


def test_suggest_path_frames_a_detected_face_and_exports(make_short: Setup, ffmpeg: str) -> None:
    service, project = make_short("land.mp4")
    service.faces = _RightSideFace()
    path = service.suggest_path(project)
    assert path.method == "steady"
    assert "faces" in path.note
    assert path.keyframes[0][1] > 0.8
    config = service.project(project).config
    service.save_config(project, replace(config, crop_position=path.keyframes[0][1]))
    out = _run(service, project=project)
    props = _probe(out)
    assert (props["w"], props["h"]) == (1080, 1920)
    _decode(ffmpeg, out)


def test_low_disk_space_fails_cleanly_before_encoding(
    make_short: Setup, settings: Settings
) -> None:
    service, project = make_short("land.mp4")
    service.settings = settings.model_copy(update={"min_free_bytes": 10**18})
    request = service.request_render(project, KIND_EXPORT)
    with pytest.raises(InsufficientSpaceError, match="GB is free"):
        service.run_render(request.render.id)
    row = service.shorts.get_render(request.render.id)
    assert row is not None and row.status == "failed" and "GB is free" in (row.error or "")
    assert not list((settings.exports_dir / "shorts").rglob("*.mp4"))
    assert not list((settings.exports_dir / "shorts" / ".partial").glob("*"))
    service.settings = settings  # space is back: a retry works
    retry = service.request_render(project, KIND_EXPORT)
    assert retry.created and service.run_render(retry.render.id).output_path.is_file()


def test_disk_full_during_encode_leaves_no_partial_and_a_readable_error(
    make_short: Setup, settings: Settings
) -> None:
    service, project = make_short("land.mp4")

    class DiskFull(FFmpeg):
        def run(self, args, **kwargs):  # type: ignore[no-untyped-def]
            partial = next(Path(a) for a in args if a.endswith(".partial"))
            partial.write_bytes(b"x" * 100)
            raise ExternalToolError(
                "ffmpeg failed (exit 1): av_interleaved_write_frame(): No space left on device"
            )

    service.transcoder = lambda: DiskFull(settings.ffmpeg_path, 30, encoder="libx264")
    request = service.request_render(project, KIND_EXPORT)
    with pytest.raises(ExternalToolError):
        service.run_render(request.render.id)
    row = service.shorts.get_render(request.render.id)
    assert row is not None and row.status == "failed" and "No space left" in (row.error or "")
    assert not list((settings.exports_dir / "shorts" / ".partial").glob("*"))


def test_repeated_export_reuses_the_finished_file(
    make_short: Setup, settings: Settings, ffmpeg: str
) -> None:
    service, project = make_short("land.mp4")
    first = service.request_render(project, KIND_EXPORT)
    one = service.run_render(first.render.id).output_path
    two = service.run_render(first.render.id).output_path  # finished: returned as is
    assert one == two
    again = service.request_render(project, KIND_EXPORT)
    assert not again.created and again.render.id == first.render.id
    files = list((settings.exports_dir / "shorts").rglob("*.mp4"))
    assert files == [one]
    _decode(ffmpeg, one)


@pytest.mark.parametrize(("layout", "facecam"), [("full", None), ("split", (0.7, 0.0, 0.3, 0.35))])
def test_layout_export_matches_the_preview(
    make_short: Setup,
    tmp_path: Path,
    layout: str,
    facecam: tuple[float, float, float, float] | None,
) -> None:
    """The finished file is laid out as the editor previews it."""
    service, project = make_short("land.mp4")
    config = replace(service.project(project).config, captions=CaptionStyle(enabled=False))
    service.save_config(project, apply_layout(config, layout, facecam))
    output = _run(service)
    assert _probe(output)["w"] == 1080 and _probe(output)["h"] == 1920
    tool = FFmpeg(service.settings.ffmpeg_path, 60, encoder="libx264")
    video = service.videos.get(service.project(project).video_id)
    assert video is not None
    source = extract_frame(tool, service.original_path(video), 5.0, tmp_path / "source.png")
    made = extract_frame(tool, output, 3.0, tmp_path / "made.png")
    expected = framed_still(
        Image.open(source),
        compute_crop(1280, 720),
        None,
        CaptionStyle(enabled=False),
        out_height=1920,
        layout=layout,
        facecam=facecam,
    )
    difference = ImageChops.difference(Image.open(made).convert("RGB"), expected)
    assert max(ImageStat.Stat(difference).mean) < 12


class _Translator:
    def __init__(self) -> None:
        self.calls: list[tuple[float, str | None]] = []

    def translate(
        self, audio: Path, language: str | None, *, cancel: object = None
    ) -> list[TranscriptSegment]:
        with wave.open(str(audio), "rb") as handle:
            assert (handle.getframerate(), handle.getnchannels()) == (16000, 1)
            self.calls.append((handle.getnframes() / 16000, language))
        return [
            TranscriptSegment(0.5, 2.5, "  Hello   in English  "),
            TranscriptSegment(3, 9, "Bye"),
        ]


def test_english_captions_are_translated_once_for_the_clip(
    make_short: Setup, db_conn: sqlite3.Connection
) -> None:
    service, project = make_short("land.mp4")
    db_conn.execute("UPDATE transcripts SET language = 'hi'")
    db_conn.commit()
    translator = _Translator()
    service.translator = translator
    config = service.save_config(
        project, replace(service.project(project).config, caption_language="english")
    )
    video_id = service.project(project).video_id
    assert service.translates(video_id, config) and service.cues(video_id, config) == []
    _run(service)
    assert len(translator.calls) == 1 and translator.calls[0][1] == "hi"
    assert translator.calls[0][0] == pytest.approx(6.0, abs=0.1)
    cues = service.cues(video_id, config)
    assert [(c.start_s, c.end_s, c.text) for c in cues] == [
        (0.5, 2.5, "Hello in English"),
        (3.0, 6.0, "Bye"),  # never past the end of the clip
    ]
    position = service.caption_segments(video_id, config)[0].position
    corrected = replace(config, text_overrides={position: "Fixed by hand"})
    assert service.cues(video_id, corrected)[0].text == "Fixed by hand"
    request = service.request_render(project, KIND_EXPORT, force=True)
    service.run_render(request.render.id)
    assert len(translator.calls) == 1  # the stored translation is reused


def test_english_speech_is_not_translated(make_short: Setup, db_conn: sqlite3.Connection) -> None:
    service, project = make_short("land.mp4")
    db_conn.execute("UPDATE transcripts SET language = 'en'")
    db_conn.commit()
    config = replace(service.project(project).config, caption_language="english")
    video_id = service.project(project).video_id
    assert not service.translates(video_id, config)
    assert service.cues(video_id, config)


def test_missing_translator_fails_the_render_clearly(
    make_short: Setup, db_conn: sqlite3.Connection
) -> None:
    service, project = make_short("land.mp4")
    db_conn.execute("UPDATE transcripts SET language = 'hi'")
    db_conn.commit()
    service.save_config(
        project, replace(service.project(project).config, caption_language="english")
    )
    request = service.request_render(project, KIND_EXPORT)
    with pytest.raises(ShortRenderError, match="English captions"):
        service.run_render(request.render.id)


@pytest.mark.parametrize("layout", ["crop", "split", "full"])
def test_a_part_of_a_short_is_shown_differently(
    make_short: Setup, ffmpeg: str, tmp_path: Path, layout: str
) -> None:
    service, project = make_short("land.mp4")
    base = service.project(project).config
    camera = (0.7, 0.0, 0.3, 0.35) if layout == "split" else None
    config = replace(
        apply_layout(base, layout, camera),
        captions=replace(base.captions, enabled=False),
        view_changes=(
            ViewChange(3.0, 4.0, position=0.0),
            ViewChange(5.0, 6.0, position=1.0),
            ViewChange(6.5, 7.5, "full"),
        ),
    )
    service.save_config(project, config)
    out = _run(service, project=project)
    source = service.original_path(service.videos.list_recent(-1)[0])
    # (seconds into the Short, view and place expected there)
    for at, view, position in (
        (0.5, layout, 0.5),
        (1.5, "crop", 0.0),
        (2.5, layout, 0.5),
        (3.5, "crop", 1.0),
        (5.0, "full", 0.5),
        (5.8, layout, 0.5),
    ):
        got = extract_frame(service.transcoder(), out, at, tmp_path / f"out_{at}.png")
        frame = extract_frame(service.transcoder(), source, 2.0 + at, tmp_path / f"in_{at}.png")
        with Image.open(got) as made, Image.open(frame) as original:
            wanted = {
                name: framed_still(
                    original,
                    compute_crop(1280, 720, place),
                    None,
                    config.captions,
                    out_height=1920,
                    layout=kind,
                    facecam=camera,
                )
                for name, kind, place in (
                    ("wanted", view, position),
                    ("left", "crop", 0.0),
                    ("right", "crop", 1.0),
                    ("usual", layout, 0.5),
                    ("whole", "full", 0.5),
                )
            }
            errors = {
                name: sum(ImageStat.Stat(ImageChops.difference(made.convert("RGB"), s)).mean) / 3
                for name, s in wanted.items()
            }
        assert errors["wanted"] <= min(errors.values()) + 0.01, (at, errors)
        assert errors["wanted"] < 15, (at, errors)


@pytest.mark.parametrize("name", ["land.mp4", "silent.mp4"])
def test_joined_shorts_export_as_one_verified_file(
    make_short: Setup, ffmpeg: str, name: str, settings: Settings
) -> None:
    service, project = make_short(name)
    video_id = service.project(project).video_id
    service.save_config(project, ShortConfig(start_s=1.0, end_s=4.5))
    second = service.shorts.create_project(
        video_id, "test-second", "Second", 5.0, 9.0, ShortConfig(start_s=5.0, end_s=9.0)
    )
    joined = service.join([second.id, project], "Both")
    assert joined.config.total_s == pytest.approx(7.5)
    assert service.join([second.id, project]).id == joined.id
    out = _run(service, project=joined.id)
    props = _probe(out)
    assert (props["w"], props["h"]) == (1080, 1920)
    assert props["audio"] is (name != "silent.mp4")
    assert abs(float(props["duration"]) - 7.5) < 0.4  # type: ignore[arg-type]
    _decode(ffmpeg, out)
    work = settings.derived_dir / "shorts" / "work"
    assert not work.exists() or not list(work.iterdir())


def test_shorts_that_overlap_or_repeat_cannot_be_joined(make_short: Setup) -> None:
    service, project = make_short("land.mp4")
    video_id = service.project(project).video_id
    other = service.shorts.create_project(
        video_id, "test-over", "Over", 6.0, 9.5, ShortConfig(start_s=6.0, end_s=9.5)
    )
    for bad in ([project], [project, project], [project, other.id]):
        with pytest.raises(ShortConfigError):
            service.join(bad)
