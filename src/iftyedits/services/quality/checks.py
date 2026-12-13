"""Quality report for a rendered clip. Checks that cannot run are 'unverified', never 'pass'."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from iftyedits.adapters import ffmpeg
from iftyedits.core.errors import MediaToolError


class Status(StrEnum):
    """Outcome of a single check."""

    PASS = "pass"  # noqa: S105
    FAIL = "fail"
    UNVERIFIED = "unverified"


@dataclass(frozen=True, slots=True)
class Check:
    """One check with an actionable message."""

    name: str
    status: Status
    message: str


@dataclass(slots=True)
class QualityReport:
    """All checks for one clip."""

    path: Path
    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        """True only when every check passed; unverified checks do not count."""
        return bool(self.checks) and all(c.status is Status.PASS for c in self.checks)

    @property
    def failures(self) -> list[Check]:
        """Checks that failed."""
        return [c for c in self.checks if c.status is Status.FAIL]


def _covered(intervals: list[tuple[float, float]], duration: float) -> float:
    return sum(end - start for start, end in intervals) / duration if duration > 0 else 0.0


def check_clip(
    path: Path,
    min_seconds: float,
    max_seconds: float,
    aspect: tuple[int, int] = (9, 16),
    max_black_ratio: float = 0.1,
    max_silence_ratio: float = 0.5,
    caption_times: list[tuple[float, float]] | None = None,
) -> QualityReport:
    """Run every check on a rendered clip and return the report."""
    report = QualityReport(path)
    add = report.checks.append
    if not path.is_file() or path.stat().st_size == 0:
        add(Check("output", Status.FAIL, "Output file is missing or empty; re-render the clip"))
        return report
    try:
        info = ffmpeg.probe(path)
    except MediaToolError as exc:
        add(Check("output", Status.FAIL, f"File is not readable media: {exc}"))
        return report
    add(Check("output", Status.PASS, "Output file exists and is readable"))

    ok = min_seconds <= info.duration <= max_seconds
    span = f"{min_seconds:g}-{max_seconds:g}s"
    add(Check("duration", Status.PASS if ok else Status.FAIL,
              f"Duration {info.duration:.1f}s, allowed {span}"))  # fmt: skip

    if info.width and info.height:
        ok = info.width * aspect[1] == info.height * aspect[0]
        add(Check("aspect_ratio", Status.PASS if ok else Status.FAIL,
                  f"{info.width}x{info.height}, expected {aspect[0]}:{aspect[1]}"))  # fmt: skip
        black = _covered(ffmpeg.detect_black(path), info.duration)
        add(Check("black_frames", Status.PASS if black <= max_black_ratio else Status.FAIL,
                  f"{black:.0%} black video"))  # fmt: skip
        frozen = _covered(ffmpeg.detect_freeze(path), info.duration)
        add(Check("frozen_frames", Status.PASS if frozen <= max_black_ratio else Status.FAIL,
                  f"{frozen:.0%} frozen picture"))  # fmt: skip
    else:
        add(Check("video", Status.FAIL, "No video stream"))

    if info.has_audio:
        quiet = _covered(ffmpeg.detect_silences(path, min_seconds=0.5), info.duration)
        add(Check("audio", Status.PASS if quiet <= max_silence_ratio else Status.FAIL,
                  f"{quiet:.0%} silent audio"))  # fmt: skip
    else:
        add(Check("audio", Status.FAIL, "No audio stream"))

    if caption_times is None:
        add(Check("caption_timing", Status.UNVERIFIED, "No caption timings supplied"))
    else:
        limit = info.duration + 0.05
        bad = [t for t in caption_times if t[0] < 0 or t[1] <= t[0] or t[1] > limit]
        add(Check("caption_timing", Status.FAIL if bad else Status.PASS,
                  f"{len(bad)} of {len(caption_times)} caption spans invalid"))  # fmt: skip
    add(Check("framing", Status.UNVERIFIED, "Face/framing analysis not implemented yet"))
    return report


def with_framing(report: QualityReport, framing: Check) -> QualityReport:
    """Replace the placeholder framing check with a real result."""
    report.checks = [c for c in report.checks if c.name != "framing"] + [framing]
    return report
