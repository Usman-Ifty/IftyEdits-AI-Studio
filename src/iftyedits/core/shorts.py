"""Short-form edit settings, vertical crop geometry and render planning (Phase 3).

Everything here is pure: no I/O, no FFmpeg. ``ShortConfig`` is the complete, validated
description of one Short. It is stored as JSON on a project, hashed to detect duplicate
renders, and turned into FFmpeg arguments by ``adapters/short_render.py``. The preview
and the export use the same ``compute_crop`` result, so they frame the picture identically.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field, replace
from itertools import pairwise
from typing import Any, Literal

from iftyedits.core.errors import ShortConfigError

TARGET_ASPECT = (9, 16)
MIN_CLIP_S = 3.0
MAX_CLIP_S = 180.0
MAX_JOINED = 8
"""Most stretches in one joined Short."""
MANUAL_PREFIX = "manual-"
"""Start of the key of a Short made from a moment the owner chose, not from a suggestion."""
JOIN_PREFIX = "join-"
"""Marks the key of a Short joined from other Shorts."""
FRAME_RATE = 30
CONFIG_VERSION = 1

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

SizeName = Literal["1080p", "720p", "540p"]
OUTPUT_SIZES: dict[str, tuple[int, int]] = {
    "1080p": (1080, 1920),
    "720p": (720, 1280),
    "540p": (540, 960),
}
SIZE_LABELS = {
    "1080p": "1080 x 1920 (full quality, default)",
    "720p": "720 x 1280 (smaller file)",
    "540p": "540 x 960 (draft)",
}
QUALITY_CRF = {"high": 18, "balanced": 21, "small": 25}
QUALITY_LABELS = {
    "high": "High (largest file)",
    "balanced": "Balanced",
    "small": "Small file",
}
# Platform UI covers the top and bottom of a Short. Captions stay between these fractions.
SAFE_TOP = 0.10
SAFE_BOTTOM = 0.80
SAFE_SIDE = 0.06

LAYOUT_CROP = "crop"
"""A 9:16 window cut out of the picture, filling the screen."""
LAYOUT_SPLIT = "split"
"""The face camera on top and the picture without it below, together filling the screen."""
LAYOUT_FULL = "full"
"""The whole picture on a blurred copy of itself."""
LAYOUTS = (LAYOUT_CROP, LAYOUT_SPLIT, LAYOUT_FULL)
SPLIT_CAM_H = 0.40
"""Smallest share of the screen height the face camera takes in the split layout."""
SPLIT_CAM_MAX_H = 0.46
"""Largest share it takes when the game picture below leaves room."""
SIDE_TRIM_KEEPS = 0.55
"""Another camera is left out of the game picture only if this share of the width stays."""
CAM_TRIM = 0.02
"""Share trimmed from each side of the face camera box, which removes its drawn border."""
CAM_HEADROOM = 0.35
"""When the box is cut to fit its panel, this share of the cut is taken from the top."""
# Placement for the whole-picture layout, as fractions of the output height.
PICTURE_CENTER = 0.45
PICTURE_MAX_H = 0.62
MIN_FACECAM_SIDE = 0.05
SPLIT_CAPTION_POSITION = 0.5
"""Caption centre in the split layout: just under the seam, clear of the face and of the
middle of the game picture, where the player usually is."""
VIEW_CHANGE_LAYOUTS = (LAYOUT_CROP, LAYOUT_FULL)
"""Views a stretch of a Short can switch to: another window of the picture, or all of it."""
MAX_VIEW_CHANGES = 20
MIN_VIEW_CHANGE_S = 0.5
CAPTIONS_SPOKEN = "spoken"
CAPTIONS_ENGLISH = "english"
CAPTION_LANGUAGES = (CAPTIONS_SPOKEN, CAPTIONS_ENGLISH)

CAPTION_PRESETS: dict[str, dict[str, Any]] = {
    "classic": {
        "font_size": 64,
        "text_color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_px": 6,
        "background": "none",
        "highlight": False,
        "highlight_color": "#FFD400",
        "bold": True,
    },
    "boxed": {
        "font_size": 58,
        "text_color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_px": 0,
        "background": "box",
        "background_opacity": 0.72,
        "highlight": False,
        "highlight_color": "#FFD400",
        "bold": True,
    },
    "highlight": {
        "font_size": 70,
        "text_color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_px": 8,
        "background": "none",
        "highlight": True,
        "highlight_color": "#FFD400",
        "bold": True,
    },
    "minimal": {
        "font_size": 52,
        "text_color": "#F2F2F2",
        "outline_color": "#202020",
        "outline_px": 3,
        "background": "none",
        "highlight": False,
        "highlight_color": "#FFD400",
        "bold": False,
    },
    "impact": {
        "font_size": 84,
        "text_color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_px": 10,
        "background": "none",
        "highlight": True,
        "highlight_color": "#00E5FF",
        "bold": True,
        "max_lines": 2,
    },
    "studio": {
        "font_size": 56,
        "text_color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_px": 0,
        "background": "box",
        "background_opacity": 0.55,
        "highlight": True,
        "highlight_color": "#8B7CFF",
        "bold": True,
    },
    "clean": {
        "font_size": 60,
        "text_color": "#FFFFFF",
        "outline_color": "#111111",
        "outline_px": 4,
        "background": "none",
        "highlight": False,
        "highlight_color": "#FFD400",
        "bold": True,
        "emphasis": True,
        "emphasis_color": "#FFD400",
        "position": 0.7,
    },
    "punchy": {
        "font_size": 88,
        "text_color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_px": 11,
        "background": "none",
        "highlight": False,
        "highlight_color": "#FFD400",
        "bold": True,
        "emphasis": True,
        "emphasis_color": "#FF3D71",
        "max_lines": 2,
        "width_fraction": 0.8,
    },
    "cinematic": {
        "font_size": 48,
        "text_color": "#EDEDED",
        "outline_color": "#000000",
        "outline_px": 2,
        "background": "none",
        "highlight": False,
        "highlight_color": "#FFD400",
        "bold": False,
        "emphasis": False,
        "position": 0.76,
        "width_fraction": 0.74,
    },
    "mobile": {
        "font_size": 74,
        "text_color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_px": 0,
        "background": "box",
        "background_opacity": 0.85,
        "highlight": False,
        "highlight_color": "#FFD400",
        "bold": True,
        "emphasis": True,
        "emphasis_color": "#FFE600",
    },
}
PRESET_LABELS = {
    "classic": "Classic (white, black outline)",
    "boxed": "Boxed (white on dark box)",
    "highlight": "Karaoke (active word highlighted)",
    "minimal": "Minimal (smaller, thin outline)",
    "impact": "Impact (large, cyan active word)",
    "studio": "Studio (soft box, violet active word)",
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _even_floor(value: float) -> int:
    return max(2, math.floor(value / 2.0) * 2)


def _even_round(value: float) -> int:
    return max(2, round(value / 2.0) * 2)


# ---------------------------------------------------------------------- crop geometry


@dataclass(frozen=True, slots=True)
class CropGeometry:
    """Where to cut a 9:16 picture out of the source frame, and how it is scaled."""

    source_w: int
    source_h: int
    x: int
    y: int
    width: int
    height: int
    out_w: int
    out_h: int

    @property
    def aspect_error(self) -> float:
        """Relative difference between the crop's aspect and exactly 9:16 (0 is exact)."""
        ideal = TARGET_ASPECT[0] / TARGET_ASPECT[1]
        return abs(self.width / self.height - ideal) / ideal

    @property
    def scale_factor(self) -> float:
        """Output pixels per source pixel (above 1 means the picture is enlarged)."""
        return self.out_h / self.height

    @property
    def is_full_frame(self) -> bool:
        """True when nothing is cut away (the source is already 9:16)."""
        return self.width == self.source_w and self.height == self.source_h

    @property
    def crop_filter(self) -> str:
        """The FFmpeg ``crop`` filter for this geometry."""
        return f"crop={self.width}:{self.height}:{self.x}:{self.y}"


