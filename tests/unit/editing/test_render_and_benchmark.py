"""Tests for presets, rendering and benchmark metrics."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from iftyedits.config import Settings
from iftyedits.core.errors import OriginalProtectionError
from iftyedits.services.benchmark.metrics import (
    Judged,
    boundary_error,
    compare_configs,
    precision_at_k,
    word_error_rate,
)
from iftyedits.services.editing.render import PRESETS, build_filters, render_clip
from iftyedits.services.quality.checks import Status, check_clip


def test_presets_cover_required_names_and_differ() -> None:
    assert {"default", "podcast", "gaming", "streamer", "interview", "motivational"} <= set(PRESETS)
    assert build_filters(PRESETS["podcast"], 10) != build_filters(PRESETS["gaming"], 10)
    assert "fade" in build_filters(PRESETS["motivational"], 10)[0]


def test_render_rejects_bad_ranges_and_protected_paths(settings: Settings, tmp_path: Path) -> None:
    src = tmp_path / "s.mp4"
    with pytest.raises(ValueError):
        render_clip(src, 5, 5, settings.derived_dir / "a.mp4", PRESETS["default"], settings)
    with pytest.raises(OriginalProtectionError):
        render_clip(src, 0, 5, settings.originals_dir / "a.mp4", PRESETS["default"], settings)
    with pytest.raises(OriginalProtectionError):
        render_clip(src, 0, 5, tmp_path / "elsewhere.mp4", PRESETS["default"], settings)


@pytest.mark.ffmpeg
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
@pytest.mark.parametrize("name", ["default", "podcast"])
def test_render_produces_vertical_clip_and_leaves_source(
    settings: Settings, tmp_path: Path, name: str
) -> None:
    src = tmp_path / "src.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=6:r=15",
         "-f", "lavfi", "-i", "sine=f=250:d=6", "-pix_fmt", "yuv420p", str(src)],
        check=True,
    )  # fmt: skip
    before = src.read_bytes()
    out = render_clip(src, 1, 5, settings.derived_dir / "o.mp4", PRESETS[name], settings)
    report = check_clip(out, 3, 5, caption_times=[(0.0, 1.0)])
    assert {c.name: c.status for c in report.checks}["aspect_ratio"] is Status.PASS
    assert not report.failures
    assert src.read_bytes() == before


def test_precision_boundary_wer() -> None:
    items = [Judged(0.9, True, 0, 1), Judged(0.8, False, 0, 1), Judged(0.1, True, 0, 1)]
    assert precision_at_k(items, 2) == 0.5
    assert precision_at_k([], 3) is None
    assert boundary_error((1.0, 10.0), (2.0, 9.0)) == 1.0
    assert word_error_rate("the quick fox", "the quack fox") == pytest.approx(1 / 3)
    assert word_error_rate("a b", "") == 1.0
    with pytest.raises(ValueError):
        word_error_rate("", "x")
    assert compare_configs({"a": items, "b": []}, 1) == {"a": 1.0, "b": None}
