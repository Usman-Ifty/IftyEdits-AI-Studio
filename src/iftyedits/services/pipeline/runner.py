"""Orchestrates import -> transcribe -> analyse -> store, and render -> quality check -> store.

Stages are resumable: the transcript is cached on disk keyed by the original's SHA-256, so a
retry after failure or cancellation skips completed work.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from iftyedits.adapters import ffmpeg
from iftyedits.adapters.diarization import Diarizer, assign_speakers
from iftyedits.adapters.faces import FaceDetector, HaarFaceDetector
from iftyedits.adapters.transcriber import Transcriber
from iftyedits.config import Settings
from iftyedits.core.clips import ScoreWeights
from iftyedits.core.errors import PipelineCancelledError
from iftyedits.core.transcript import Word
from iftyedits.services.clipping.analyze import discover_clips
from iftyedits.services.clipping.boundaries import DurationTarget
from iftyedits.services.editing.framing import check_framing
from iftyedits.services.editing.render import PRESETS, render_edit
from iftyedits.services.editing.tracking import plan_camera
from iftyedits.services.quality.checks import QualityReport, check_clip, with_framing
from iftyedits.storage.db import Database
from iftyedits.storage.originals import OriginalsVault

logger = logging.getLogger(__name__)

Progress = Callable[[str, float], None]
CancelCheck = Callable[[], bool]


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """Outcome of analysing one video."""

    video_id: int
    original: Path
    candidate_ids: list[int]
    transcript_cached: bool


def _noop(_stage: str, _fraction: float) -> None:
    return None


def _transcript_path(settings: Settings, sha256: str) -> Path:
    return settings.derived_dir / "transcripts" / f"{sha256}.json"


def load_transcript(settings: Settings, sha256: str) -> list[Word]:
    """Read the cached word-level transcript of an original."""
    data = json.loads(_transcript_path(settings, sha256).read_text(encoding="utf-8"))
    return [Word(w["text"], w["start"], w["end"], w.get("speaker")) for w in data]


def _save_transcript(settings: Settings, sha256: str, words: list[Word]) -> None:
    path = _transcript_path(settings, sha256)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [
        {"text": w.text, "start": w.start, "end": w.end, "speaker": w.speaker} for w in words
    ]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    tmp.replace(path)


def analyze_video(
    settings: Settings,
    db: Database,
    source: Path,
    transcriber: Transcriber,
    config_name: str = "default",
    target: DurationTarget | None = None,
    weights: ScoreWeights | None = None,
    limit: int = 10,
    progress: Progress = _noop,
    cancelled: CancelCheck = lambda: False,
    diarizer: Diarizer | None = None,
) -> AnalysisResult:
    """Import ``source`` into the vault, transcribe it, and store ranked candidates."""

    def checkpoint(stage: str, fraction: float) -> None:
        if cancelled():
            raise PipelineCancelledError(f"Cancelled before {stage}")
        progress(stage, fraction)

    began = time.monotonic()
    checkpoint("import", 0.0)
    imported = OriginalsVault(settings.originals_dir).import_file(source)
    info = ffmpeg.probe(imported.path)
    video_id = db.add_video(imported.sha256, source.name, info.duration, imported.path)

    checkpoint("transcribe", 0.15)
    cached = _transcript_path(settings, imported.sha256).is_file()
    if cached:
        words = load_transcript(settings, imported.sha256)
    else:
        words = transcriber.transcribe(imported.path, cancelled)
        _save_transcript(settings, imported.sha256, words)

    if diarizer is not None and not any(w.speaker for w in words):
        checkpoint("diarize", 0.45)
        wav = ffmpeg.extract_audio(imported.path, settings.derived_dir / f"{imported.sha256}.wav")
        words = assign_speakers(words, diarizer.diarize(wav))
        _save_transcript(settings, imported.sha256, words)

    checkpoint("scenes", 0.6)
    scene_cuts = ffmpeg.detect_scenes(imported.path) if info.width else []

    checkpoint("discover", 0.8)
    clips = discover_clips(words, target, weights, limit, scene_cuts)
    candidate_ids = db.save_candidates(video_id, config_name, clips)
    db.add_run(video_id, config_name, time.monotonic() - began, len(clips))
    progress("done", 1.0)
    return AnalysisResult(video_id, imported.path, candidate_ids, cached)


def render_candidate(
    settings: Settings,
    db: Database,
    candidate_id: int,
    preset_name: str,
    target: DurationTarget | None = None,
    detector: FaceDetector | None = None,
    music: Path | None = None,
) -> tuple[Path, QualityReport]:
    """Render a stored candidate (using its current, possibly user-edited bounds) and check it."""
    candidate = db.get_candidate(candidate_id)
    video = db.video_for_candidate(candidate_id)
    original = Path(video["original_path"])
    words = load_transcript(settings, video["sha256"])
    out = (
        settings.derived_dir / "clips" / f"{video['sha256'][:12]}_{candidate_id}_{preset_name}.mp4"
    )
    preset = PRESETS[preset_name]
    camera = None
    if preset.face_aware:
        info = ffmpeg.probe(original)
        in_clip = [w for w in words if w.end > candidate["start"] and w.start < candidate["end"]]
        camera = plan_camera(
            original, candidate["start"], candidate["end"], in_clip,
            detector or HaarFaceDetector(), info.width or 0, info.height or 0,
            want_stack=preset.two_person,
        )  # fmt: skip
    began = time.monotonic()
    result = render_edit(
        original, candidate["start"], candidate["end"], out, preset, settings, words,
        None, music, camera,
    )  # fmt: skip
    render_seconds = time.monotonic() - began
    span = target or DurationTarget(1.0, 180.0)
    report = check_clip(
        result.path, span.min_seconds, span.max_seconds, caption_times=result.caption_spans or None
    )
    if camera and camera.frames_with_faces:
        report = with_framing(
            report,
            check_framing(
                result.path, result.duration, detector or HaarFaceDetector(),
                camera.frames_with_faces, camera.frames_sampled,
            ),
        )  # fmt: skip
    details = {c.name: f"{c.status.value}: {c.message}" for c in report.checks}
    if camera is not None:
        ratio = camera.confident_ratio
        details["camera_plan"] = (
            f"{camera.layout} layout, {camera.frames_with_faces}/{camera.frames_sampled} sampled "
            f"frames with faces, {len(camera.keyframes)} pan keyframes, speaker evidence "
            + ("n/a" if ratio is None else f"{ratio:.0%}")
        )
    db.add_render(candidate_id, preset_name, result.path, report.passed, details, render_seconds)
    return result.path, report
