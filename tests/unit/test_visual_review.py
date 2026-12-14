"""Picture review: synthetic frames with and without text, soft, dark and flat pictures."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from iftyedits.adapters.visual_review import frame_stats
from iftyedits.core import visual_review as vr

W, H = 540, 960


def scene(seed: int = 0) -> Image.Image:
    """A varied, sharp picture: coloured blocks with thin edges."""
    rng = np.random.default_rng(seed)
    img = Image.new("RGB", (W, H), (90, 120, 150))
    draw = ImageDraw.Draw(img)
    for _ in range(60):
        x, y = int(rng.integers(0, W - 80)), int(rng.integers(0, H - 80))
        colour = tuple(int(c) for c in rng.integers(20, 235, 3))
        draw.rectangle([x, y, x + int(rng.integers(40, 160)), y + int(rng.integers(40, 160))],
                       fill=colour)  # fmt: skip
    return img


def with_subtitle(img: Image.Image) -> Image.Image:
    out = img.copy()
    draw = ImageDraw.Draw(out)
    draw.rectangle([0, 800, W, 880], fill=(15, 15, 15))
    for i in range(14):  # many short white strokes, like lettering
        x = 30 + i * 36
        draw.line([x, 815, x, 865], fill=(250, 250, 250), width=3)
        draw.line([x + 10, 815, x + 10, 840], fill=(250, 250, 250), width=3)
    return out


def test_sharp_picture_has_no_text_band_and_no_problems() -> None:
    stats = [frame_stats(scene(i)) for i in range(4)]
    assert all(s.text_rows is None for s in stats)
    assert vr.judge(stats).ok


def test_lettering_near_the_bottom_is_flagged_as_possible_burned_in_text() -> None:
    stats = [frame_stats(with_subtitle(scene(i))) for i in range(4)]
    assert all(s.text_rows is not None for s in stats)
    review = vr.judge(stats)
    assert review.text_share == 1.0 and review.text_band is not None
    assert review.text_band[0] > 0.7
    assert any("burned-in" in p for p in review.problems)


def test_blur_darkness_and_flatness_are_reported() -> None:
    soft = scene().filter(ImageFilter.GaussianBlur(14))
    assert vr.judge([frame_stats(soft)] * 4).problems
    dark = Image.new("RGB", (W, H), (8, 8, 8))
    text = " ".join(vr.judge([frame_stats(dark)] * 4).problems)
    assert "dark" in text and "flat" in text


def test_too_few_frames_is_reported_not_guessed() -> None:
    review = vr.judge([frame_stats(scene())])
    assert review.sharpness is None and "too few" in review.problems[0]


def test_text_band_must_be_in_most_frames() -> None:
    with_text = frame_stats(with_subtitle(scene(1)))
    plain = frame_stats(scene(2))
    assert vr.judge([with_text, plain, plain, plain]).text_share == 0.25
    assert not any("burned-in" in p for p in vr.judge([with_text, plain, plain, plain]).problems)
