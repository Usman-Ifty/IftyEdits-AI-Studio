"""Measure sampled frames of an exported file. Read only: the file is never changed."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from iftyedits.core import visual_review as vr
from iftyedits.core.errors import ExternalToolError

_TIMEOUT_S = 60.0
_WIDTH = 270
_EDGE = 60.0
"""A horizontal brightness jump this large counts as a stroke edge."""
_BAND_MIN_ROWS = 6
_BAND_DENSITY = 0.05
_BAND_VS_MEDIAN = 3.0


def frame_stats(image: Image.Image) -> vr.FrameStats:
    """Sharpness, brightness, contrast and any text-like band of one frame."""
    gray = image.convert("L")
    height = max(2, round(gray.height * _WIDTH / max(1, gray.width)))
    arr = np.asarray(gray.resize((_WIDTH, height)), dtype=np.float64)
    lap = arr[1:-1, 1:-1] * 4 - arr[:-2, 1:-1] - arr[2:, 1:-1] - arr[1:-1, :-2] - arr[1:-1, 2:]
    sharpness = float(np.percentile(np.abs(lap), 99))
    return vr.FrameStats(sharpness, float(arr.mean()), float(arr.std()), _text_band(arr))


def _text_band(arr: NDArray[np.float64]) -> tuple[float, float] | None:
    """Rows whose many short horizontal strokes stand out from the rest of the frame."""
    density = (np.abs(np.diff(arr, axis=1)) > _EDGE).mean(axis=1)
    cutoff = max(_BAND_DENSITY, _BAND_VS_MEDIAN * (float(np.median(density)) + 0.01))
    hot = density > cutoff
    best: tuple[int, int] | None = None
    start: int | None = None
    for row, flag in enumerate([*hot, False]):
        if flag and start is None:
            start = row
        elif not flag and start is not None:
            if row - start >= _BAND_MIN_ROWS and (best is None or row - start > best[1] - best[0]):
                best = (start, row)
            start = None
    if best is None or best[1] - best[0] > len(density) * 0.25:
        return None  # a tall busy area is picture detail, not a line of text
    return best[0] / len(density), best[1] / len(density)


def review_picture(
    path: Path, duration_s: float, *, samples: int = 6, binary: str = "ffmpeg"
) -> vr.VisualReview:
    """Sample frames across ``path`` and judge them. Raises ``ExternalToolError`` on failure."""
    stats: list[vr.FrameStats] = []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(samples):
            at = max(0.0, duration_s * (i + 0.5) / samples)
            out = Path(tmp) / f"f{i}.png"
            try:
                proc = subprocess.run(  # noqa: S603 - argument list, no shell
                    [binary, "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{at:.3f}",
                     "-i", str(path), "-frames:v", "1", "-vf", f"scale={_WIDTH * 2}:-2",
                     "-y", str(out)],
                    capture_output=True,
                    timeout=_TIMEOUT_S,
                    check=False,
                )  # fmt: skip
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ExternalToolError(f"Could not read the picture: {exc}") from exc
            if proc.returncode == 0 and out.is_file():
                with Image.open(out) as frame:
                    stats.append(frame_stats(frame))
    return vr.judge(stats)
