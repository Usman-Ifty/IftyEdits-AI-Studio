"""Face detection (OpenCV Haar cascade) and frame sampling from video files."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

import cv2

from iftyedits.core.errors import MediaToolError

Box = tuple[int, int, int, int]
_DETECT_WIDTH = 640


class FaceDetector(Protocol):
    """Finds faces in one BGR frame; boxes are (x, y, w, h) in frame pixels."""

    def detect(self, frame: Any) -> list[Box]:
        """Return face boxes, possibly empty."""
        ...


class HaarFaceDetector:
    """Frontal-face Haar cascade shipped with OpenCV. Fast on CPU; frontal faces only."""

    def __init__(self) -> None:
        cascade_dir = Path(cv2.data.haarcascades)  # type: ignore[attr-defined]
        cascade = cv2.CascadeClassifier(str(cascade_dir / "haarcascade_frontalface_default.xml"))
        if cascade.empty():
            raise MediaToolError("OpenCV face cascade could not be loaded")
        self._cascade = cascade

    def detect(self, frame: Any) -> list[Box]:
        """Detect on a downscaled grayscale copy and map boxes back to full size."""
        width = frame.shape[1]
        scale = min(1.0, _DETECT_WIDTH / width)
        small = cv2.resize(frame, None, fx=scale, fy=scale) if scale < 1.0 else frame
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        faces = self._cascade.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=6, minSize=(30, 30)
        )
        return [
            (int(x / scale), int(y / scale), int(w / scale), int(h / scale)) for x, y, w, h in faces
        ]


def sample_frames(path: Path, start: float, end: float, step: float = 1.0) -> Iterator[Any]:
    """Yield BGR frames from ``path`` every ``step`` seconds within [start, end)."""
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise MediaToolError(f"Cannot open video: {path.name}")
        t = start
        while t < end:
            capture.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = capture.read()
            if ok:
                yield frame
            t += step
    finally:
        capture.release()


def sample_frame_pairs(
    path: Path, start: float, end: float, step: float = 0.25, skip: int = 2
) -> Iterator[tuple[float, Any, Any]]:
    """Yield (time, frame, later_frame) every ``step`` seconds, for mouth-motion analysis."""
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise MediaToolError(f"Cannot open video: {path.name}")
        t = start
        while t < end:
            capture.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, first = capture.read()
            for _ in range(skip):
                capture.grab()
            ok_later, later = capture.read()
            if ok and ok_later:
                yield t, first, later
            t += step
    finally:
        capture.release()
