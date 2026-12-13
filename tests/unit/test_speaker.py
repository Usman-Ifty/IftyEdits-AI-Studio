"""Choosing whose camera goes on top, and what each clip should show."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from iftyedits.adapters.ffmpeg import FFmpeg
from iftyedits.adapters.speaker import SIDE, mouth_motion, score
from iftyedits.core.framing import (
    FaceBox,
    camera_window,
    choose_speaker,
    facecam_faces,
    shows_person,
)
from iftyedits.ui import theme
from tests.unit.test_full_layout import CAM, CamShorts, produce


def face(x: float, y: float, height: float) -> FaceBox:
    return FaceBox(x, y, height * 9 / 16, height, 0.9)


MAIN = face(0.05, 0.45, 0.16)
GUEST = face(0.92, 0.07, 0.06)


def test_a_camera_against_a_side_counts_without_being_in_a_corner() -> None:
    assert facecam_faces([[MAIN]] * 10) == [MAIN]


def test_two_cameras_are_both_found_the_larger_first() -> None:
    assert facecam_faces([[GUEST, MAIN]] * 10) == [MAIN, GUEST]


def test_a_small_camera_is_not_used_while_the_main_one_keeps_moving() -> None:
    moving = [face(0.05 + 0.17 * (i % 4), 0.75, 0.16) for i in range(12)]
    assert facecam_faces([[GUEST, m] for m in moving]) == []


@pytest.mark.parametrize(
    ("motions", "chosen"),
    [
        ([0.05, 0.01], 0),  # the main person talks
        ([0.01, 0.05], 1),  # the other one talks
        ([0.050, 0.052], 0),  # too close to call: the main camera
        ([0.0, 0.0], 0),
        ([0.0, 0.0003], 0),  # noise on the small camera while nobody talks
        ([0.02], 0),
    ],
)
def test_the_talking_person_is_chosen(motions: list[float], chosen: int) -> None:
    assert choose_speaker(motions) == chosen


def test_a_person_filling_the_picture_is_told_from_a_screen() -> None:
    talking = FaceBox(0.4, 0.2, 0.2, 0.4, 0.9)
    assert shows_person([[talking]] * 6 + [[]] * 4)
    assert not shows_person([[talking]] * 4 + [[]] * 6)
    assert not shows_person([[MAIN]] * 10)
    assert not shows_person([])


def test_a_tall_camera_box_is_drawn_in_so_the_head_stays_whole() -> None:
    x, y, width, height = camera_window((0.0, 0.25, 0.23, 0.72), MAIN)
    assert (x, width) == (0.0, 0.23)
    assert y == pytest.approx(0.45 - 0.7 * 0.16, abs=0.001)
    assert y + height == pytest.approx(0.45 + 2 * 0.16, abs=0.001)
    snug = (0.02, 0.40, 0.2, 0.3)
    assert camera_window(snug, MAIN) == snug


def _pictures(moving_rows: slice, count: int = 12) -> bytes:
    stack = np.full((count, SIDE, SIDE), 100, np.uint8)
    stack[:, :4, :] = 0  # fixed contrast, so the spread is not zero
    stack[1::2, moving_rows, 14:34] = 200
    return stack.tobytes()


def test_a_moving_mouth_scores_higher_than_a_moving_forehead_or_nothing() -> None:
    mouth = score(_pictures(slice(32, 44)))
    assert mouth > 0.05
    assert score(_pictures(slice(8, 20))) == 0.0
    assert score(_pictures(slice(0, 0))) == 0.0
    assert score(b"") == 0.0


def test_one_burst_of_movement_does_not_count_as_talking() -> None:
    still = np.frombuffer(_pictures(slice(0, 0)), np.uint8).reshape(-1, SIDE, SIDE).copy()
    still[5, 32:44, 14:34] = 255
    assert score(still.tobytes()) == 0.0


@pytest.mark.ffmpeg
def test_mouth_motion_is_measured_from_a_real_video(tmp_path: Path) -> None:
    video = tmp_path / "talk.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            "color=gray:s=320x180:r=24:d=3", "-f", "lavfi", "-i",
            "color=white:s=40x16:r=24:d=3", "-filter_complex",
            "[0][1]overlay=40:110:enable='lt(mod(n,4),2)'", "-pix_fmt", "yuv420p", str(video),
        ],
        check=True,
        timeout=60,
    )  # fmt: skip
    ffmpeg = FFmpeg("ffmpeg")
    talking = FaceBox(0.1, 0.2, 0.2, 0.6, 0.9)
    quiet = FaceBox(0.6, 0.2, 0.2, 0.6, 0.9)
    moved = mouth_motion(ffmpeg, video, 0.0, 3.0, talking, tmp_path)
    assert moved > mouth_motion(ffmpeg, video, 0.0, 3.0, quiet, tmp_path)
    assert mouth_motion(ffmpeg, tmp_path / "none.mp4", 0.0, 3.0, talking, tmp_path) == 0.0
    assert [p.name for p in tmp_path.iterdir()] == ["talk.mp4"]  # nothing left behind


class Shown(CamShorts):
    """No face camera; says whether a person is the picture."""

    def __init__(self, person: bool | None, **kwargs: Any) -> None:
        super().__init__(None, **kwargs)
        self.person = person

    def shows_person(self, project_id: int) -> bool | None:
        return self.person


@pytest.mark.parametrize("layout", ["auto", "split"])
def test_a_clip_without_camera_or_person_shows_the_whole_picture(layout: str) -> None:
    assert produce(Shown(False), layout).layout == "full"


@pytest.mark.parametrize("person", [True, None])
def test_a_person_or_an_unknown_picture_is_cropped_as_before(person: bool | None) -> None:
    saved = produce(Shown(person))
    assert saved.layout == "crop" and saved.crop_position == 0.8


def test_choosing_fill_screen_still_crops() -> None:
    assert produce(Shown(False), "crop").layout == "crop"


def test_the_other_camera_is_saved_with_the_split() -> None:
    class Two(CamShorts):
        def find_facecam(self, project_id: int) -> Any:
            found = super().find_facecam(project_id)
            assert found is not None
            return type(found)(found.box, found.reach, (0.0, 0.0, 0.1, 0.2))

    saved = produce(Two(CAM))
    assert saved.layout == "split" and saved.side_cam == (0.0, 0.0, 0.1, 0.2)


def test_every_kind_of_toast_has_its_own_colour() -> None:
    css = theme.toast_css()
    for kind, tone in theme.TOAST_TONES.items():
        assert f'a[href="#ie-toast-{kind}"]' in css and theme.TONES[tone][0] in css
    assert len({theme.TONES[t][0] for t in theme.TOAST_TONES.values()}) == 4
    assert theme.CSS.count("</style>") == 1 and css in theme.CSS