def compute_crop(
    source_w: int,
    source_h: int,
    position: float = 0.5,
    *,
    out_size: str = "1080p",
) -> CropGeometry:
    """9:16 crop of a ``source_w`` x ``source_h`` frame.

    ``position`` is 0 (left edge) to 1 (right edge) and only matters when the source is
    wider than 9:16; values outside the range are clamped. Taller-than-9:16 sources are
    cropped top and bottom, centred. The crop is the largest window of the right shape:
    both sides are even (H.264 4:2:0 needs that), so a 1920x1080 frame crops to 606x1078
    (the ideal 607.5x1080 rounded down to an even width, with the height trimmed to match,
    leaving 0.04% aspect error instead of 0.25%). A source that is already 9:16 is not cut.
    The crop is scaled to ``out_size`` without stretching beyond that rounding.
    """
    if source_w < 2 or source_h < 2:
        raise ShortConfigError(f"The video frame is too small to reframe ({source_w}x{source_h})")
    if out_size not in OUTPUT_SIZES:
        raise ShortConfigError(f"Unknown output size {out_size!r}")
    out_w, out_h = OUTPUT_SIZES[out_size]
    pos = _clamp(position if math.isfinite(position) else 0.5, 0.0, 1.0)
    num, den = TARGET_ASPECT
    ideal = num / den
    src_w = source_w - source_w % 2
    src_h = source_h - source_h % 2
    if src_w * den == src_h * num:  # already 9:16: keep the whole frame
        return CropGeometry(source_w, source_h, 0, 0, src_w, src_h, out_w, out_h)
    if source_w / source_h > ideal:  # wider: keep the full height, slide a window sideways
        width = _even_floor(src_h * ideal)
        height = min(src_h, _even_round(width / ideal))
        x_range = src_w - width
        x = round(pos * x_range / 2.0) * 2
        x = min(x, x_range - x_range % 2)
        y = (src_h - height) // 2
        y -= y % 2
    else:  # taller (or narrower) than 9:16: keep the full width, trim top and bottom
        height = _even_floor(src_w / ideal)
        width = min(src_w, _even_round(height * ideal))
        height = min(height, src_h)
        x = (src_w - width) // 2
        x -= x % 2
        y = (src_h - height) // 2
        y -= y % 2
    return CropGeometry(source_w, source_h, x, y, width, height, out_w, out_h)


