"""How much a mouth moves in one face area, to tell which camera's person is talking.

FFmpeg writes small grey pictures of the face area; the movement in the lower part of the
face beyond that of the upper part is mostly speech (head movement shifts both alike). The
typical moment counts, so someone who leans or waves for a second does not win.
Nothing about who the person is gets computed or stored.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import numpy as np

from iftyedits.core.errors import ExternalToolError
from iftyedits.core.framing import FaceBox
from iftyedits.core.protocols import MediaTranscoder

logger = logging.getLogger(__name__)

SIDE = 48
FPS = 12
MAX_SECONDS = 40.0
"""Longest stretch measured; the middle of a longer clip is used."""


def mouth_motion(
    ffmpeg: MediaTranscoder,
    source: Path,
    start_s: float,
    duration_s: float,
    face: FaceBox,
    workdir: Path,
) -> float:
    """Mouth movement inside ``face`` over the clip (0 when it cannot be measured)."""
    length = min(duration_s, MAX_SECONDS)
    begin = max(0.0, start_s + (duration_s - length) / 2)
    area = (
        f"crop=max(8\\,iw*{face.width:.4f}):max(8\\,ih*{face.height:.4f})"
        f":iw*{face.x:.4f}:ih*{face.y:.4f}"
    )
    try:
        with tempfile.TemporaryDirectory(dir=workdir, prefix=".speaker-") as folder:
            output = Path(folder) / "face.gray"
            ffmpeg.run(
                [
                    "-y",
                    "-ss", f"{begin:.3f}",
                    "-t", f"{length:.3f}",
                    "-i", str(source),
                    "-an",
                    "-vf", f"fps={FPS},{area},scale={SIDE}:{SIDE},format=gray",
                    "-f", "rawvideo",
                    str(output),
                ],
                timeout_s=300,
            )  # fmt: skip
            return score(output.read_bytes())
    except (ExternalToolError, OSError) as exc:
        logger.info("Could not measure mouth movement: %s", exc)
        return 0.0


def score(raw: bytes) -> float:
    """Mouth movement of raw ``SIDE`` x ``SIDE`` grey pictures stored one after another."""
    count = len(raw) // (SIDE * SIDE)
    if count < 2:
        return 0.0
    pictures = np.frombuffer(raw[: count * SIDE * SIDE], np.uint8).reshape(count, SIDE, SIDE)
    values = pictures.astype(np.float32)
    steps = np.abs(np.diff(values, axis=0))
    upper = steps[:, 6:24, 8:40].mean(axis=(1, 2))
    mouth = steps[:, 30:46, 12:36].mean(axis=(1, 2))
    return float(np.median(np.maximum(mouth - upper, 0)) / (values.std() + 1))
