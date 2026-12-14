"""Picture review on a real generated video (needs FFmpeg)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from iftyedits.adapters.visual_review import review_picture

pytestmark = pytest.mark.ffmpeg


def make(path: Path, source: str) -> Path:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", source, "-t", "3",
         "-pix_fmt", "yuv420p", "-y", str(path)],
        check=True,
    )  # fmt: skip
    return path


def test_a_flat_dark_video_is_reported(tmp_path: Path) -> None:
    clip = make(tmp_path / "flat.mp4", "color=c=black:s=360x640:r=10")
    review = review_picture(clip, 3.0)
    assert review.frames >= 3
    assert any("dark" in p for p in review.problems)


def test_a_detailed_video_reads_sharp(tmp_path: Path) -> None:
    clip = make(tmp_path / "detail.mp4", "mandelbrot=s=360x640:r=10")
    review = review_picture(clip, 3.0)
    assert review.frames >= 3 and review.sharpness is not None
    assert not any("blurry" in p for p in review.problems)
