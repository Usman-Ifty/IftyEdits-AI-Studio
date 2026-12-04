"""The split and whole-picture layouts: geometry, settings, face camera search and choices.

No real model and no video: faces and pictures are generated.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest
from PIL import Image

from iftyedits.adapters.framing import inset_box, margin_box, union_box
from iftyedits.adapters.short_render import (
    EncodeChoice,
    build_args,
    framed_still,
    split_guide,
)
from iftyedits.core.errors import ShortConfigError
from iftyedits.core.framing import FaceBox, FaceCamera, facecam_face, grown_faces
from iftyedits.core.shorts import (
    CAPTION_PRESETS,
    SPLIT_CAPTION_POSITION,
    CaptionStyle,
    ShortConfig,
    apply_layout,
    compose_full,
    compose_split,
    compute_crop,
)
from iftyedits.services.production import ProductionOptions
from tests.unit.test_production import FramingShorts, cand, make, run

CAM = (0.78, 0.006, 0.215, 0.347)
REACH = (0.716, 0.006, 0.279, 0.45)
BASE = ShortConfig(start_s=1.0, end_s=20.0)
SIZES = [(1080, 1920), (720, 1280), (540, 960)]


def inside(box: Any, width: int, height: int) -> bool:
    even = not any(v % 2 for v in (box.x, box.y, box.width, box.height))
    fits = box.x >= 0 and box.y >= 0 and box.width > 0 and box.height > 0
    return even and fits and box.x + box.width <= width and box.y + box.height <= height


def shared_area(box: Any, cam: tuple[float, ...], width: int, height: int) -> float:
    x, y, w, h = cam
    across = min(box.x + box.width, (x + w) * width) - max(box.x, x * width)
    down = min(box.y + box.height, (y + h) * height) - max(box.y, y * height)
    return float(max(0.0, across) * max(0.0, down))


# ---------------------------------------------------------------------- split geometry


@pytest.mark.parametrize("out", SIZES)
@pytest.mark.parametrize("source", [(1920, 1080), (1280, 720), (640, 480), (720, 720), (720, 1280)])
@pytest.mark.parametrize(
    "cam",
    [CAM, (0.0, 0.0, 0.25, 0.35), (0.0, 0.65, 0.25, 0.35), (0.7, 0.6, 0.3, 0.4)],
)
def test_the_face_camera_is_never_shown_twice(
    source: tuple[int, int], out: tuple[int, int], cam: tuple[float, ...]
) -> None:
    plan = compose_split(*source, cast(Any, cam), *out)
    assert inside(plan.cam_source, *source) and inside(plan.game_source, *source)
    assert shared_area(plan.game_source, cam, *source) == 0
    assert 0 < plan.cam_h < out[1] and plan.rest >= 0
    assert plan.cam_h + plan.game_h + plan.rest == out[1]
    for box, height in ((plan.cam_source, plan.cam_h), (plan.game_source, plan.game_h)):
        assert box.width / box.height == pytest.approx(out[0] / height, rel=0.03)


def test_everything_beside_a_corner_camera_stays_in_view() -> None:
    plan = compose_split(1920, 1080, CAM, 1080, 1920)
    game = plan.game_source
    assert (game.x, game.y, game.height) == (0, 0, 1080)
    assert game.width >= 0.78 * 1920 - 2  # the whole picture up to the camera
    assert plan.rest > 0  # shown uncut, with a backdrop below


def test_another_camera_at_the_edge_is_left_out() -> None:
    speaker = (0.0, 0.4, 0.23, 0.55)
    guest = (0.875, 0.03, 0.12, 0.18)
    plan = compose_split(1920, 1080, speaker, 1080, 1920, side=guest)
    game = plan.game_source
    assert game.x >= 0.23 * 1920 - 2 and game.x + game.width <= 0.875 * 1920
    assert shared_area(game, guest, 1920, 1080) == 0 and game.height == 1080


@pytest.mark.parametrize("guest", [(0.5, 0.0, 0.2, 0.2), (0.0, 0.0, 0.1, 0.1)])
def test_another_camera_is_kept_when_leaving_it_out_costs_too_much(
    guest: tuple[float, float, float, float],
) -> None:
    speaker = (0.0, 0.4, 0.23, 0.55)
    usual = compose_split(1920, 1080, speaker, 1080, 1920)
    assert compose_split(1920, 1080, speaker, 1080, 1920, side=guest) == usual


def test_an_area_too_tall_for_its_panel_is_cut_not_stretched() -> None:
    plan = compose_split(720, 1280, (0.6, 0.0, 0.4, 0.2), 1080, 1920)
    game = plan.game_source
    assert game.width / game.height == pytest.approx(1080 / plan.game_h, rel=0.03)


def test_a_camera_over_the_whole_picture_cannot_be_avoided() -> None:
    plan = compose_split(1920, 1080, (0.0, 0.0, 1.0, 1.0), 1080, 1920)
    assert inside(plan.game_source, 1920, 1080)


def test_the_camera_border_is_trimmed() -> None:
    cut = compose_split(1920, 1080, CAM, 1080, 1920).cam_source
    assert cut.x > CAM[0] * 1920 and cut.x + cut.width < (CAM[0] + CAM[2]) * 1920
    assert cut.y > CAM[1] * 1080


# ---------------------------------------------------------------------- whole picture geometry


@pytest.mark.parametrize("out", SIZES)
@pytest.mark.parametrize("source", [(1920, 1080), (640, 480), (720, 720), (720, 1280)])
def test_the_whole_picture_fits_without_stretching(
    source: tuple[int, int], out: tuple[int, int]
) -> None:
    box = compose_full(*source, *out)
    assert inside(box, *out)
    assert box.width / box.height == pytest.approx(source[0] / source[1], rel=0.01)


def test_frames_that_are_too_small_are_refused() -> None:
    with pytest.raises(ShortConfigError):
        compose_full(1, 1, 1080, 1920)
    with pytest.raises(ShortConfigError):
        compose_split(1, 1, CAM, 1080, 1920)


# ---------------------------------------------------------------------- settings


def test_default_settings_keep_their_old_identity() -> None:
    data = BASE.to_dict()
    assert not {"layout", "facecam", "caption_language"} & set(data)
    assert ShortConfig.from_dict(data) == BASE


def test_layout_and_language_are_stored_and_change_the_identity() -> None:
    split = apply_layout(BASE, "split", CAM).validate()
    english = replace(split, caption_language="english")
    assert ShortConfig.from_json(english.to_json()) == english
    hashes = {
        c.config_hash(video_sha256="a" * 64, kind="export", has_audio=True)
        for c in (BASE, split, english, apply_layout(BASE, "full"))
    }
    assert len(hashes) == 4


@pytest.mark.parametrize(
    "box",
    [
        (0.9, 0.0, 0.2, 0.2),
        (0.0, 0.9, 0.2, 0.2),
        (-0.1, 0.0, 0.2, 0.2),
        (0.0, 0.0, 0.01, 0.2),
        (float("nan"), 0.0, 0.2, 0.2),
    ],
)
def test_a_bad_face_camera_box_is_refused(box: tuple[float, float, float, float]) -> None:
    with pytest.raises(ShortConfigError):
        replace(BASE, layout="split", facecam=box).validate()


def test_bad_layout_settings_are_refused() -> None:
    with pytest.raises(ShortConfigError):
        replace(BASE, layout="stretch").validate()
    with pytest.raises(ShortConfigError):
        replace(BASE, layout="split").validate()
    with pytest.raises(ShortConfigError):
        apply_layout(BASE, "split")
    with pytest.raises(ShortConfigError):
        replace(BASE, caption_language="french").validate()
    with pytest.raises(ShortConfigError):
        ShortConfig.from_dict({**BASE.to_dict(), "facecam": [0.1, 0.2]})


def test_switching_to_split_starts_centred_and_keeps_a_chosen_position() -> None:
    old = replace(BASE, crop_position=1.0, crop_path=((0.0, 1.0), (2.0, 0.9)))
    split = apply_layout(old, "split", CAM)
    assert split.crop_position == 0.5 and split.crop_path == ()
    moved = replace(split, crop_position=0.2)
    assert apply_layout(moved, "split", CAM).crop_position == 0.2
    assert apply_layout(split, "crop").facecam is None
    assert apply_layout(split, "full").facecam is None


def test_captions_sit_under_the_seam_in_the_split_layout() -> None:
    split = apply_layout(BASE, "split", CAM)
    assert split.captions.position == SPLIT_CAPTION_POSITION
    assert apply_layout(split, "crop").captions.position == CaptionStyle().position
    clean = replace(BASE, captions=CaptionStyle.from_preset("clean"))
    returned = apply_layout(apply_layout(clean, "split", CAM), "full")
    assert returned.captions.position == CAPTION_PRESETS["clean"]["position"]
    mine = replace(BASE, captions=CaptionStyle(position=0.6))
    assert apply_layout(mine, "split", CAM).captions.position == 0.6


# ---------------------------------------------------------------------- rendering


def _args(config: ShortConfig) -> str:
    args = build_args(
        config,
        source=Path("in.mp4"),
        output=Path("out.mp4"),
        crop=compute_crop(1920, 1080),
        source_fps=60.0,
        has_audio=True,
        captions=None,
        encoder=EncodeChoice("libx264", False),
        preview=False,
    )
    return args[args.index("-filter_complex") + 1]


def test_filter_graphs_for_each_layout() -> None:
    split = _args(apply_layout(BASE, "split", CAM))  # room below the uncut game: backdrop
    assert "gblur" in split and "overlay=0:884" in split
    assert "scale=1080:884" in split and "scale=1080:780" in split
    filled = _args(apply_layout(BASE, "split", (0.5, 0.0, 0.5, 1.0)))  # no room left
    assert "vstack" in filled and "gblur" not in filled
    assert "scale=1080:768" in filled and "scale=1080:1152" in filled
    full = _args(apply_layout(BASE, "full"))
    assert "gblur" in full and "scale=1080:608" in full
    assert "split" not in _args(BASE)


def _marked_frame() -> Image.Image:
    """Black, with a green face camera top right and a red stripe in the middle."""
    frame = Image.new("RGB", (640, 360), (0, 0, 0))
    frame.paste((0, 255, 0), (500, 0, 640, 126))
    frame.paste((255, 0, 0), (300, 0, 340, 360))
    return frame


def test_split_preview_shows_the_camera_on_top_only() -> None:
    cam = (500 / 640, 0.0, 140 / 640, 0.35)
    shot = framed_still(
        _marked_frame(), compute_crop(640, 360), None, CaptionStyle(), layout="split", facecam=cam
    )
    assert shot.size == (540, 960)
    assert shot.getpixel((270, 100)) == (0, 255, 0)
    assert shot.getpixel((345, 600)) == (255, 0, 0)  # the game, uncut up to the camera
    lower = np.asarray(shot.crop((0, 442, 540, 960)), dtype=np.int16)
    assert not np.any((lower[:, :, 1] > 200) & (lower[:, :, 0] < 60))  # no green below


def test_whole_picture_preview_keeps_both_edges() -> None:
    frame = Image.new("RGB", (640, 360), (0, 0, 0))
    frame.paste((255, 0, 0), (0, 0, 64, 360))
    frame.paste((0, 0, 255), (576, 0, 640, 360))
    crop = compute_crop(640, 360)
    shot = framed_still(frame, crop, None, CaptionStyle(), layout="full")
    box = compose_full(640, 360, 540, 960)
    middle = box.y + box.height // 2
    assert shot.getpixel((5, middle)) == (255, 0, 0)
    assert shot.getpixel((534, middle)) == (0, 0, 255)
    cut = framed_still(frame, crop, None, CaptionStyle())
    assert cut.getpixel((5, 480)) == (0, 0, 0)  # the crop layout loses the edges


def test_guide_outlines_both_windows() -> None:
    plan = compose_split(640, 360, CAM, 540, 960)
    guide = split_guide(Image.new("RGB", (640, 360)), plan, 640)
    assert guide.getpixel((plan.cam_source.x + 20, plan.cam_source.y)) == (255, 212, 0)
    assert guide.getpixel((plan.game_source.x, 200)) == (0, 229, 255)


# ---------------------------------------------------------------------- finding a face camera


def corner(x: float = 0.85, y: float = 0.09, height: float = 0.11) -> FaceBox:
    return FaceBox(x, y, height * 9 / 16, height, 0.9)


def test_a_small_face_that_stays_in_a_corner_is_a_face_camera() -> None:
    readings = [[corner(0.85 + 0.002 * i)] for i in range(10)] + [[], []]
    readings[3].append(FaceBox(0.5, 0.4, 0.03, 0.06, 0.8))  # a character in the game
    found = facecam_face(readings)
    assert found is not None and found.x == pytest.approx(0.86, abs=0.02)


@pytest.mark.parametrize(
    "readings",
    [
        [[corner()]] * 3,  # too few pictures
        [[corner()]] * 5 + [[]] * 7,  # seen in under 60%
        [[corner(0.47, 0.4)]] * 12,  # in the middle
        [[FaceBox(0.75, 0.05, 0.2, 0.45, 0.9)]] * 12,  # a large face: the person is the picture
        [[corner(0.85 if i % 2 else 0.1)] for i in range(12)],  # jumps between corners
        [[]] * 12,
        [[corner(), FaceBox(0.3, 0.2, 0.25, 0.5, 0.9)]] * 12,  # someone large is also there
    ],
)
def test_other_pictures_have_no_face_camera(readings: list[list[FaceBox]]) -> None:
    assert facecam_face(readings) is None


def _gameplay(seed: int, *, border: bool) -> Image.Image:
    """Moving noise with a fixed, bordered inset at x 480..636, y 6..126 of 640x360."""
    noise = np.random.default_rng(seed).integers(0, 256, (360, 640)).astype(np.uint8)
    if border:
        noise[6:126, 480:636] = 255
        noise[9:123, 483:633] = 20
        noise[50:80, 540:575] = 140  # a still shape inside the inset must not shrink the box
    return Image.fromarray(noise)


def test_the_inset_border_is_found_around_the_face() -> None:
    face = FaceBox(540 / 640, 40 / 360, 36 / 640, 40 / 360, 0.9)
    x, y, width, height = inset_box([_gameplay(i, border=True) for i in range(8)], face)
    assert x * 640 == pytest.approx(480, abs=4) and (x + width) * 640 == pytest.approx(636, abs=4)
    assert y * 360 == pytest.approx(6, abs=4) and (y + height) * 360 == pytest.approx(126, abs=4)


def test_without_a_border_the_box_is_a_margin_around_the_face() -> None:
    face = FaceBox(0.5, 0.4, 0.05, 0.1, 0.9)
    x, y, width, height = inset_box([_gameplay(i, border=False) for i in range(8)], face)
    assert x < face.x < face.x + face.width < x + width
    assert y < face.y < face.y + face.height < y + height
    assert x >= 0 and y >= 0 and x + width <= 1 and y + height <= 1


# ---------------------------------------------------------------------- an enlarged camera


def test_the_game_window_stays_clear_of_the_enlarged_camera() -> None:
    plan = compose_split(1920, 1080, CAM, 1080, 1920, reach=REACH)
    assert shared_area(plan.game_source, REACH, 1920, 1080) == 0
    usual = compose_split(1920, 1080, CAM, 1080, 1920)
    assert plan.cam_source == usual.cam_source  # the top panel is unchanged
    assert plan.game_source.width < usual.game_source.width


def test_reach_is_stored_used_in_the_graph_and_dropped_with_the_split() -> None:
    split = apply_layout(BASE, "split", CAM, REACH).validate()
    assert ShortConfig.from_json(split.to_json()) == split
    assert _args(split) != _args(apply_layout(BASE, "split", CAM))
    assert "facecam_reach" not in apply_layout(BASE, "split", CAM).to_dict()
    assert apply_layout(split, "crop").facecam_reach is None
    with pytest.raises(ShortConfigError):
        replace(split, facecam_reach=(0.9, 0.0, 0.5, 0.5)).validate()


USUAL = corner(0.855, 0.09, 0.105)


def test_a_camera_enlarged_from_its_corner_is_noticed() -> None:
    bigger = corner(0.80, 0.115, 0.14)
    readings = [[USUAL], [bigger], [USUAL, FaceBox(0.4, 0.4, 0.1, 0.2, 0.9)], [], [bigger]]
    assert grown_faces(readings, USUAL) == [(1, bigger), (4, bigger)]


@pytest.mark.parametrize(
    "face",
    [
        corner(0.84, 0.055, 0.14),  # leaning in: bigger but no further from the corner
        corner(0.80, 0.115, 0.11),  # moved but not bigger
        corner(0.55, 0.3, 0.16),  # someone else, far from the camera
    ],
)
def test_other_faces_are_not_an_enlargement(face: FaceBox) -> None:
    assert grown_faces([[face]], USUAL) == []


def test_box_helpers() -> None:
    assert union_box(CAM, REACH) == pytest.approx((0.716, 0.006, 0.279, 0.45))
    same = margin_box(USUAL, USUAL, CAM)
    assert same == pytest.approx(CAM, abs=0.001)
    bigger = margin_box(corner(0.80, 0.115, 0.14), USUAL, CAM)
    assert bigger[0] < CAM[0] and bigger[2] > CAM[2] and bigger[0] + bigger[2] <= 1.0


# ---------------------------------------------------------------------- production


class CamShorts(FramingShorts):
    """A video that has (or has not) a face camera."""

    def __init__(
        self,
        cam: tuple[float, float, float, float] | None = CAM,
        *,
        broken: bool = False,
        config: ShortConfig | None = None,
    ) -> None:
        super().__init__()
        self.cam = cam
        self.broken = broken
        self.config = config or BASE
        self.searched = 0

    def open_project(self, video_id: int, key: str) -> Any:
        return SimpleNamespace(id=int(key[3:]), config=self.config)

    def find_facecam(self, project_id: int) -> FaceCamera | None:
        self.searched += 1
        if self.broken:
            raise OSError("no frames")
        return None if self.cam is None else FaceCamera(self.cam, REACH)


def produce(shorts: CamShorts, layout: str = "auto", language: str = "spoken") -> ShortConfig:
    service, _ = make([cand(1, 90)], shorts, [])
    options = ProductionOptions(
        max_clips=1, caption_preset="classic", layout=layout, caption_language=language
    )
    report, _ = run(service, options, url=None, video_id=7)
    assert report.succeeded == 1
    return cast(ShortConfig, shorts.saved[-1]) if shorts.saved else shorts.config


MINE = apply_layout(BASE, "split", (0.0, 0.0, 0.3, 0.3))


def test_a_video_with_a_face_camera_is_split() -> None:
    saved = produce(CamShorts())
    assert saved.layout == "split" and saved.facecam == CAM and saved.crop_position == 0.5
    assert saved.facecam_reach == REACH


def test_english_captions_are_asked_for_by_default() -> None:
    assert ProductionOptions().caption_language == "english"
    saved = produce(CamShorts(), language="english")
    assert saved.caption_language == "english" and saved.layout == "split"


def test_spoken_captions_can_be_chosen_again() -> None:
    shorts = CamShorts(config=replace(MINE, caption_language="english"))
    assert produce(shorts).caption_language == "spoken"


@pytest.mark.parametrize("layout", ["auto", "split"])
def test_without_a_face_camera_automatic_cropping_is_used(layout: str) -> None:
    saved = produce(CamShorts(None), layout)
    assert saved.layout == "crop" and saved.crop_position == 0.8


def test_a_failed_search_still_exports_a_cropped_short() -> None:
    saved = produce(CamShorts(broken=True))
    assert saved.layout == "crop" and saved.crop_position == 0.8


def test_split_is_applied_over_an_earlier_crop() -> None:
    saved = produce(CamShorts(config=replace(BASE, crop_position=1.0)), "split")
    assert saved.layout == "split" and saved.crop_position == 0.5


def test_split_keeps_the_box_the_user_already_set() -> None:
    shorts = CamShorts(config=MINE)
    assert produce(shorts, "split") == MINE and shorts.searched == 0


def test_full_is_applied_without_searching() -> None:
    shorts = CamShorts(config=MINE)
    saved = produce(shorts, "full")
    assert saved.layout == "full" and saved.facecam is None and shorts.searched == 0


@pytest.mark.parametrize(
    "config", [replace(BASE, crop_position=0.2), MINE, apply_layout(BASE, "full")]
)
def test_auto_leaves_earlier_framing_alone(config: ShortConfig) -> None:
    shorts = CamShorts(config=config)
    assert produce(shorts) == config and shorts.searched == 0


def test_crop_switches_back_and_never_searches_for_a_face_camera() -> None:
    shorts = CamShorts(config=MINE)
    saved = produce(shorts, "crop")
    assert saved.layout == "crop" and saved.facecam is None and shorts.searched == 0


def test_options_are_validated_and_old_jobs_get_the_defaults() -> None:
    old = ProductionOptions.from_payload({})
    assert (old.layout, old.caption_language) == ("auto", "english")
    assert ProductionOptions.from_payload({"layout": "split"}).layout == "split"
    with pytest.raises(ValueError, match="layout"):
        ProductionOptions(layout="wide").validate()
    with pytest.raises(ValueError, match="caption language"):
        ProductionOptions(caption_language="french").validate()