# ---------------------------------------------------------------------- other layouts


@dataclass(frozen=True, slots=True)
class Box:
    """A rectangle in whole pixels."""

    x: int
    y: int
    width: int
    height: int


def compose_full(source_w: int, source_h: int, out_w: int, out_h: int) -> Box:
    """Where the complete source picture goes on a 9:16 screen, uncut and not stretched."""
    if source_w < 2 or source_h < 2:
        raise ShortConfigError(f"The video frame is too small to reframe ({source_w}x{source_h})")
    scale = min(out_w / source_w, out_h * PICTURE_MAX_H / source_h)
    width = min(out_w, _even_round(source_w * scale))
    height = _even_floor(source_h * scale + 0.5)
    x = (out_w - width) // 2
    y = max(0, round(out_h * PICTURE_CENTER - height / 2))
    return Box(x - x % 2, y - y % 2, width, height)


@dataclass(frozen=True, slots=True)
class SplitFrame:
    """The two source rectangles of the split layout and the size of their panels."""

    out_w: int
    out_h: int
    cam_h: int
    """Height of the top panel."""
    cam_source: Box
    game_source: Box
    game_h: int
    """Height of the game panel under it. A blurred backdrop fills anything left below."""

    @property
    def rest(self) -> int:
        """Height left under the game panel."""
        return self.out_h - self.cam_h - self.game_h


def compose_split(
    source_w: int,
    source_h: int,
    facecam: tuple[float, float, float, float],
    out_w: int,
    out_h: int,
    *,
    reach: tuple[float, float, float, float] | None = None,
    side: tuple[float, float, float, float] | None = None,
) -> SplitFrame:
    """The face camera on top and the rest of the picture below, on a 9:16 screen.

    The game window is the whole area beside the face camera (or above or below it),
    including everything the camera covers when enlarged (``reach``), so the camera is shown
    only once. It is shown uncut: another camera at its edge (``side``) is left out when
    most of the width stays, and only an area too tall for its panel is cut at the top and
    bottom. Nothing is stretched.
    """
    if source_w < 2 or source_h < 2:
        raise ShortConfigError(f"The video frame is too small to reframe ({source_w}x{source_h})")
    smallest = _even_round(out_h * SPLIT_CAM_H)
    largest = _even_round(out_h * SPLIT_CAM_MAX_H)
    x, y, width, height = facecam
    left, top = x * source_w, y * source_h
    right, bottom = left + width * source_w, top + height * source_h
    avoid = (left, top, right, bottom)
    if reach is not None:
        rx, ry, rw, rh = reach
        avoid = (
            min(left, rx * source_w),
            min(top, ry * source_h),
            max(right, (rx + rw) * source_w),
            max(bottom, (ry + rh) * source_h),
        )
    game = _game_window(source_w, source_h, avoid, out_w / (out_h - smallest), side)
    natural = _even_round(out_w * game.height / game.width)
    cam_h = min(max(out_h - natural, smallest), largest)
    game_h = min(natural, out_h - cam_h)
    if out_h - cam_h - game_h < 8:  # a sliver of backdrop: fill the panel instead
        game_h = out_h - cam_h
    return SplitFrame(
        out_w,
        out_h,
        cam_h,
        _cam_window(left, top, right, bottom, out_w / cam_h),
        game,
        game_h,
    )


def _cam_window(left: float, top: float, right: float, bottom: float, aspect: float) -> Box:
    trim_x, trim_y = (right - left) * CAM_TRIM, (bottom - top) * CAM_TRIM
    x, y = math.ceil(left + trim_x), math.ceil(top + trim_y)
    width = _even_floor(right - trim_x - x)
    height = _even_floor(bottom - trim_y - y)
    if width / height > aspect:
        narrow = min(width, _even_round(height * aspect))
        x, width = x + (width - narrow) // 2, narrow
    else:
        low = min(height, _even_round(width / aspect))
        y, height = y + round((height - low) * CAM_HEADROOM), low
    return Box(x - x % 2, y - y % 2, width, height)


