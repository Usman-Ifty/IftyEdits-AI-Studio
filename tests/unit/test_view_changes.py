"""Stretches of a Short shown differently: validation, storage and the render graph."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from iftyedits.adapters.short_render import EncodeChoice, build_args
from iftyedits.core.errors import ShortConfigError
from iftyedits.core.shorts import (
    LAYOUT_FULL,
    LAYOUT_SPLIT,
    MAX_VIEW_CHANGES,
    ShortConfig,
    ViewChange,
    apply_layout,
    compute_crop,
    view_at,
    visible_changes,
)

CAM = (0.7, 0.0, 0.3, 0.35)


def _config(*changes: ViewChange) -> ShortConfig:
    return ShortConfig(start_s=100, end_s=130, view_changes=changes).validate()


def _graph(config: ShortConfig, source: tuple[int, int] = (1920, 1080)) -> str:
    args = build_args(
        config,
        source=Path("in.mp4"),
        output=Path("out.mp4"),
        crop=compute_crop(*source, config.crop_position),
        source_fps=30,
        has_audio=False,
        captions=None,
        encoder=EncodeChoice("libx264", False),
        preview=False,
    )
    return args[args.index("-filter_complex") + 1]


def test_changes_are_sorted_rounded_and_clamped() -> None:
    config = _config(ViewChange(120.00049, 125, LAYOUT_FULL), ViewChange(105, 110, position=7.0))
    assert [(c.start_s, c.end_s) for c in config.view_changes] == [(105, 110), (120.0, 125)]
    assert config.view_changes[0].position == 1.0


def test_changes_may_touch() -> None:
    assert len(_config(ViewChange(105, 110), ViewChange(110, 115)).view_changes) == 2


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ([ViewChange(105, 112), ViewChange(110, 115)], "overlap: 5.0s to 12.0s and 10.0s"),
        ([ViewChange(110, 110.2)], "from 10.0s to 10.2s"),
        ([ViewChange(110, 105)], "must end"),
        ([ViewChange(-1, 5)], "before the video"),
        ([ViewChange(105, 110, LAYOUT_SPLIT)], "Unknown view"),
        ([ViewChange(105, float("nan"))], "numbers"),
        ([ViewChange(105, 110, position=float("inf"))], "numbers"),
        ([ViewChange(i, i + 1) for i in range(MAX_VIEW_CHANGES + 1)], "at most"),
    ],
)
def test_bad_changes_are_refused_with_the_time_in_the_short(
    changes: list[ViewChange], message: str
) -> None:
    with pytest.raises(ShortConfigError, match=message):
        _config(*changes)


def test_changes_are_stored_and_old_settings_keep_their_hash() -> None:
    plain = ShortConfig(start_s=100, end_s=130).validate()
    assert "view_changes" not in plain.to_dict()
    changed = _config(ViewChange(105, 110, position=0.9), ViewChange(120, 125, LAYOUT_FULL))
    assert ShortConfig.from_json(changed.to_json()) == changed
    hashes = {
        c.config_hash(video_sha256="a", kind="export", has_audio=True) for c in (plain, changed)
    }
    assert len(hashes) == 2


def test_unreadable_stored_changes_are_reported() -> None:
    data = ShortConfig(start_s=0, end_s=10).to_dict()
    data["view_changes"] = [{"start_s": 1}]
    with pytest.raises(ShortConfigError, match="unreadable"):
        ShortConfig.from_dict(data)


def test_only_the_part_inside_the_clip_counts() -> None:
    config = _config(ViewChange(10, 20), ViewChange(90, 104), ViewChange(128, 200, LAYOUT_FULL))
    assert [(a, b) for a, b, _ in visible_changes(config)] == [(0, 4), (28, 30)]
    assert len(config.view_changes) == 3  # kept for when the clip covers it again


def test_the_change_in_effect_at_a_moment() -> None:
    first, last = ViewChange(105, 110, position=0.1), ViewChange(125, 130, LAYOUT_FULL)
    config = _config(first, last)
    assert view_at(config, 4.9) is None
    assert view_at(config, 5.0) == first
    assert view_at(config, 10.0) is None
    assert view_at(config, 30.0) == last  # the very end of the clip


def test_moving_the_start_keeps_a_change_on_the_same_moment() -> None:
    config = replace(_config(ViewChange(105, 110)), start_s=103).validate()
    assert [(a, b) for a, b, _ in visible_changes(config)] == [(2, 7)]


def test_without_changes_the_graph_is_unchanged() -> None:
    plain = _graph(_config())
    assert "split" not in plain and "enable" not in plain
    assert _graph(_config(ViewChange(10, 20))) == plain  # outside the clip


def test_each_place_gets_its_stretch_of_the_graph() -> None:
    graph = _graph(_config(ViewChange(105, 110, position=0.0), ViewChange(120, 125, position=1.0)))
    right = compute_crop(1920, 1080, 1.0).x
    assert "[0:v:0]split=2[src0][src1]" in graph
    assert f"x='if(lt(t,10.000),0,{right})'" in graph
    assert "enable='gte(t,5.000)*lt(t,10.000)+gte(t,20.000)*lt(t,25.000)'" in graph
    assert "[mix0]format=yuv420p[v]" in graph


@pytest.mark.parametrize("layout", ["crop", "split", "full"])
def test_every_usual_view_takes_both_kinds_of_change_without_label_clashes(layout: str) -> None:
    changes = (ViewChange(105, 110, position=0.2), ViewChange(120, 125, LAYOUT_FULL))
    base = ShortConfig(start_s=100, end_s=130, view_changes=changes)
    config = apply_layout(base, layout, CAM if layout == LAYOUT_SPLIT else None).validate()
    assert config.view_changes == changes
    graph = _graph(config)
    chains = graph.split(";")
    made = [label for chain in chains for label in _outputs(chain)]
    assert len(made) == len(set(made)), made
    assert ("[whole]" in graph) == (layout != LAYOUT_FULL)


def _outputs(chain: str) -> list[str]:
    """Labels a filter chain ends with."""
    found: list[str] = []
    while chain.endswith("]"):
        start = chain.rindex("[")
        found.append(chain[start:])
        chain = chain[:start]
    return found
