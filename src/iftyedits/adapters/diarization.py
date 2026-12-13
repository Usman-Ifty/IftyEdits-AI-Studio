"""Optional speaker diarization.

pyannote.audio is NOT a project dependency: it pulls in PyTorch, and its models are gated on
Hugging Face. To enable it: ``uv add pyannote.audio``, create a Hugging Face access token, accept
the conditions of ``pyannote/speaker-diarization-3.1`` and ``pyannote/segmentation-3.0`` on their
model pages, and set ``IFTYEDITS_HF_TOKEN``. Without all of that this module raises
``ProviderUnavailableError`` and the pipeline carries on without speaker labels (the camera
planner then relies on mouth motion alone).
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

from iftyedits.core.errors import ProviderUnavailableError
from iftyedits.core.transcript import Word

MODEL = "pyannote/speaker-diarization-3.1"


@dataclass(frozen=True, slots=True)
class Turn:
    """A time span attributed to one speaker label."""

    start: float
    end: float
    speaker: str


class Diarizer(Protocol):
    """Anything that labels who speaks when in a mono 16 kHz WAV."""

    def diarize(self, wav: Path) -> list[Turn]:
        """Return speaker turns."""
        ...


def assign_speakers(words: Sequence[Word], turns: Sequence[Turn]) -> list[Word]:
    """Label each word with the speaker whose turns overlap it most (unlabelled if none)."""
    labelled: list[Word] = []
    for word in words:
        overlap: dict[str, float] = {}
        for turn in turns:
            shared = min(word.end, turn.end) - max(word.start, turn.start)
            if shared > 0:
                overlap[turn.speaker] = overlap.get(turn.speaker, 0.0) + shared
        speaker = max(overlap, key=lambda k: overlap[k]) if overlap else word.speaker
        labelled.append(replace(word, speaker=speaker))
    return labelled


def turns_from_annotation(output: Any) -> list[Turn]:
    """Read turns from pyannote 3.x (``Annotation``) or 4.x (``DiarizeOutput``) results."""
    annotation = getattr(output, "speaker_diarization", output)
    return [
        Turn(float(segment.start), float(segment.end), str(label))
        for segment, _track, label in annotation.itertracks(yield_label=True)
    ]


class PyannoteDiarizer:
    """pyannote.audio pipeline on MPS when available, otherwise CPU."""

    def __init__(self, token: str | None, model: str = MODEL) -> None:
        if not token:
            raise ProviderUnavailableError(
                "Diarization needs a Hugging Face token: set IFTYEDITS_HF_TOKEN and accept the "
                f"model conditions for {model}"
            )
        try:
            module = importlib.import_module("pyannote.audio")
        except ImportError as exc:
            raise ProviderUnavailableError(
                "pyannote.audio is not installed; run: uv add pyannote.audio"
            ) from exc
        try:
            try:
                pipeline = module.Pipeline.from_pretrained(model, token=token)
            except TypeError:  # pyannote 3.x spells the argument use_auth_token
                pipeline = module.Pipeline.from_pretrained(model, use_auth_token=token)
        except Exception as exc:
            raise ProviderUnavailableError(
                f"Could not load {model}: check the token and that its conditions are accepted"
            ) from exc
        if pipeline is None:
            raise ProviderUnavailableError(
                f"Hugging Face refused access to {model}: accept its conditions with this token"
            )
        self._pipeline = pipeline
        self._move_to_mps()

    def _move_to_mps(self) -> None:
        try:
            torch = importlib.import_module("torch")
            if torch.backends.mps.is_available():
                self._pipeline.to(torch.device("mps"))
        except Exception:  # CPU fallback is always valid
            return

    def diarize(self, wav: Path) -> list[Turn]:
        """Run the pipeline on ``wav``."""
        return turns_from_annotation(self._pipeline(str(wav)))
