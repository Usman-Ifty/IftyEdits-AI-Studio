"""Measured audio facts about an exported Short, and the problems they point to.

Pure parsing and judging of FFmpeg ``volumedetect`` and ``silencedetect`` output. The numbers say
how loud and how silent the file is. They cannot say whether speech is understandable or whether
it sounds good, so a clean result still ends with "listen to it".
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

QUIET_MEAN_DB = -35.0
"""A mean level below this is very hard to hear on a phone."""
CLIP_PEAK_DB = -0.5
"""A peak this close to full scale may be clipped (distorted)."""
SILENT_SHARE = 0.25
"""More than this share of silence means long dead air."""
LEADING_SILENCE_S = 1.0
"""Silence at the very start this long delays the hook."""
SILENCE_FLOOR_DB = -45.0
SILENCE_MIN_S = 0.8

_MEAN = re.compile(r"mean_volume:\s*(-?[\d.]+|-inf)\s*dB")
_MAX = re.compile(r"max_volume:\s*(-?[\d.]+|-inf)\s*dB")
_SILENCE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SILENCE_DURATION = re.compile(r"silence_duration:\s*([\d.]+)")


@dataclass(frozen=True, slots=True)
class AudioReview:
    """What was measured, and what it points to."""

    has_audio: bool
    mean_db: float | None
    peak_db: float | None
    silence_s: float
    leading_silence_s: float
    duration_s: float
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """No measured problem. It never means the audio was listened to."""
        return not self.problems

    def to_dict(self) -> dict[str, object]:
        """Plain dict for storage and display."""
        data = asdict(self)
        data["problems"] = list(self.problems)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> AudioReview | None:
        """Rebuild a stored review. None if the stored text is damaged."""
        try:
            return cls(
                bool(data["has_audio"]),
                _opt(data["mean_db"]),
                _opt(data["peak_db"]),
                float(str(data["silence_s"])),
                float(str(data["leading_silence_s"])),
                float(str(data["duration_s"])),
                tuple(str(p) for p in data["problems"]),  # type: ignore[attr-defined]
            )
        except (KeyError, TypeError, ValueError):
            return None


def _opt(value: object) -> float | None:
    return None if value is None else float(str(value))


def _level(pattern: re.Pattern[str], text: str) -> float | None:
    found = pattern.search(text)
    if found is None or found.group(1) == "-inf":
        return None
    return float(found.group(1))


def judge(ffmpeg_stderr: str, duration_s: float, *, has_audio: bool) -> AudioReview:
    """Turn FFmpeg's analysis output into an :class:`AudioReview`."""
    if not has_audio:
        return AudioReview(
            False, None, None, 0.0, 0.0, duration_s, ("The file has no audio track.",)
        )
    mean_db = _level(_MEAN, ffmpeg_stderr)
    peak_db = _level(_MAX, ffmpeg_stderr)
    silence_s = sum(float(m) for m in _SILENCE_DURATION.findall(ffmpeg_stderr))
    starts = [float(m) for m in _SILENCE_START.findall(ffmpeg_stderr)]
    durations = [float(m) for m in _SILENCE_DURATION.findall(ffmpeg_stderr)]
    leading = durations[0] if starts and starts[0] <= 0.05 and durations else 0.0
    problems: list[str] = []
    if mean_db is None:
        problems.append("The audio track is completely silent.")
    elif mean_db < QUIET_MEAN_DB:
        problems.append(f"Very quiet: the average level is {mean_db:.1f} dB.")
    if peak_db is not None and peak_db >= CLIP_PEAK_DB:
        problems.append(f"The loudest point is {peak_db:.1f} dB, so it may be distorted.")
    if duration_s > 0 and silence_s / duration_s > SILENT_SHARE:
        problems.append(f"{silence_s / duration_s:.0%} of the clip is silence.")
    if leading >= LEADING_SILENCE_S:
        problems.append(f"The first {leading:.1f} s are silent, which delays the hook.")
    return AudioReview(True, mean_db, peak_db, silence_s, leading, duration_s, tuple(problems))
