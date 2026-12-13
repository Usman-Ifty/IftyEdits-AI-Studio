"""Transcription backends producing word-level timestamps.

faster-whisper is an optional dependency, imported lazily so the rest of the
package works without it. Model weights are downloaded into ``models_dir``,
never into the repository.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Protocol

from iftyedits.core.errors import PipelineCancelledError, ProviderUnavailableError
from iftyedits.core.transcript import Word


class Transcriber(Protocol):
    """Anything that turns an audio/video file into timed words."""

    def transcribe(self, path: Path, cancelled: Callable[[], bool] | None = None) -> list[Word]:
        """Return all spoken words with timestamps; stop early if ``cancelled()`` turns true."""
        ...


def words_from_segments(segments: Iterable[Any]) -> list[Word]:
    """Convert faster-whisper segments (with ``.words``) to Word objects."""
    out: list[Word] = []
    for segment in segments:
        for w in getattr(segment, "words", None) or []:
            text = str(w.word).strip()
            if text:
                out.append(Word(text, float(w.start), float(max(w.end, w.start))))
    return out


class FasterWhisperTranscriber:
    """CPU int8 faster-whisper backend."""

    def __init__(self, model_size: str, models_dir: Path, language: str | None = None) -> None:
        try:
            module = importlib.import_module("faster_whisper")
        except ImportError as exc:
            raise ProviderUnavailableError(
                "faster-whisper is not installed; run: uv add faster-whisper"
            ) from exc
        self._model = module.WhisperModel(
            model_size, device="cpu", compute_type="int8", download_root=str(models_dir)
        )
        self._language = language

    def transcribe(self, path: Path, cancelled: Callable[[], bool] | None = None) -> list[Word]:
        """Transcribe with word timestamps and VAD filtering, checking for cancel per segment."""
        segments, _info = self._model.transcribe(
            str(path), word_timestamps=True, vad_filter=True, language=self._language
        )
        collected: list[Any] = []
        for segment in segments:  # lazy generator: decoding happens while iterating
            if cancelled is not None and cancelled():
                raise PipelineCancelledError("Cancelled during transcription")
            collected.append(segment)
        return words_from_segments(collected)
