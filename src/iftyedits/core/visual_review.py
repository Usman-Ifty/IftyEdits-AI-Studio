"""Judging measured picture facts of an exported Short. Pure functions, no I/O.

The numbers come from a handful of sampled frames, so they say "looks soft" or "text seems to
sit near the bottom", never that the picture is good or that no text exists. A clean result
still ends with "watch it".
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass

SOFT_SHARPNESS = 30.0
"""The 99th-percentile edge strength below this reads as soft or blurry at phone size. The
value was set on generated pictures only: check it against your own footage before trusting it."""
DARK_BRIGHTNESS = 45.0
BRIGHT_BRIGHTNESS = 215.0
FLAT_CONTRAST = 22.0
TEXT_SHARE = 0.6
"""A text-like band must show in at least this share of sampled frames."""
MIN_FRAMES = 3


@dataclass(frozen=True, slots=True)
class FrameStats:
    """Measurements of one sampled frame (grayscale, 0 to 255)."""

    sharpness: float
    brightness: float
    contrast: float
    text_rows: tuple[float, float] | None
    """Top and bottom of a text-like band as fractions of the height, if one stood out."""


@dataclass(frozen=True, slots=True)
class VisualReview:
    """What was measured over the sampled frames and what it points to."""

    frames: int
    sharpness: float | None
    brightness: float | None
    contrast: float | None
    text_share: float
    text_band: tuple[float, float] | None
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """No measured problem. It never means the picture was looked at."""
        return not self.problems

    def to_dict(self) -> dict[str, object]:
        """Plain dict for storage and display."""
        data = asdict(self)
        data["problems"] = list(self.problems)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> VisualReview | None:
        """Rebuild a stored review. None if the stored text is damaged."""

        def opt(value: object) -> float | None:
            return None if value is None else float(str(value))

        try:
            band = data["text_band"]
            return cls(
                int(str(data["frames"])),
                opt(data["sharpness"]),
                opt(data["brightness"]),
                opt(data["contrast"]),
                float(str(data["text_share"])),
                None if band is None else (float(str(band[0])), float(str(band[1]))),  # type: ignore[index]
                tuple(str(p) for p in data["problems"]),  # type: ignore[attr-defined]
            )
        except (KeyError, TypeError, ValueError, IndexError):
            return None


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def judge(samples: Sequence[FrameStats]) -> VisualReview:
    """Turn per-frame measurements into a review. Too few frames is itself reported."""
    if len(samples) < MIN_FRAMES:
        note = f"Only {len(samples)} frame(s) could be read, too few to judge the picture."
        return VisualReview(len(samples), None, None, None, 0.0, None, (note,))
    sharp = _mean([s.sharpness for s in samples])
    bright = _mean([s.brightness for s in samples])
    contrast = _mean([s.contrast for s in samples])
    banded = [s.text_rows for s in samples if s.text_rows is not None]
    share = len(banded) / len(samples)
    band = (_mean([b[0] for b in banded]), _mean([b[1] for b in banded])) if banded else None
    problems: list[str] = []
    if sharp < SOFT_SHARPNESS:
        problems.append("The picture looks soft or blurry in the sampled frames.")
    if bright < DARK_BRIGHTNESS:
        problems.append("The picture is very dark.")
    elif bright > BRIGHT_BRIGHTNESS:
        problems.append("The picture is washed out or overexposed.")
    if contrast < FLAT_CONTRAST:
        problems.append("The picture is flat, with very little contrast.")
    if share >= TEXT_SHARE and band is not None:
        problems.append(
            "Text-like lines appear near the "
            f"{'bottom' if band[0] >= 0.5 else 'middle or top'} of most sampled frames. "
            "It may be burned-in subtitles: crop them out or keep captions away from them."
        )
    return VisualReview(len(samples), sharp, bright, contrast, share, band, tuple(problems))
