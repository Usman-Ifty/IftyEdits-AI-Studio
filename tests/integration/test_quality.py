"""Quality engine tests on synthetic clips."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from iftyedits.services.quality.checks import Status, check_clip

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed"),
]


def render(path: Path, size: str, source: str = "testsrc2", audio: bool = True) -> Path:
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"{source}{'=' if '=' not in source else ':'}s={size}:d=3:r=10",
    ]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=f=300:d=3"]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", "-t", "3", str(path)], check=True)
    return path


def by_name(report, name: str):  # type: ignore[no-untyped-def]
    return next(c for c in report.checks if c.name == name)


def test_good_clip_passes_but_unverified_blocks(tmp_path: Path) -> None:
    r = check_clip(render(tmp_path / "a.mp4", "180x320"), 2, 5, caption_times=[(0.0, 1.0)])
    assert not r.failures
    assert by_name(r, "framing").status is Status.UNVERIFIED
    assert not r.passed


def test_wrong_aspect_black_and_no_audio_fail(tmp_path: Path) -> None:
    r = check_clip(render(tmp_path / "b.mp4", "320x180", "color=c=black", audio=False), 2, 5)
    names = {c.name for c in r.failures}
    assert {"aspect_ratio", "black_frames", "audio"} <= names
    assert by_name(r, "caption_timing").status is Status.UNVERIFIED


def test_duration_and_caption_failures(tmp_path: Path) -> None:
    r = check_clip(render(tmp_path / "c.mp4", "180x320"), 10, 20, caption_times=[(0.0, 9.0)])
    assert {"duration", "caption_timing"} <= {c.name for c in r.failures}


def test_empty_and_missing_output(tmp_path: Path) -> None:
    empty = tmp_path / "e.mp4"
    empty.write_bytes(b"")
    assert check_clip(empty, 1, 5).failures[0].name == "output"
    assert check_clip(tmp_path / "none.mp4", 1, 5).failures[0].name == "output"
    junk = tmp_path / "j.mp4"
    junk.write_bytes(b"not media")
    assert check_clip(junk, 1, 5).failures[0].name == "output"


def test_fully_silent_audio_is_detected_and_fails_check(tmp_path: Path) -> None:
    """Regression: silence running to EOF has no silence_end marker in ffmpeg output."""
    path = tmp_path / "mute.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=180x320:d=3:r=10",
         "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "3", "-pix_fmt", "yuv420p",
         str(path)],
        check=True,
    )  # fmt: skip
    from iftyedits.adapters.ffmpeg import detect_silences

    spans = detect_silences(path, min_seconds=0.5)
    assert spans and spans[0][1] == pytest.approx(3.0, abs=0.2)
    assert "audio" in {c.name for c in check_clip(path, 2, 5).failures}
