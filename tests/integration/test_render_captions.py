"""Real FFmpeg renders with captions and pause removal on synthetic media."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest
from PIL import Image

from iftyedits.adapters.ffmpeg import probe
from iftyedits.config import Settings
from iftyedits.core.transcript import Word
from iftyedits.services.editing.render import PRESETS, Preset, render_edit
from iftyedits.services.editing.timeline import keep_segments, remap
from iftyedits.services.quality.checks import Status, check_clip

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed"),
]

WORDS = [
    Word("Hello", 0.5, 1.0), Word("there", 1.1, 1.6), Word("friends.", 1.7, 2.3),
    Word("Later", 6.0, 6.5), Word("we", 6.6, 6.8), Word("talk.", 6.9, 7.4),
]  # fmt: skip


@pytest.fixture
def source(tmp_path: Path) -> Path:
    out = tmp_path / "src.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=9:r=15",
         "-f", "lavfi", "-i", "sine=f=250:d=9", "-pix_fmt", "yuv420p", str(out)],
        check=True,
    )  # fmt: skip
    return out


def test_keep_segments_cuts_long_pause_only() -> None:
    segs = keep_segments(WORDS, 0.0, 8.0)
    assert len(segs) == 2
    assert segs[0][1] == pytest.approx(2.5)
    assert segs[1][0] == pytest.approx(5.8)
    assert keep_segments(WORDS[:3], 0.0, 3.0) == [(0.0, 3.0)]
    assert remap(6.0, segs) == pytest.approx(2.5 + 0.2)


def test_render_with_captions_and_silence_removal(settings: Settings, source: Path) -> None:
    preset = Preset("t", captions=True, remove_silence=True)
    out = render_edit(source, 0.0, 8.0, settings.derived_dir / "c.mp4", preset, settings, WORDS)
    assert out.duration < 8.0 - 2.5
    assert abs(probe(out.path).duration - out.duration) < 0.3
    assert out.caption_spans
    report = check_clip(out.path, 3, 8, caption_times=out.caption_spans)
    assert not report.failures
    assert {c.name: c.status for c in report.checks}["caption_timing"] is Status.PASS
    frame = settings.derived_dir / "f.png"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", "0.7", "-i", str(out.path), "-frames:v", "1",
         str(frame)],
        check=True,
    )  # fmt: skip
    image = Image.open(frame).convert("RGB")
    band = image.crop((0, int(image.height * 0.6), image.width, int(image.height * 0.8)))
    pixels = cast("tuple[tuple[int, int, int], ...]", band.get_flattened_data())
    assert any(r > 230 and g > 190 and b < 80 for r, g, b in pixels), "no highlighted word"


def test_render_without_words_has_no_captions(settings: Settings, source: Path) -> None:
    out = render_edit(
        source, 0.0, 5.0, settings.derived_dir / "n.mp4", PRESETS["podcast"], settings
    )
    assert out.caption_spans == []
    assert out.duration == pytest.approx(5.0)


def test_music_is_mixed_under_voice(settings: Settings, tmp_path: Path) -> None:
    from iftyedits.adapters.ffmpeg import detect_silences

    quiet = tmp_path / "quiet.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=6:r=10",
         "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "6", "-pix_fmt", "yuv420p",
         str(quiet)],
        check=True,
    )  # fmt: skip
    song = tmp_path / "song.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=330:d=2", str(song)], check=True
    )
    plain = render_edit(quiet, 0, 5, settings.derived_dir / "p.mp4", PRESETS["default"], settings)
    mixed = render_edit(
        quiet, 0, 5, settings.derived_dir / "m.mp4", PRESETS["default"], settings, music=song
    )
    assert detect_silences(plain.path, min_seconds=3.0)
    assert not detect_silences(mixed.path, min_seconds=1.0)  # looped music fills all 5 s
    assert abs(probe(mixed.path).duration - 5.0) < 0.3


def test_music_with_captions_uses_correct_input(
    settings: Settings, source: Path, tmp_path: Path
) -> None:
    song = tmp_path / "s.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=330:d=2", str(song)], check=True
    )
    out = render_edit(
        source, 0.0, 8.0, settings.derived_dir / "mc.mp4", Preset("t", captions=True), settings,
        WORDS, music=song,
    )  # fmt: skip
    assert out.caption_spans and probe(out.path).has_audio
