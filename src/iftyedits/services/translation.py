"""English captions for one clip, translated on this computer and kept as a small file.

The translation of a clip range is made once by the worker, saved under the derived folder
and read from there by the editor. The transcript and the original are never changed.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from iftyedits.adapters.faster_whisper import FasterWhisperTranscriber
from iftyedits.adapters.model_store import build_model_store
from iftyedits.config import Settings
from iftyedits.core.errors import TranscriptionError
from iftyedits.core.models import StoredSegment, TranscriptionOptions, TranscriptSegment
from iftyedits.core.protocols import CancelToken

ENGLISH_POSITION_BASE = 1_000_000_000
"""Positions of translated segments start here, so corrections of them never collide with
corrections of transcript segments. The rest is the segment's start in the video, in ms."""


class LocalTranslator:
    """Implements :class:`iftyedits.core.protocols.SpeechTranslator` with faster-whisper."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._engine = FasterWhisperTranscriber()

    def translate(
        self, audio: Path, language: str | None, *, cancel: CancelToken | None = None
    ) -> Sequence[TranscriptSegment]:
        """English segments of ``audio`` with the configured translation model."""
        name = self.settings.translation_model
        store = build_model_store(self.settings)
        if not store.verify(name):
            raise TranscriptionError(
                f"English captions need the {name} speech model. "
                f"Run `uv run iftyedits models download {name}`, or choose captions as spoken."
            )
        options = TranscriptionOptions(
            model=name,
            language=language,
            vad_filter=self.settings.transcription_vad,
            beam_size=self.settings.transcription_beam_size,
            compute_type=self.settings.transcription_compute_type,
            cpu_threads=self.settings.transcription_cpu_threads,
        )
        return self._engine.translate(audio, store.path(name), options, cancel=cancel)


def translation_name(video_sha256: str, start_s: float, end_s: float, model: str) -> str:
    """File name that identifies the video, the clip range and the model."""
    return f"{video_sha256[:16]}_{round(start_s * 1000)}-{round(end_s * 1000)}_{model}.json"


def save_translation(
    path: Path, segments: Sequence[TranscriptSegment], start_s: float, end_s: float
) -> None:
    """Store translated segments (timed from the clip start) in video time, atomically."""
    rows = []
    for segment in segments:
        begin = min(end_s, start_s + max(0.0, segment.start_s))
        finish = min(end_s, start_s + max(0.0, segment.end_s))
        text = " ".join(segment.text.split())
        if text and finish > begin:
            rows.append({"start_s": round(begin, 3), "end_s": round(finish, 3), "text": text})
    partial = path.with_name(f".{path.name}.partial")
    partial.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    partial.replace(path)


def load_translation(path: Path) -> list[StoredSegment] | None:
    """The stored segments, or ``None`` when there is no readable translation."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        return [
            StoredSegment(
                id=0,
                transcript_id=0,
                position=ENGLISH_POSITION_BASE + round(float(row["start_s"]) * 1000),
                start_s=float(row["start_s"]),
                end_s=float(row["end_s"]),
                text=str(row["text"]),
                avg_logprob=None,
                no_speech_prob=None,
            )
            for row in rows
        ]
    except (OSError, ValueError, KeyError, TypeError):
        return None
