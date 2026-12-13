"""Dynamic tracking, active-speaker choice, stacked layout, zoom: real FFmpeg on synthetic video.

The synthetic clip has two fixed "faces"; only the left mouth region is animated during the
first half and only the right one during the second. A stub detector reports the two boxes
(Haar cannot detect cartoon faces) while all motion analysis runs on the real pixels.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest
from PIL import Image

from iftyedits.config import Settings
from iftyedits.core.transcript import Word
from iftyedits.services.editing.render import Preset, render_edit
from iftyedits.services.editing.tracking import plan_camera
from iftyedits.services.editing.zoom import pan_expression, zoom_expression, zoom_shots

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed"),
]

LEFT = (100, 100, 100, 100)
RIGHT = (440, 100, 100, 100)
WORDS = [Word(f"w{i}", i * 0.5, i * 0.5 + 0.4) for i in range(16)]


class TwoFaces:
    def detect(self, frame: Any) -> list[tuple[int, int, int, int]]:
        return [LEFT, RIGHT]


@pytest.fixture
def talk(tmp_path: Path) -> Path:
    out = tmp_path / "two.mp4"
    expr = (
        "if(between(X,100,200)*between(Y,160,200)*lt(T,4),random(1)*255,"
        "if(between(X,440,540)*between(Y,160,200)*gte(T,4),random(1)*255,128))"
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=gray:s=640x360:d=8:r=15",
         "-f", "lavfi", "-i", "sine=f=200:d=8",
         "-vf", f"format=gray,geq=lum='{expr}',format=yuv420p", "-pix_fmt", "yuv420p", str(out)],
        check=True,
    )  # fmt: skip
    return out


def noisy(path: Path, at: float, box: tuple[int, int, int, int] | None = None) -> float:
    frame = path.with_suffix(f".{at}.png")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            str(at),
            "-i",
            str(path),
            "-frames:v",
            "1",
            str(frame),
        ],
        check=True,
    )
    image = Image.open(frame).convert("L")
    if box:
        image = image.crop(box)
    pixels = cast("tuple[int, ...]", image.get_flattened_data())
    mean = sum(pixels) / len(pixels)
    return float(sum((p - mean) ** 2 for p in pixels) / len(pixels))


def test_active_speaker_drives_dynamic_pan(talk: Path) -> None:
    plan = plan_camera(talk, 0.0, 8.0, WORDS, TwoFaces(), 640, 360)
    assert plan.layout == "single" and plan.keyframes
    first, last = plan.keyframes[0][1], plan.keyframes[-1][1]
    assert first < 250 < last  # starts on the left speaker, ends on the right one
    assert plan.confident_ratio is not None and plan.confident_ratio > 0.6
    times = [t for t, _ in plan.keyframes]
    assert times == sorted(times)


def test_uncertain_audio_holds_subject(talk: Path) -> None:
    plan = plan_camera(talk, 0.0, 8.0, [], TwoFaces(), 640, 360)  # nobody "speaking"
    xs = {round(x) for _, x in plan.keyframes}
    assert len(xs) == 1 and xs  # no speech evidence -> camera settles on one face, never jumps
    assert plan.confident_ratio is None


def test_dynamic_pan_renders_the_speaker(settings: Settings, talk: Path) -> None:
    plan = plan_camera(talk, 0.0, 8.0, WORDS, TwoFaces(), 640, 360)
    preset = Preset("dyn", face_aware=True)
    dyn = render_edit(
        talk, 0, 8, settings.derived_dir / "d.mp4", preset, settings, WORDS, camera=plan
    )
    static = render_edit(talk, 0, 8, settings.derived_dir / "s.mp4", Preset("st"), settings, WORDS)
    assert noisy(dyn.path, 1.0) > 100 and noisy(dyn.path, 7.0) > 100
    assert noisy(static.path, 1.0) < 10 and noisy(static.path, 7.0) < 10


def test_stacked_two_person_layout(settings: Settings, talk: Path) -> None:
    plan = plan_camera(talk, 0.0, 8.0, WORDS, TwoFaces(), 640, 360, want_stack=True)
    assert plan.layout == "stack" and plan.stack_centres is not None
    stack = Preset("stack", face_aware=True, two_person=True)
    out = render_edit(talk, 0, 8, settings.derived_dir / "k.mp4", stack, settings, camera=plan)
    top, bottom = (0, 0, 1080, 800), (0, 1100, 1080, 1700)
    late = out.duration - 1.0
    assert noisy(out.path, 1.0, top) > 60 and noisy(out.path, 1.0, bottom) < 10  # left talks
    assert noisy(out.path, late, bottom) > 60 and noisy(out.path, late, top) < 10  # right talks


def test_zoom_changes_the_framing_and_keeps_size(settings: Settings, tmp_path: Path) -> None:
    from iftyedits.adapters.ffmpeg import probe

    busy = tmp_path / "busy.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=8:r=15",
         "-f", "lavfi", "-i", "sine=f=200:d=8", "-pix_fmt", "yuv420p", str(busy)],
        check=True,
    )  # fmt: skip
    talk = busy
    zoomed = render_edit(talk, 0, 8, settings.derived_dir / "z.mp4", Preset("z", zoom=True),
                         settings, WORDS)  # fmt: skip
    plain = render_edit(talk, 0, 8, settings.derived_dir / "p.mp4", Preset("p"), settings, WORDS)
    info = probe(zoomed.path)
    assert (info.width, info.height) == (1080, 1920)
    assert zoomed.path.read_bytes() != plain.path.read_bytes()


def test_zoom_shots_split_at_joints_and_long_sentences() -> None:
    assert zoom_shots([3.0, 4.0], []) == [(0.0, 3.0), (3.0, 7.0)]
    assert zoom_shots([16.0], [8.0]) == [(0.0, 8.0), (8.0, 16.0)]
    assert zoom_shots([16.0], []) == [(0.0, 16.0)]  # never cut mid-sentence
    assert zoom_shots([16.0], [0.5, 15.9]) == [(0.0, 16.0)]  # too close to the edges


def test_expressions_are_piecewise() -> None:
    assert pan_expression([(0.0, 100.0)]) == "100.0"
    expr = pan_expression([(0.0, 100.0), (2.0, 300.0)])
    assert "gte(t,0.000)*lt(t,2.000)" in expr and "100.0" in expr
    assert "1.08" in zoom_expression([(0.0, 2.0), (2.0, 4.0)])