def _game_window(
    source_w: int,
    source_h: int,
    cam: tuple[float, float, float, float],
    narrowest: float,
    side: tuple[float, float, float, float] | None,
) -> Box:
    """The area clear of the face camera that holds most of the picture.

    An area narrower than ``narrowest`` (width over height) is cut to that shape.
    """
    left, top, right, bottom = cam
    src_w, src_h = source_w - source_w % 2, source_h - source_h % 2

    def fit(x0: float, y0: float, x1: float, y1: float) -> Box | None:
        x0, y0 = math.ceil(x0 / 2) * 2, math.ceil(y0 / 2) * 2
        room_w, room_h = int(x1) - x0, int(y1) - y0
        if room_w < 2 or room_h < 2:
            return None
        width, height = _even_floor(room_w), _even_floor(room_h)
        if width / height < narrowest:
            height = min(height, _even_round(width / narrowest))
        y = y0 + (room_h - height) // 2
        return Box(x0, y - y % 2, width, height)

    areas = (
        fit(0, 0, left, src_h),
        fit(right, 0, src_w, src_h),
        fit(0, bottom, src_w, src_h),
        fit(0, 0, src_w, top),
    )
    free = [box for box in areas if box is not None]
    if free:
        best = max(free, key=lambda box: box.width * box.height)
        if best.width * best.height >= 0.1 * src_w * src_h:
            return fit(*_without_side(best, side, source_w, source_h)) or best
    whole = fit(0, 0, src_w, src_h)  # the camera covers the picture: it cannot be avoided
    if whole is None:
        raise ShortConfigError("The video frame is too small to split")
    return whole


def _without_side(
    box: Box, side: tuple[float, float, float, float] | None, source_w: int, source_h: int
) -> tuple[float, float, float, float]:
    """``box`` as ``(left, top, right, bottom)``, narrowed to leave out the other camera."""
    x0, x1 = float(box.x), float(box.x + box.width)
    edges = (x0, float(box.y), x1, float(box.y + box.height))
    if side is None:
        return edges
    x, y, width, height = side
    across = x * source_w < x1 and (x + width) * source_w > x0
    down = y * source_h < edges[3] and (y + height) * source_h > edges[1]
    if not (across and down):
        return edges
    if (x + width / 2) * source_w > (x0 + x1) / 2:
        x1 = x * source_w
    else:
        x0 = (x + width) * source_w
    if x1 - x0 < SIDE_TRIM_KEEPS * source_w:
        return edges
    return x0, edges[1], x1, edges[3]


# ---------------------------------------------------------------------- settings


@dataclass(frozen=True, slots=True)
class CaptionStyle:
    """How captions look and where they sit. Colours are ``#RRGGBB``."""

    enabled: bool = True
    preset: str = "classic"
    font_size: int = 64
    text_color: str = "#FFFFFF"
    outline_color: str = "#000000"
    outline_px: int = 6
    background: Literal["none", "box"] = "none"
    background_opacity: float = 0.7
    highlight: bool = False
    highlight_color: str = "#FFD400"
    bold: bool = True
    emphasis: bool = False
    """Colour a few important words in each caption (chosen by a fixed rule, not at random)."""
    emphasis_color: str = "#FFD400"
    align: Literal["left", "center", "right"] = "center"
    position: float = 0.68
    """Vertical centre of the caption block as a fraction of the frame height."""
    width_fraction: float = 0.86
    """Widest a line may be, as a fraction of the frame width."""
    max_lines: int = 2

    def validate(self) -> CaptionStyle:
        """Check ranges and return the style with the vertical position clamped."""
        for name in ("text_color", "outline_color", "highlight_color", "emphasis_color"):
            if not HEX_COLOR.match(getattr(self, name)):
                raise ShortConfigError(f"Caption {name.replace('_', ' ')} must look like #FFFFFF")
        if not 28 <= self.font_size <= 140:
            raise ShortConfigError("Caption font size must be between 28 and 140")
        if not 0 <= self.outline_px <= 20:
            raise ShortConfigError("Caption outline must be between 0 and 20 pixels")
        if self.background not in ("none", "box"):
            raise ShortConfigError("Caption background must be 'none' or 'box'")
        if self.align not in ("left", "center", "right"):
            raise ShortConfigError("Caption alignment must be left, center or right")
        if not 0.3 <= self.width_fraction <= 1.0 - 2 * SAFE_SIDE + 1e-9:
            raise ShortConfigError("Caption width must be between 30% and 88% of the frame")
        if not 1 <= self.max_lines <= 4:
            raise ShortConfigError("Captions may use 1 to 4 lines")
        if not 0.0 <= self.background_opacity <= 1.0:
            raise ShortConfigError("Caption background opacity must be between 0 and 1")
        if not math.isfinite(self.position):
            raise ShortConfigError("Caption position must be a number")
        return replace(self, position=_clamp(self.position, SAFE_TOP, SAFE_BOTTOM))

    @classmethod
    def from_preset(cls, name: str, **overrides: Any) -> CaptionStyle:
        """A style from a named preset, with optional field overrides."""
        if name not in CAPTION_PRESETS:
            raise ShortConfigError(f"Unknown caption preset {name!r}")
        return cls(preset=name, **{**CAPTION_PRESETS[name], **overrides}).validate()


