"""Word-level animated captions rendered with Pillow as a transparent image track.

The installed FFmpeg has no libass/drawtext, so captions are drawn here and
composited with the ``overlay`` filter. The active word is highlighted.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from iftyedits.core.transcript import Word

_FPS_TAIL = 0.001


@dataclass(frozen=True, slots=True)
class CaptionStyle:
    """Look and safe-area placement of captions."""

    font_size: int = 84
    color: tuple[int, int, int] = (255, 255, 255)
    highlight: tuple[int, int, int] = (255, 214, 10)
    stroke: int = 6
    center_y: float = 0.70
    margin: float = 0.08
    max_words: int = 3


@dataclass(frozen=True, slots=True)
class CaptionFrame:
    """A caption state shown from ``start`` to ``end``; ``chunk`` empty means no caption."""

    start: float
    end: float
    chunk: tuple[str, ...]
    active: int


def plan_frames(
    words: Sequence[Word], total: float, style: CaptionStyle, measure: Sequence[float] | None = None
) -> list[CaptionFrame]:
    """Group words into chunks and emit one frame per word (the active-word highlight).

    ``words`` must already be on the edited timeline. Gaps become empty frames.
    """
    frames: list[CaptionFrame] = []
    cursor = 0.0
    chunks = [words[i : i + style.max_words] for i in range(0, len(words), style.max_words)]
    for ci, chunk in enumerate(chunks):
        next_chunk_start = chunks[ci + 1][0].start if ci + 1 < len(chunks) else total
        for wi, word in enumerate(chunk):
            start = max(word.start, cursor)
            nxt = (
                chunk[wi + 1].start
                if wi + 1 < len(chunk)
                else min(word.end + 0.25, next_chunk_start)
            )
            end = min(max(nxt, start + 0.05), total)
            if start > cursor:
                frames.append(CaptionFrame(cursor, start, (), -1))
            if end > start:
                frames.append(CaptionFrame(start, end, tuple(w.text for w in chunk), wi))
                cursor = end
    if cursor < total:
        frames.append(CaptionFrame(cursor, total, (), -1))
    return frames


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def draw_frame(frame: CaptionFrame, size: tuple[int, int], style: CaptionStyle) -> Image.Image:
    """Draw one caption state on a transparent canvas, shrinking text to fit the safe width."""
    width, height = size
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    if not frame.chunk:
        return image
    draw = ImageDraw.Draw(image)
    safe = width * (1 - 2 * style.margin)
    font_size = style.font_size
    while True:
        font = _font(font_size)
        space = draw.textlength(" ", font=font)
        widths = [draw.textlength(w, font=font) for w in frame.chunk]
        total = sum(widths) + space * (len(widths) - 1)
        if total <= safe or font_size <= 20:
            break
        font_size -= 4
    x = (width - total) / 2
    y = height * style.center_y - font_size / 2
    for i, (word, w) in enumerate(zip(frame.chunk, widths, strict=True)):
        color = style.highlight if i == frame.active else style.color
        draw.text((x, y), word, font=font, fill=(*color, 255), stroke_width=style.stroke,
                  stroke_fill=(0, 0, 0, 255))  # fmt: skip
        x += w + space
    return image


def write_track(
    frames: Sequence[CaptionFrame], size: tuple[int, int], style: CaptionStyle, directory: Path
) -> Path:
    """Write PNGs plus an FFmpeg concat list and return the list path."""
    directory.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    cache: dict[tuple[tuple[str, ...], int], Path] = {}
    for frame in frames:
        key = (frame.chunk, frame.active)
        if key not in cache:
            cache[key] = directory / f"c{len(cache):04d}.png"
            draw_frame(frame, size, style).save(cache[key])
        lines.append(f"file '{cache[key].as_posix()}'")
        lines.append(f"duration {frame.end - frame.start:.4f}")
    if frames:
        lines.append(lines[-2])
    listing = directory / "captions.txt"
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return listing
