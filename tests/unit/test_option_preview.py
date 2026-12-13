"""Previews of the production choices, drawn by the real framing and caption code."""

from __future__ import annotations

import pytest
from PIL import ImageChops

from iftyedits.config import Settings
from iftyedits.core.shorts import CAPTION_LANGUAGES, CAPTION_PRESETS, LAYOUTS
from iftyedits.services.option_preview import (
    preview_source,
    sample_source,
    short_preview,
    subtitle_strip,
)
from iftyedits.storage.db import open_database


def test_an_empty_library_uses_the_drawn_sample(settings: Settings) -> None:
    conn = open_database(settings.db_path)
    try:
        source = preview_source(settings, conn)
    finally:
        conn.close()
    assert not source.real and source.facecam is not None


@pytest.mark.parametrize("layout", ["auto", *LAYOUTS])
@pytest.mark.parametrize("language", CAPTION_LANGUAGES)
def test_every_layout_and_language_draws_a_vertical_screen(layout: str, language: str) -> None:
    picture = short_preview(sample_source(), layout, "boxed", language)
    assert picture.size == (360, 640)


def test_layouts_and_styles_look_different() -> None:
    source = sample_source()
    layouts = [short_preview(source, name, "boxed", "english") for name in LAYOUTS]
    for i, first in enumerate(layouts):
        for second in layouts[i + 1 :]:
            assert ImageChops.difference(first, second).getbbox() is not None
    strips = {subtitle_strip(source, "auto", n, "english").tobytes() for n in CAPTION_PRESETS}
    assert len(strips) == len(CAPTION_PRESETS)


def test_automatic_without_a_face_camera_fills_the_screen() -> None:
    sample = sample_source()
    plain = type(sample)("plain", sample.frame, None, None, False)
    auto = short_preview(plain, "auto", "classic", "english")
    crop = short_preview(plain, "crop", "classic", "english")
    assert ImageChops.difference(auto, crop).getbbox() is None