@dataclass(frozen=True, slots=True)
class AudioSettings:
    """Source-audio handling. Defaults leave the audio untouched."""

    keep: bool = True
    volume_percent: int = 100
    fade_in_s: float = 0.0
    fade_out_s: float = 0.0
    normalize: bool = False
    """Single-pass EBU R128 loudness normalisation to about -16 LUFS (speech friendly)."""

    def validate(self) -> AudioSettings:
        """Check ranges."""
        if not 0 <= self.volume_percent <= 200:
            raise ShortConfigError("Volume must be between 0% and 200%")
        for name in ("fade_in_s", "fade_out_s"):
            value = getattr(self, name)
            if not (math.isfinite(value) and 0.0 <= value <= 5.0):
                raise ShortConfigError("Audio fades must be between 0 and 5 seconds")
        return self


@dataclass(frozen=True, slots=True)
class PolishSettings:
    """Light picture adjustments. Defaults change nothing."""

    fade_in_s: float = 0.0
    fade_out_s: float = 0.0
    brightness: float = 0.0
    contrast: float = 1.0
    saturation: float = 1.0

    def validate(self) -> PolishSettings:
        """Check ranges."""
        for name in ("fade_in_s", "fade_out_s"):
            value = getattr(self, name)
            if not (math.isfinite(value) and 0.0 <= value <= 3.0):
                raise ShortConfigError("Picture fades must be between 0 and 3 seconds")
        if not -0.3 <= self.brightness <= 0.3:
            raise ShortConfigError("Brightness must be between -0.3 and 0.3")
        if not 0.7 <= self.contrast <= 1.4:
            raise ShortConfigError("Contrast must be between 0.7 and 1.4")
        if not 0.0 <= self.saturation <= 2.0:
            raise ShortConfigError("Saturation must be between 0 and 2")
        return self

    @property
    def has_color_change(self) -> bool:
        """True when brightness, contrast or saturation differ from neutral."""
        return (self.brightness, self.contrast, self.saturation) != (0.0, 1.0, 1.0)


@dataclass(frozen=True, slots=True)
class OutputSettings:
    """Size and quality of the finished file."""

    size: str = "1080p"
    quality: str = "high"

    def validate(self) -> OutputSettings:
        """Check the names."""
        if self.size not in OUTPUT_SIZES:
            raise ShortConfigError(f"Unknown output size {self.size!r}")
        if self.quality not in QUALITY_CRF:
            raise ShortConfigError(f"Unknown quality {self.quality!r}")
        return self


@dataclass(frozen=True, slots=True)
class ViewChange:
    """A stretch of a Short that is shown differently from the rest of it.

    Times are source-video seconds, so a change stays on the same moment when the start of the
    Short moves. ``position`` is the left-to-right place of the window of the ``"crop"`` view.
    """

    start_s: float
    end_s: float
    layout: str = LAYOUT_CROP
    position: float = 0.5


