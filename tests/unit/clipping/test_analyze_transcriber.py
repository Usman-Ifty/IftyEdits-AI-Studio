"""Tests for discovery glue and the transcription adapter."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from iftyedits.adapters.transcriber import FasterWhisperTranscriber, words_from_segments
from iftyedits.core.errors import ProviderUnavailableError
from iftyedits.core.transcript import Word
from iftyedits.services.clipping.analyze import discover_clips
from iftyedits.services.clipping.boundaries import DurationTarget


def test_discover_clips_ranks_and_separates() -> None:
    toks = [f"w{i}." if i % 6 == 5 else f"w{i}" for i in range(240)]
    words = [Word(t, i * 0.5, i * 0.5 + 0.4) for i, t in enumerate(toks)]
    clips = discover_clips(words, DurationTarget(15, 30), limit=3)
    assert 1 <= len(clips) <= 3
    assert [c.score.total for c in clips] == sorted((c.score.total for c in clips), reverse=True)


def test_discover_clips_empty() -> None:
    assert discover_clips([]) == []


def test_words_from_segments_skips_blank_and_fixes_order() -> None:
    seg = SimpleNamespace(
        words=[
            SimpleNamespace(word=" Hi", start=0.0, end=0.4),
            SimpleNamespace(word="  ", start=0.4, end=0.5),
            SimpleNamespace(word="there.", start=0.5, end=0.4),
        ]
    )
    words = words_from_segments([seg, SimpleNamespace(words=None)])
    assert [(w.text, w.start, w.end) for w in words] == [("Hi", 0.0, 0.4), ("there.", 0.5, 0.5)]


def test_missing_faster_whisper_reports_clearly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(name: str) -> None:
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", fail)
    with pytest.raises(ProviderUnavailableError, match="faster-whisper"):
        FasterWhisperTranscriber("small", tmp_path)
