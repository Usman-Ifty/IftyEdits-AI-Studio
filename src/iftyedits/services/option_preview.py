"""Pictures that show what the production choices will look like, before anything is made.

They are drawn by the same framing and caption code as the real Short. The source is a frame of
an earlier video in the library with a face camera, or a drawn sample. Nothing is downloaded.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass

from PIL import Image

from iftyedits.adapters.preview_art import SAMPLE_FACECAM, sample_frame
from iftyedits.adapters.short_render import framed_still
from iftyedits.config import Settings
from iftyedits.core.captions import CaptionCue, CueWord
from iftyedits.core.errors import IftyEditsError
from iftyedits.core.shorts import (
    CAPTIONS_ENGLISH,
    LAYOUT_CROP,
    LAYOUT_SPLIT,
    CaptionStyle,
    compute_crop,
    layout_captions,
)
from iftyedits.services.shorts import build_short_service
from iftyedits.storage.shorts import ShortRepository

logger = logging.getLogger(__name__)

Fractions = tuple[float, float, float, float]
SAMPLE_KEY = "sample"
SAMPLE_LINES = {
    CAPTIONS_ENGLISH: "Bro, look how fast this car is!",
    "spoken": "Bhai yeh gaadi kitni tez hai!",
}
PREVIEW_HEIGHT = 640
SHARP_CAMERA = 0.04
"""Smallest share of the picture a face camera needs to look sharp enough in a preview."""
STRIP_SHARE = 0.2
"""Height of a subtitle strip as a share of the screen height."""


@dataclass(frozen=True, slots=True)
class PreviewSource:
    """The picture the previews are made from."""

    key: str
    frame: Image.Image
    facecam: Fractions | None
    reach: Fractions | None
    real: bool
    """True when the picture is from a video in the library."""
    side: Fractions | None = None


def sample_source() -> PreviewSource:
    """The drawn sample."""
    return PreviewSource(SAMPLE_KEY, sample_frame(), SAMPLE_FACECAM, None, False)


def preview_source(settings: Settings, conn: sqlite3.Connection) -> PreviewSource:
    """A frame from the newest Short with a large enough face camera, else the drawn sample."""
    for project in ShortRepository(conn).list_projects():
        config = project.config
        if config.facecam is None or config.facecam[2] * config.facecam[3] < SHARP_CAMERA:
            continue
        at = config.start_s + config.duration_s / 3
        try:
            still = build_short_service(settings, conn).still(project.video_id, at)
            with Image.open(still) as image:
                frame = image.convert("RGB")
        except (IftyEditsError, OSError) as exc:
            logger.info("Preview picture unavailable: %s", exc)
            continue
        # the file's own name and time, so a reused video id never shows an old picture
        key = f"{still.name}-{still.stat().st_mtime_ns}"
        return PreviewSource(
            key, frame, config.facecam, config.facecam_reach, True, config.side_cam
        )
    return sample_source()


def _style(preset: str, layout: str) -> CaptionStyle:
    return layout_captions(CaptionStyle.from_preset(preset), layout)


def _shown_layout(source: PreviewSource, layout: str) -> str:
    """What ``layout`` (including ``"auto"``) turns into for this picture."""
    if layout in ("auto", LAYOUT_SPLIT):
        return LAYOUT_SPLIT if source.facecam is not None else LAYOUT_CROP
    return layout


def _cue(language: str) -> CaptionCue:
    text = SAMPLE_LINES.get(language, SAMPLE_LINES[CAPTIONS_ENGLISH])
    words = tuple(CueWord(word, i * 0.3, i * 0.3 + 0.3) for i, word in enumerate(text.split()))
    return CaptionCue(0.0, words[-1].end_s, text, words, "word", 0)


def short_preview(
    source: PreviewSource,
    layout: str,
    preset: str,
    language: str,
    *,
    height: int = PREVIEW_HEIGHT,
) -> Image.Image:
    """The whole 9:16 screen with these choices."""
    shown = _shown_layout(source, layout)
    return framed_still(
        source.frame,
        compute_crop(source.frame.width, source.frame.height, 0.5),
        _cue(language),
        _style(preset, shown),
        out_height=height,
        active_word=2,
        layout=shown,
        facecam=source.facecam,
        reach=source.reach,
        side=source.side,
    )


def subtitle_strip(source: PreviewSource, layout: str, preset: str, language: str) -> Image.Image:
    """The band of the screen around the subtitles, to compare styles side by side."""
    screen = short_preview(source, layout, preset, language)
    centre = _style(preset, _shown_layout(source, layout)).position * screen.height
    half = round(screen.height * STRIP_SHARE / 2)
    top = max(0, min(round(centre) - half, screen.height - 2 * half))
    return screen.crop((0, top, screen.width, top + 2 * half))
