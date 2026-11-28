"""A drawn sample picture of a gaming video with a face camera, for option previews when the
library has no real one yet. Nobody is depicted."""

from __future__ import annotations

from PIL import Image, ImageDraw

SAMPLE_SIZE = (1280, 720)
SAMPLE_FACECAM = (0.025, 0.64, 0.22, 0.32)
"""The drawn face camera as ``(x, y, width, height)`` fractions of the picture."""


def sample_frame() -> Image.Image:
    """Sunset road with a car, a map in the corner and a face camera at the bottom left."""
    width, height = SAMPLE_SIZE
    image = Image.new("RGB", SAMPLE_SIZE)
    draw = ImageDraw.Draw(image)
    horizon = int(height * 0.52)
    for y in range(horizon):
        t = y / horizon
        draw.line((0, y, width, y), fill=(int(40 + 215 * t), int(40 + 100 * t), int(110 - 20 * t)))
    draw.ellipse((width * 0.56, horizon - 150, width * 0.56 + 190, horizon + 40), (255, 210, 120))
    for i in range(14):
        x = i * 100 - 20
        top = horizon - 60 - (i * 37) % 130
        draw.rectangle((x, top, x + 70, horizon), fill=(32, 24, 52))
    draw.rectangle((0, horizon, width, height), fill=(38, 62, 48))
    road = [(width * 0.44, horizon), (width * 0.56, horizon), (width * 0.86, height),
            (width * 0.14, height)]  # fmt: skip
    draw.polygon(road, fill=(52, 54, 64))
    for step in range(5):
        y = horizon + 15 + step * step * 14
        draw.rectangle((width / 2 - 3 - step, y, width / 2 + 3 + step, y + 10 + step * 8), "white")
    car_x, car_y = width * 0.40, height * 0.66
    draw.rounded_rectangle((car_x, car_y, car_x + 260, car_y + 120), 34, fill=(214, 48, 49))
    roof = (car_x + 45, car_y - 55, car_x + 215, car_y + 25)
    draw.rounded_rectangle(roof, 28, fill=(170, 32, 40))
    window = (car_x + 62, car_y - 40, car_x + 198, car_y + 4)
    draw.rounded_rectangle(window, 14, fill=(150, 200, 230))
    for wheel in (car_x + 12, car_x + 186):
        draw.rounded_rectangle((wheel, car_y + 96, wheel + 62, car_y + 146), 14, fill=(16, 16, 20))
    draw.ellipse((width - 200, height - 200, width - 40, height - 40), (24, 34, 44), "white", 4)
    draw.polygon([(width - 120, height - 150), (width - 140, height - 95),
                  (width - 100, height - 95)], fill=(90, 200, 255))  # fmt: skip
    _face_camera(draw)
    return image


def _face_camera(draw: ImageDraw.ImageDraw) -> None:
    width, height = SAMPLE_SIZE
    x, y, w, h = SAMPLE_FACECAM
    left, top, right, bottom = x * width, y * height, (x + w) * width, (y + h) * height
    draw.rectangle((left, top, right, bottom), fill=(58, 44, 110))
    middle = (left + right) / 2
    draw.rounded_rectangle((middle - 90, bottom - 75, middle + 90, bottom), 40, (232, 90, 90))
    draw.ellipse((middle - 48, top + 38, middle + 48, top + 152), fill=(226, 178, 140))
    draw.pieslice((middle - 52, top + 28, middle + 52, top + 112), 180, 360, fill=(40, 28, 24))
    for eye in (-20, 20):
        draw.ellipse((middle + eye - 6, top + 88, middle + eye + 6, top + 100), (30, 30, 40))
    draw.arc((middle - 22, top + 96, middle + 22, top + 132), 20, 160, (120, 50, 50), 5)
    draw.rectangle((left, top, right, bottom), outline=(140, 120, 255), width=5)
