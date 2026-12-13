"""Measure picture detail (for auto framing) and find the edges of a face camera inset."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from iftyedits.core.framing import FaceBox

ANALYSIS_HEIGHT = 144
INSET_WIDTH = 640
EDGE_STEP = 24.0
"""Brightness jump between neighbouring pixels that counts as an edge."""
EDGE_PRESENCE = 0.6
"""Share of the pictures in which a pixel must be an edge to count as a fixed line."""
LINE_COVER = 0.6
"""Share of a side's length that must be fixed edge for that side of the inset to be found."""


def column_interest(image: Image.Image) -> list[float]:
    """Edge strength summed down each column of a downscaled grayscale copy.

    Flat areas (sky, a plain wall, letterbox bars) score near zero; faces, text and busy
    scenes score high. Deterministic: no randomness and no model.
    """
    gray = image.convert("L")
    scale = ANALYSIS_HEIGHT / gray.height
    small = gray.resize((max(2, round(gray.width * scale)), ANALYSIS_HEIGHT), Image.Resampling.BOX)
    data = np.asarray(small, dtype=np.float32)
    dx = np.abs(np.diff(data, axis=1))
    dy = np.abs(np.diff(data, axis=0))
    energy = dx[:-1, :] + dy[:, :-1]
    columns = energy.sum(axis=0)
    columns = np.append(columns, columns[-1])  # restore the width lost to differencing
    return [float(v) for v in columns]


def picture_change(a: Image.Image, b: Image.Image) -> float:
    """How different two frames are, 0 (same) to 1 (opposite), on tiny grayscale copies.

    Used only to tell a scene cut from ordinary movement. Deterministic, no model.
    """
    size = (32, 18)
    x = np.asarray(a.convert("L").resize(size, Image.Resampling.BOX), dtype=np.float32)
    y = np.asarray(b.convert("L").resize(size, Image.Resampling.BOX), dtype=np.float32)
    return float(np.abs(x - y).mean() / 255.0)


def inset_box(images: Sequence[Image.Image], face: FaceBox) -> tuple[float, float, float, float]:
    """The face camera's rectangle ``(x, y, width, height)`` as fractions of the picture.

    A face camera's border stays in the same place while the picture around it moves, so each
    side is the outermost line near the face that is an edge in most of the pictures. A side
    with no such line gets a margin proportional to the face. Deterministic, no model.
    """
    width = INSET_WIDTH
    height = max(2, round(images[0].height * width / images[0].width))
    stack = np.stack(
        [
            np.asarray(
                i.convert("L").resize((width, height), Image.Resampling.BILINEAR), dtype=np.float32
            )
            for i in images
        ]
    )
    across = _fixed_edges(np.diff(stack, axis=2))
    down = _fixed_edges(np.diff(stack, axis=1))
    left, right = face.x * width, (face.x + face.width) * width
    top, bottom = face.y * height, (face.y + face.height) * height
    fw, fh = right - left, bottom - top
    rows = slice(max(0, int(top)), min(height, int(bottom + 0.5 * fh) + 1))
    x0 = _outer_line(across[rows, :], left - 3.5 * fw, left - 0.3 * fw, first=True)
    x1 = _outer_line(across[rows, :], right + 0.3 * fw, right + 3.5 * fw, first=False)
    x0 = max(0.0, left - 1.3 * fw) if x0 is None else x0
    x1 = min(float(width), right + 1.3 * fw) if x1 is None else x1
    columns = slice(int(x0) + 2, max(int(x0) + 3, int(x1) - 2))
    y0 = _outer_line(down[:, columns].T, top - 2.0 * fh, top - 0.2 * fh, first=True)
    y1 = _outer_line(down[:, columns].T, bottom + 0.4 * fh, bottom + 3.0 * fh, first=False)
    y0 = max(0.0, top - 0.8 * fh) if y0 is None else y0
    y1 = min(float(height), bottom + 1.6 * fh) if y1 is None else y1
    x, y = round(x0 / width, 3), round(y0 / height, 3)
    return x, y, round(min(1.0 - x, x1 / width - x), 3), round(min(1.0 - y, y1 / height - y), 3)


def _fixed_edges(steps: NDArray[np.float32]) -> NDArray[np.bool_]:
    """True where a pixel step is an edge in the same direction in most pictures.

    Requiring one direction keeps busy, moving detail (grass, noise) from counting.
    """
    rising = (steps > EDGE_STEP).mean(axis=0) >= EDGE_PRESENCE
    falling = (steps < -EDGE_STEP).mean(axis=0) >= EDGE_PRESENCE
    return np.asarray(rising | falling, dtype=np.bool_)


def _outer_line(fixed: NDArray[np.bool_], low: float, high: float, *, first: bool) -> float | None:
    """Position (in pixels) of the outermost long fixed line between ``low`` and ``high``.

    ``fixed`` has one column per pixel step. ``first`` picks the smallest position, which is
    the outer one for a left or top side; otherwise the largest.
    """
    start = max(0, int(low))
    stop = min(fixed.shape[1], int(high) + 1)
    if stop <= start or fixed.shape[0] == 0:
        return None
    cover = fixed[:, start:stop].mean(axis=0)
    found = np.flatnonzero(cover >= LINE_COVER)
    if not found.size:
        return None
    return float(start + int(found[0] if first else found[-1]) + 1)


def union_box(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """The smallest box that holds both ``(x, y, width, height)`` boxes."""
    x, y = min(a[0], b[0]), min(a[1], b[1])
    right = max(a[0] + a[2], b[0] + b[2])
    bottom = max(a[1] + a[3], b[1] + b[3])
    return (
        round(x, 3),
        round(y, 3),
        round(min(1.0 - x, right - x), 3),
        round(min(1.0 - y, bottom - y), 3),
    )


def margin_box(
    face: FaceBox, usual: FaceBox, box: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """``box`` redrawn around an enlarged ``face``, keeping the usual face's margins to scale."""
    scale = face.height / usual.height
    x = max(0.0, face.x - (usual.x - box[0]) * scale)
    y = max(0.0, face.y - (usual.y - box[1]) * scale)
    return (
        round(x, 3),
        round(y, 3),
        round(min(1.0 - x, box[2] * scale), 3),
        round(min(1.0 - y, box[3] * scale), 3),
    )
