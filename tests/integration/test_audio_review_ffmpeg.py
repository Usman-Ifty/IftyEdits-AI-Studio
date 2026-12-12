"""Audio review against real FFmpeg on generated tones."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from iftyedits.adapters.audio_review import review_audio
from iftyedits.core.errors import ExternalToolError

pytestmark = pytest.mark.ffmpeg


def _make(path: Path, source: str) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-t", "3", str(path)],
        check=True,
        timeout=60,
    )
    return path


def test_a_normal_tone_has_no_problems(tmp_path: Path) -> None:
    clip = _make(tmp_path / "tone.wav", "sine=frequency=440:duration=3,volume=2")
    review = review_audio(clip, 3.0)
    assert review.ok and review.mean_db is not None and -30 < review.mean_db < -5


def test_a_silent_file_is_reported_not_called_fine(tmp_path: Path) -> None:
    clip = _make(tmp_path / "quiet.wav", "anullsrc=r=44100:cl=mono")
    review = review_audio(clip, 3.0)
    assert not review.ok


def test_an_unreadable_file_raises_a_domain_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"not audio")
    with pytest.raises(ExternalToolError):
        review_audio(broken, 3.0)
