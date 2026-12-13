"""Diarization: speaker assignment and graceful unavailability (pyannote is never required)."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from iftyedits.adapters.diarization import (
    PyannoteDiarizer,
    Turn,
    assign_speakers,
    turns_from_annotation,
)
from iftyedits.config import Settings
from iftyedits.core.errors import ProviderUnavailableError
from iftyedits.core.transcript import Word


def test_assign_speakers_by_largest_overlap() -> None:
    words = [Word("a", 0.0, 1.0), Word("b", 1.9, 2.4), Word("c", 9.0, 9.5)]
    turns = [Turn(0.0, 2.0, "S1"), Turn(2.0, 5.0, "S2")]
    labelled = assign_speakers(words, turns)
    assert [w.speaker for w in labelled] == ["S1", "S2", None]  # b: 0.4s in S2 vs 0.1s in S1


class FakeAnnotation:
    def itertracks(self, yield_label: bool = False) -> list[Any]:
        seg = SimpleNamespace(start=0.0, end=2.5)
        return [(seg, "t0", "SPEAKER_00")]


def test_reads_pyannote_3_and_4_outputs() -> None:
    expected = [Turn(0.0, 2.5, "SPEAKER_00")]
    assert turns_from_annotation(FakeAnnotation()) == expected
    assert turns_from_annotation(SimpleNamespace(speaker_diarization=FakeAnnotation())) == expected


def test_unavailable_without_token_or_package(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ProviderUnavailableError, match="IFTYEDITS_HF_TOKEN"):
        PyannoteDiarizer(None)

    def missing(name: str) -> None:
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", missing)
    with pytest.raises(ProviderUnavailableError, match=r"uv add pyannote\.audio"):
        PyannoteDiarizer("token")


def _fake_module(from_pretrained: Any) -> Any:
    return SimpleNamespace(Pipeline=SimpleNamespace(from_pretrained=from_pretrained))


def test_gated_model_reports_licence_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib, "import_module", lambda n: _fake_module(lambda *a, **k: None))
    with pytest.raises(ProviderUnavailableError, match="conditions"):
        PyannoteDiarizer("token")

    def boom(*a: Any, **k: Any) -> None:
        raise OSError("401")

    monkeypatch.setattr(importlib, "import_module", lambda n: _fake_module(boom))
    with pytest.raises(ProviderUnavailableError, match="token"):
        PyannoteDiarizer("token")


def test_works_with_either_keyword_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    class Pipe:
        def __call__(self, path: str) -> FakeAnnotation:
            return FakeAnnotation()

    def old_style(model: str, use_auth_token: str | None = None) -> Pipe:
        return Pipe()  # pyannote 3.x: rejects ``token=`` with TypeError

    def torchless(name: str) -> Any:
        if name == "torch":
            raise ImportError(name)
        return _fake_module(old_style)

    monkeypatch.setattr(importlib, "import_module", torchless)
    assert PyannoteDiarizer("t").diarize(Path("x.wav")) == [Turn(0.0, 2.5, "SPEAKER_00")]


def test_token_comes_from_env_and_is_not_printed() -> None:
    s = Settings.from_env({"IFTYEDITS_HF_TOKEN": "hf_secret_value"})
    assert s.hf_token == "hf_secret_value"  # noqa: S105
    assert "hf_secret_value" not in repr(s)
    assert Settings.from_env({}).hf_token is None