@dataclass(frozen=True, slots=True)
class ShortConfig:
    """Everything that decides how one Short looks. Times are source-video seconds."""

    start_s: float
    end_s: float
    crop_position: float = 0.5
    crop_path: tuple[tuple[float, float], ...] = ()
    """Optional moving window as ``(seconds from clip start, position)`` keyframes. Empty means
    the steady ``crop_position``. Set by automatic framing; changing the crop by hand clears it."""
    captions: CaptionStyle = field(default_factory=CaptionStyle)
    text_overrides: dict[int, str] = field(default_factory=dict)
    """Corrected caption text by transcript segment position. The transcript is not changed."""
    audio: AudioSettings = field(default_factory=AudioSettings)
    polish: PolishSettings = field(default_factory=PolishSettings)
    output: OutputSettings = field(default_factory=OutputSettings)
    layout: str = LAYOUT_CROP
    """One of :data:`LAYOUTS`."""
    facecam: tuple[float, float, float, float] | None = None
    """Face camera box ``(x, y, width, height)`` as fractions of the source, for ``"split"``."""
    facecam_reach: tuple[float, float, float, float] | None = None
    """Everything the face camera covers when it is enlarged; the game window stays clear."""
    side_cam: tuple[float, float, float, float] | None = None
    """Another person's camera, left out of the game window when most of the width stays."""
    caption_language: str = CAPTIONS_SPOKEN
    """``"spoken"`` captions use the transcript; ``"english"`` ones are translated locally."""
    view_changes: tuple[ViewChange, ...] = ()
    """Stretches the owner shows differently, in time order and never overlapping."""
    then: tuple[ShortConfig, ...] = ()
    """Further stretches of the same video played after this one, each with its own settings.
    Empty for an ordinary Short."""

    @property
    def duration_s(self) -> float:
        """Length of the first (usually the only) stretch in seconds."""
        return self.end_s - self.start_s

    @property
    def pieces(self) -> tuple[ShortConfig, ...]:
        """The stretches in playing order, each as a Short of its own."""
        return (replace(self, then=()), *self.then)

    @property
    def total_s(self) -> float:
        """Length of the finished Short, all stretches together."""
        return self.duration_s + sum(part.duration_s for part in self.then)

    def validate(self, source_duration_s: float | None = None) -> ShortConfig:
        """Return a validated copy; raise :class:`ShortConfigError` with a clear reason."""
        start, end = validate_range(self.start_s, self.end_s, source_duration_s)
        if not math.isfinite(self.crop_position):
            raise ShortConfigError("Crop position must be a number")
        path = _clean_path(self.crop_path, end - start)
        for key, text in self.text_overrides.items():
            if key < 0:
                raise ShortConfigError("Caption corrections refer to a transcript segment")
            if len(text) > 500 or "\x00" in text:
                raise ShortConfigError("A corrected caption is too long or contains bad characters")
        audio = self.audio.validate()
        if audio.fade_in_s + audio.fade_out_s > end - start:
            raise ShortConfigError("Audio fades are longer than the clip")
        polish = self.polish.validate()
        if polish.fade_in_s + polish.fade_out_s > end - start:
            raise ShortConfigError("Picture fades are longer than the clip")
        layout = _check_layout(self.layout)
        facecam = _clean_facecam(self.facecam)
        if layout == LAYOUT_SPLIT and facecam is None:
            raise ShortConfigError("The split layout needs a face camera box")
        if self.caption_language not in CAPTION_LANGUAGES:
            raise ShortConfigError(f"Unknown caption language {self.caption_language!r}")
        then = self._checked_parts(end - start, source_duration_s)
        return replace(
            self,
            then=then,
            start_s=start,
            end_s=end,
            crop_position=_clamp(self.crop_position, 0.0, 1.0),
            crop_path=path,
            captions=self.captions.validate(),
            audio=audio,
            polish=polish,
            output=self.output.validate(),
            layout=layout,
            facecam=facecam,
            facecam_reach=_clean_facecam(self.facecam_reach),
            side_cam=_clean_facecam(self.side_cam),
            view_changes=_clean_view_changes(self.view_changes, start),
        )

    def _checked_parts(
        self, first_s: float, source_duration_s: float | None
    ) -> tuple[ShortConfig, ...]:
        if not self.then:
            return ()
        if len(self.then) >= MAX_JOINED:
            raise ShortConfigError(f"At most {MAX_JOINED} parts can be joined")
        if any(part.then for part in self.then):
            raise ShortConfigError("A joined Short cannot be joined again")
        parts = tuple(part.validate(source_duration_s) for part in self.then)
        if any((part.audio.keep, part.output) != (self.audio.keep, self.output) for part in parts):
            raise ShortConfigError("Joined parts need the same size, quality and sound setting")
        total = first_s + sum(part.duration_s for part in parts)
        if total > MAX_CLIP_S:
            raise ShortConfigError(
                f"The joined Short is {total:.0f} s long; the most is {MAX_CLIP_S:.0f} s"
            )
        return parts

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form (text-override keys become strings)."""
        data = asdict(self)
        del data["then"]  # keeps the hash of every Short that is not joined
        if self.then:
            data["then"] = [part.to_dict() for part in self.then]
        data["text_overrides"] = {str(k): v for k, v in sorted(self.text_overrides.items())}
        data["version"] = CONFIG_VERSION
        captions = data["captions"]
        if not captions.get("emphasis"):
            captions.pop("emphasis", None)  # keeps the hash of settings made before emphasis
            captions.pop("emphasis_color", None)
        if self.crop_path:
            data["crop_path"] = [[t, p] for t, p in self.crop_path]
        else:
            data.pop("crop_path", None)  # keeps the hash of every pre-existing setting
        if self.layout == LAYOUT_CROP:
            data.pop("layout", None)
        if self.facecam is None:
            data.pop("facecam", None)
        else:
            data["facecam"] = list(self.facecam)
        if self.facecam_reach is None:
            data.pop("facecam_reach", None)
        else:
            data["facecam_reach"] = list(self.facecam_reach)
        if self.side_cam is None:
            data.pop("side_cam", None)
        else:
            data["side_cam"] = list(self.side_cam)
        if self.caption_language == CAPTIONS_SPOKEN:
            data.pop("caption_language", None)
        if not self.view_changes:
            data.pop("view_changes", None)
        return data

    def to_json(self) -> str:
        """Canonical JSON (stable key order)."""
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ShortConfig:
        """Rebuild from :meth:`to_dict` output; unknown keys are ignored."""
        try:
            return cls(
                start_s=float(data["start_s"]),
                end_s=float(data["end_s"]),
                crop_position=float(data.get("crop_position", 0.5)),
                crop_path=tuple((float(t), float(p)) for t, p in data.get("crop_path", ())),
                captions=_build(CaptionStyle, data.get("captions")),
                text_overrides={int(k): str(v) for k, v in data.get("text_overrides", {}).items()},
                audio=_build(AudioSettings, data.get("audio")),
                polish=_build(PolishSettings, data.get("polish")),
                output=_build(OutputSettings, data.get("output")),
                layout=str(data.get("layout", LAYOUT_CROP)),
                facecam=_read_facecam(data.get("facecam")),
                facecam_reach=_read_facecam(data.get("facecam_reach")),
                side_cam=_read_facecam(data.get("side_cam")),
                caption_language=str(data.get("caption_language", CAPTIONS_SPOKEN)),
                view_changes=tuple(
                    ViewChange(
                        float(change["start_s"]),
                        float(change["end_s"]),
                        str(change.get("layout", LAYOUT_CROP)),
                        float(change.get("position", 0.5)),
                    )
                    for change in data.get("view_changes", ())
                ),
                then=tuple(cls.from_dict(part) for part in data.get("then", ())),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ShortConfigError(f"Stored Short settings are unreadable: {exc}") from exc

    @classmethod
    def from_json(cls, text: str) -> ShortConfig:
        """Rebuild from :meth:`to_json` output."""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ShortConfigError(f"Stored Short settings are not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ShortConfigError("Stored Short settings are not an object")
        return cls.from_dict(data)

    def config_hash(self, *, video_sha256: str, kind: str, has_audio: bool) -> str:
        """Stable id of what a render would produce (source, settings, preview or export)."""
        text = f"{CONFIG_VERSION}|{kind}|{video_sha256}|{int(has_audio)}|{self.to_json()}"
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


MAX_PATH_KEYFRAMES = 32


def _clean_path(
    path: tuple[tuple[float, float], ...], duration_s: float
) -> tuple[tuple[float, float], ...]:
    """Validated moving-crop keyframes: finite, in range, strictly increasing in time."""
    if len(path) > MAX_PATH_KEYFRAMES:
        raise ShortConfigError("The moving crop has too many keyframes")
    clean: list[tuple[float, float]] = []
    for t, p in path:
        if not (math.isfinite(t) and math.isfinite(p)):
            raise ShortConfigError("Moving crop keyframes must be numbers")
        t = _clamp(t, 0.0, max(duration_s, 0.0))
        if clean and t <= clean[-1][0]:
            raise ShortConfigError("Moving crop keyframes must go forward in time")
        clean.append((round(t, 3), round(_clamp(p, 0.0, 1.0), 4)))
    return tuple(clean)


def _clean_view_changes(
    changes: tuple[ViewChange, ...], clip_start_s: float
) -> tuple[ViewChange, ...]:
    """Validated view changes in time order. Messages give times as seconds of the Short.

    A change that now lies outside the clip is kept: it has no effect until the clip covers it
    again.
    """
    if len(changes) > MAX_VIEW_CHANGES:
        raise ShortConfigError(f"A Short can have at most {MAX_VIEW_CHANGES} view changes")

    def at(t: float) -> str:
        return f"{t - clip_start_s:.1f}s"

    clean: list[ViewChange] = []
    for change in sorted(changes, key=lambda c: (c.start_s, c.end_s)):
        if not all(math.isfinite(v) for v in (change.start_s, change.end_s, change.position)):
            raise ShortConfigError("View change times and positions must be numbers")
        start, end = round(change.start_s, 3), round(change.end_s, 3)
        if start < 0:
            raise ShortConfigError("A view change cannot start before the video does")
        if end - start < MIN_VIEW_CHANGE_S - 0.001:
            raise ShortConfigError(
                f"The view change from {at(start)} to {at(end)} must end at least "
                f"{MIN_VIEW_CHANGE_S:g}s after it starts"
            )
        if change.layout not in VIEW_CHANGE_LAYOUTS:
            raise ShortConfigError(f"Unknown view {change.layout!r}")
        if clean and start < clean[-1].end_s - 0.001:
            raise ShortConfigError(
                f"Two view changes overlap: {at(clean[-1].start_s)} to {at(clean[-1].end_s)} "
                f"and {at(start)} to {at(end)}"
            )
        position = round(_clamp(change.position, 0.0, 1.0), 4)
        clean.append(ViewChange(start, end, change.layout, position))
    return tuple(clean)


def visible_changes(config: ShortConfig) -> list[tuple[float, float, ViewChange]]:
    """``(from, to, change)`` in seconds of the Short, for the changes the clip covers."""
    found = []
    for change in config.view_changes:
        first = max(0.0, change.start_s - config.start_s)
        last = min(config.duration_s, change.end_s - config.start_s)
        if last - first > 0.001:
            found.append((round(first, 3), round(last, 3), change))
    return found


def view_at(config: ShortConfig, at_s: float) -> ViewChange | None:
    """The change in effect ``at_s`` seconds into the Short, or None for the usual view."""
    for first, last, change in visible_changes(config):
        if first <= at_s < last or (at_s >= last >= config.duration_s - 0.001):
            return change
    return None


def _check_layout(layout: str) -> str:
    if layout not in LAYOUTS:
        raise ShortConfigError(f"Unknown layout {layout!r}")
    return layout


def _read_facecam(data: Any) -> tuple[float, float, float, float] | None:
    if data is None:
        return None
    x, y, width, height = (float(v) for v in data)
    return x, y, width, height


def _clean_facecam(
    box: tuple[float, float, float, float] | None,
) -> tuple[float, float, float, float] | None:
    """A face camera box that lies inside the picture and is large enough to show."""
    if box is None:
        return None
    if not all(math.isfinite(v) for v in box):
        raise ShortConfigError("The face camera box must be numbers")
    x, y, width, height = (round(v, 4) for v in box)
    if min(x, y) < 0 or x + width > 1.0001 or y + height > 1.0001:
        raise ShortConfigError("The face camera box must lie inside the picture")
    if min(width, height) < MIN_FACECAM_SIDE:
        raise ShortConfigError("The face camera box is too small")
    return x, y, width, height


def layout_captions(captions: CaptionStyle, layout: str) -> CaptionStyle:
    """Caption style moved to suit ``layout``.

    The split layout puts captions under the seam; leaving it puts them back where the preset
    has them. A position the user chose themselves is left alone.
    """
    home = float(CAPTION_PRESETS.get(captions.preset, {}).get("position", CaptionStyle().position))
    if layout == LAYOUT_SPLIT and abs(captions.position - home) < 0.005:
        return replace(captions, position=SPLIT_CAPTION_POSITION)
    if layout != LAYOUT_SPLIT and abs(captions.position - SPLIT_CAPTION_POSITION) < 0.005:
        return replace(captions, position=home)
    return captions


def apply_layout(
    config: ShortConfig,
    layout: str,
    facecam: tuple[float, float, float, float] | None = None,
    reach: tuple[float, float, float, float] | None = None,
    side: tuple[float, float, float, float] | None = None,
) -> ShortConfig:
    """``config`` switched to ``layout``, with the captions moved to suit it.

    The split layout needs a face camera box. An earlier crop of the full screen does not
    carry over to it.
    """
    _check_layout(layout)
    captions = layout_captions(config.captions, layout)
    if layout != LAYOUT_SPLIT:
        return replace(
            config,
            layout=layout,
            facecam=None,
            facecam_reach=None,
            side_cam=None,
            captions=captions,
        )
    if facecam is None:
        raise ShortConfigError("The split layout needs a face camera box")
    position = config.crop_position if config.layout == LAYOUT_SPLIT else 0.5
    return replace(
        config,
        layout=layout,
        facecam=facecam,
        facecam_reach=reach,
        side_cam=side,
        crop_position=position,
        crop_path=(),
        captions=captions,
    )


def crop_x_expression(crop: CropGeometry, path: tuple[tuple[float, float], ...]) -> str:
    """FFmpeg ``x`` expression sliding the window along ``path`` (a number if it is steady)."""
    span = (crop.source_w - crop.source_w % 2) - crop.width
    if span <= 0 or not path:
        return str(crop.x)
    pts = [(t, round(p * span, 2)) for t, p in path]
    expr = f"{pts[-1][1]:g}"
    for (t0, x0), (t1, x1) in reversed(list(pairwise(pts))):
        seg = f"{x0:g}" if t1 <= t0 else f"{x0:g}+({x1 - x0:g})*(t-{t0:g})/{t1 - t0:g}"
        expr = f"if(lt(t,{t1:g}),{seg},{expr})"
    if len(pts) > 1:
        expr = f"if(lt(t,{pts[0][0]:g}),{pts[0][1]:g},{expr})"
    return expr


def _build(cls: Any, data: Any) -> Any:
    """Construct a settings dataclass from a dict, ignoring unknown keys."""
    if not isinstance(data, dict):
        return cls()
    names = {f for f in cls.__dataclass_fields__}
    return cls(**{k: v for k, v in data.items() if k in names})


def validate_range(
    start_s: float, end_s: float, source_duration_s: float | None = None
) -> tuple[float, float]:
    """Check a clip range; returns it rounded to milliseconds.

    Rejects non-numbers, negative or reversed ranges, clips shorter than ``MIN_CLIP_S``
    or longer than ``MAX_CLIP_S`` and clips that run past the end of the source.
    """
    if not (math.isfinite(start_s) and math.isfinite(end_s)):
        raise ShortConfigError("Start and end must be numbers")
    start, end = round(start_s, 3), round(end_s, 3)
    if start < 0:
        raise ShortConfigError("The clip cannot start before the beginning of the video")
    if end <= start:
        raise ShortConfigError("The clip must end after it starts")
    if end - start < MIN_CLIP_S:
        raise ShortConfigError(f"A Short must be at least {MIN_CLIP_S:g} seconds long")
    if end - start > MAX_CLIP_S:
        raise ShortConfigError(f"A Short can be at most {MAX_CLIP_S:g} seconds long")
    if source_duration_s is not None and end > source_duration_s + 0.001:
        raise ShortConfigError(
            f"The clip ends at {end:.1f}s but the video is only {source_duration_s:.1f}s long"
        )
    return start, end
