"""Draw a thumbnail with Pillow: a frame of the Short, lifted colours and a big headline."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

from iftyedits.adapters.caption_render import Font, find_font
from iftyedits.core.thumbnails import LOOKS, THUMBNAIL_SIZE, Design

HEAVY_FONTS = (
    "/System/Library/Fonts/Supplemental/Impact.ttf",
    "/Library/Fonts/Impact.ttf",
)
"""Used for Latin headlines when present; otherwise the caption fonts."""
LINE_WIDTH = 0.88
MAX_LINES = 3
BIGGEST = 190
SMALLEST = 70
CENTERS = {"top": 0.20, "middle": 0.48, "bottom": 0.68}
"""Headline centre as a share of the height; "bottom" stays above the Shorts buttons."""


def _font(size: int, text: str) -> Font:
    if all(ord(c) < 0x250 or c in "\u2018\u2019\u201c\u201d" for c in text):
        for path in HEAVY_FONTS:
            if Path(path).is_file():
                return ImageFont.truetype(path, size=size)
    return find_font(size, bold=True, text=text)[0]


def _wrap(words: list[str], size: int, width: float) -> list[list[str]] | None:
    """Lines that fit ``width`` at ``size``, or None when they do not."""
    font = _font(size, " ".join(words))
    lines: list[list[str]] = []
    for word in words:
        if font.getlength(word) > width:
            return None
        if lines and font.getlength(" ".join([*lines[-1], word])) <= width:
            lines[-1].append(word)
        else:
            lines.append([word])
    return lines if len(lines) <= MAX_LINES else None


def _fit(words: list[str], width: float) -> tuple[int, list[list[str]]]:
    for size in range(BIGGEST, SMALLEST - 1, -6):
        lines = _wrap(words, size, width)
        if lines is not None:
            return size, lines
    # a very long word: one per line at the smallest size, which may reach the edges
    return SMALLEST, [[word] for word in words[:MAX_LINES]]


def _shade(picture: Image.Image, colour: str, center: float, spread: int) -> Image.Image:
    """Darken a soft band behind the headline."""
    width, height = picture.size
    column = Image.new("L", (1, height))
    for y in range(height):
        distance = abs(y - center * height)
        column.putpixel((0, y), max(0, round(190 * (1 - (distance / (spread * 1.5)) ** 2))))
    layer = Image.new("RGB", picture.size, colour)
    return Image.composite(layer, picture, column.resize((width, height)))


def render_design(frame: Image.Image, design: Design) -> Image.Image:
    """The finished thumbnail."""
    look = LOOKS[design.look]
    picture = ImageOps.fit(frame.convert("RGB"), THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
    picture = ImageEnhance.Color(picture).enhance(1.35)
    picture = ImageEnhance.Contrast(picture).enhance(1.15)
    picture = ImageEnhance.Sharpness(picture).enhance(1.4)
    width, height = picture.size
    words = design.headline.upper().split()
    size, lines = _fit(words, width * LINE_WIDTH)
    line_height = round(size * 1.18)
    block = line_height * len(lines)
    center = CENTERS[design.position]
    picture = _shade(picture, look.shade, center, max(block, 360))
    draw = ImageDraw.Draw(picture)
    font = _font(size, design.headline.upper())
    accent = design.accent.upper().strip(".,!?:;\"'")
    plain = [w.strip(".,!?:;\"'") for w in words]
    if accent not in plain:
        accent = max(plain, key=len)  # something always stands out
    stroke = max(6, size // 13)
    space = font.getlength(" ")
    y = center * height - block / 2
    for line in lines:
        x = (width - font.getlength(" ".join(line))) / 2
        for word in line:
            fill = look.accent if word.strip(".,!?:;\"'") == accent else look.text
            for offset, colour in ((stroke, look.outline), (0, fill)):
                draw.text(
                    (x + offset, y + offset),
                    word,
                    font=font,
                    fill=colour,
                    stroke_width=stroke,
                    stroke_fill=look.outline,
                )
            x += font.getlength(word) + space
        y += line_height
    bar = min(width * 0.36, font.getlength(" ".join(lines[-1])))
    draw.rounded_rectangle(
        ((width - bar) / 2, y + 26, (width + bar) / 2, y + 48), radius=11, fill=look.accent
    )
    return picture
