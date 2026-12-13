"""Tests for face-aware focus selection and the framing check."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from iftyedits.adapters.faces import HaarFaceDetector
from iftyedits.config import Settings
from iftyedits.services.editing.framing import check_framing, focus_from_boxes, plan_framing
from iftyedits.services.editing.render import PRESETS, render_edit
from iftyedits.services.quality.checks import QualityReport, Status, with_framing


def test_focus_centres_on_largest_face() -> None:
    boxes = [[(100, 0, 50, 50), (800, 0, 200, 200)]] * 3  # largest face centre x=900
    focus = focus_from_boxes(boxes, frame_width=1920, crop_width=608, default=0.5)
    assert focus == pytest.approx((900 - 304) / (1920 - 608))


def test_focus_clamps_and_defaults() -> None:
    assert focus_from_boxes([[(0, 0, 20, 20)]], 1920, 608, 0.5) == 0.0
    assert focus_from_boxes([[(1900, 0, 20, 20)]], 1920, 608, 0.5) == 1.0
    assert focus_from_boxes([[], []], 1920, 608, 0.3) == 0.3
    assert focus_from_boxes([[(0, 0, 9, 9)]], 608, 608, 0.4) == 0.4


class StubDetector:
    def __init__(self, boxes: list[tuple[int, int, int, int]]) -> None:
        self.boxes = boxes

    def detect(self, frame: Any) -> list[tuple[int, int, int, int]]:
        return self.boxes


@pytest.fixture
def video(tmp_path: Path) -> Path:
    out = tmp_path / "v.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=4:r=10",
         "-f", "lavfi", "-i", "sine=f=200:d=4", "-pix_fmt", "yuv420p", str(out)],
        check=True,
    )  # fmt: skip
    return out


@pytest.mark.ffmpeg
def test_real_haar_finds_no_face_in_synthetic_video(video: Path) -> None:
    plan = plan_framing(video, 0, 3, HaarFaceDetector(), 640, 202, 0.5)
    assert plan.frames_sampled >= 2 and plan.frames_with_faces == 0
    assert plan.focus_x == 0.5


@pytest.mark.ffmpeg
def test_stub_faces_drive_render_focus_and_check(settings: Settings, video: Path) -> None:
    stub = StubDetector([(300, 100, 100, 100)])
    plan = plan_framing(video, 0, 3, stub, 640, 202, 0.5)
    assert plan.focus_x == pytest.approx((350 - 101) / (640 - 202))
    out = render_edit(video, 0, 3, settings.derived_dir / "f.mp4", PRESETS["default"], settings,
                      focus_x=plan.focus_x)  # fmt: skip
    ok = check_framing(out.path, out.duration, stub, plan.frames_with_faces, plan.frames_sampled)
    assert ok.status is Status.PASS
    lost = check_framing(out.path, out.duration, StubDetector([]), 3, 3)
    assert lost.status is Status.FAIL
    none = check_framing(out.path, out.duration, stub, 0, 3)
    assert none.status is Status.UNVERIFIED


def test_with_framing_replaces_placeholder(tmp_path: Path) -> None:
    from iftyedits.services.quality.checks import Check

    report = QualityReport(tmp_path, [Check("framing", Status.UNVERIFIED, "x")])
    with_framing(report, Check("framing", Status.PASS, "ok"))
    assert [c.status for c in report.checks] == [Status.PASS]
