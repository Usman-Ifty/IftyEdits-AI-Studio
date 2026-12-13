"""Integration tests using tiny synthetic media generated at test time."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from iftyedits.adapters.ffmpeg import detect_black, detect_silences, probe
from iftyedits.core.errors import MediaToolError

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed"),
]


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    out = tmp_path / "t.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=160x90:d=3:r=10",
         "-f", "lavfi", "-i", "sine=f=440:d=1",
         "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
         "-filter_complex", "[1][2]concat=n=2:v=0:a=1[a]", "-map", "0:v", "-map", "[a]",
         "-t", "3", "-pix_fmt", "yuv420p", str(out)],
        check=True,
    )  # fmt: skip
    return out


def test_probe(clip: Path) -> None:
    info = probe(clip)
    assert (info.width, info.height, info.has_audio) == (160, 90, True)
    assert 2.5 < info.duration < 3.5


def test_detect_silence_and_black(clip: Path) -> None:
    assert detect_silences(clip, min_seconds=0.5)
    assert detect_black(clip)


def test_probe_missing_file(tmp_path: Path) -> None:
    with pytest.raises(MediaToolError):
        probe(tmp_path / "nope.mp4")
