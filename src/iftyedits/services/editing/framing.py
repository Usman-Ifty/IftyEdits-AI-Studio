"""Face-aware crop focus and a post-render framing check.

Focus is a single horizontal position per clip (median over sampled frames), not per-frame
tracking. Active-speaker tracking and two-person layouts are not implemented.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from iftyedits.adapters.faces import Box, FaceDetector, sample_frames
from iftyedits.services.quality.checks import Check, Status


@dataclass(frozen=True, slots=True)
class FramingPlan:
    """Chosen crop focus and how much evidence supports it."""

    focus_x: float
    frames_sampled: int
    frames_with_faces: int


def focus_from_boxes(
    per_frame: Sequence[Sequence[Box]], frame_width: int, crop_width: int, default: float
) -> float:
    """Crop focus (0..1) centring the median largest-face centre; ``default`` if no faces."""
    centres = [
        max(boxes, key=lambda b: b[2] * b[3])[0] + max(boxes, key=lambda b: b[2] * b[3])[2] / 2
        for boxes in per_frame
        if boxes
    ]
    slack = frame_width - crop_width
    if not centres or slack <= 0:
        return default
    left = median(centres) - crop_width / 2
    return min(1.0, max(0.0, left / slack))


def plan_framing(
    source: Path,
    start: float,
    end: float,
    detector: FaceDetector,
    source_width: int,
    crop_width: int,
    default: float,
    step: float = 1.0,
) -> FramingPlan:
    """Sample the clip range of the source and pick a face-centred crop focus."""
    per_frame = [detector.detect(f) for f in sample_frames(source, start, end, step)]
    return FramingPlan(
        focus_from_boxes(per_frame, source_width, crop_width, default),
        len(per_frame),
        sum(1 for boxes in per_frame if boxes),
    )


def check_framing(
    rendered: Path, duration: float, detector: FaceDetector, expected_faces: int, sampled: int
) -> Check:
    """Verify faces survive the crop. UNVERIFIED when the source showed no faces to keep."""
    if expected_faces == 0 or sampled == 0:
        return Check("framing", Status.UNVERIFIED, "No faces were detected in the source range")
    frames = list(sample_frames(rendered, 0.0, duration, 1.0))
    kept = sum(1 for f in frames if detector.detect(f))
    needed = 0.6 * expected_faces / sampled * len(frames)
    status = Status.PASS if kept >= needed else Status.FAIL
    return Check(
        "framing", status,
        f"Face visible in {kept}/{len(frames)} output frames "
        f"(source had faces in {expected_faces}/{sampled})",
    )  # fmt: skip
