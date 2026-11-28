"""Shorts get build-up before the moment and room for the payoff after it."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from iftyedits.core import prompts
from iftyedits.core.clip_models import ClipCandidate
from iftyedits.core.models import StoredSegment
from iftyedits.core.moments import Limits, separate, widen
from iftyedits.core.shorts import ShortConfig
from iftyedits.services.ai_clips import SceneChooser
from iftyedits.services.production import ProductionOptions, ProductionService, scene_ranges
from tests.unit.test_ai_clips import Model, seg
from tests.unit.test_production import FakeClips, FakeShorts, cand, make, run

LIMITS = Limits(duration_s=600.0, max_length_s=90.0)


def talk(*spans: tuple[float, float]) -> list[StoredSegment]:
    return [seg(a, b, f"line at {a:g}") for a, b in spans]


def test_silence_gets_a_few_seconds_before_and_after() -> None:
    assert widen(100.0, 130.0, [], LIMITS) == (96.0, 133.0)


def test_the_build_up_never_starts_inside_a_sentence() -> None:
    start, _ = widen(100.0, 130.0, talk((93.0, 98.0)), LIMITS)
    assert start == 92.8  # the whole sentence
    start, _ = widen(100.0, 130.0, talk((80.0, 98.0)), LIMITS)
    assert start == 98.0  # too far back: begin after it


def test_the_reaction_after_the_moment_is_kept() -> None:
    lines = talk((129.0, 130.0), (130.5, 134.0), (134.8, 137.0), (150.0, 152.0))
    _, end = widen(100.0, 130.0, lines, LIMITS)
    assert end == 137.2  # the exchange goes on; the later line is another subject


def test_endless_talk_is_cut_between_sentences() -> None:
    lines = talk(*[(130.0 + i * 2, 131.5 + i * 2) for i in range(20)])
    _, end = widen(100.0, 130.0, lines, LIMITS)
    assert 133.0 <= end <= 142.0
    assert not any(s.start_s < end < s.end_s for s in lines)


def test_a_join_and_the_video_edges_are_never_crossed() -> None:
    limits = Limits(duration_s=200.0, max_length_s=90.0, joins=(150.0,))
    assert widen(1.0, 20.0, [], limits)[0] == 0.0
    assert widen(120.0, 149.0, [], limits)[1] == 150.0
    assert widen(151.0, 199.0, [], limits) == (150.0, 200.0)


def test_the_longest_length_trims_the_extras_not_the_moment() -> None:
    assert widen(100.0, 188.0, [], LIMITS) == (98.0, 188.0)
    assert widen(100.0, 190.0, [], LIMITS) == (100.0, 190.0)


def test_neighbours_do_not_run_into_each_other() -> None:
    found = separate(
        [("b", 128.0, 160.0), ("a", 96.0, 133.0)], {"a": (100.0, 130.0), "b": (131.0, 158.0)}
    )
    assert found["a"][1] <= found["b"][0]
    assert found["a"][1] >= 130.0 and found["b"][0] <= 131.0


def reply(*rows: tuple[int, int, int]) -> str:
    return json.dumps({"scenes": [{"id": i, "first": a, "last": b} for i, a, b in rows]})


LINES = talk((80.0, 84.0), (92.0, 96.0), (100.0, 110.0), (112.0, 130.0), (134.0, 140.0))


def test_the_model_chooses_the_first_and_last_line() -> None:
    model = Model(reply((1, 2, 5), (9, 1, 1)))
    found = SceneChooser(model).choose("GTA 6", [("k", 100.0, 130.0, 0.0, 600.0)], LINES)
    assert found == {"k": (92.0, 140.0)}
    system, user = model.prompts[0]
    assert system == prompts.SCENES_SYSTEM and "* line 3 (+0s)" in user


def test_a_useless_answer_is_ignored() -> None:
    for model in (Model(fail=True), Model("no"), Model(reply((1, 5, 5))), Model(reply((1, 9, 1)))):
        assert SceneChooser(model).choose("t", [("k", 100.0, 130.0, 0.0, 600.0)], LINES) == {}
    assert SceneChooser(Model()).choose("t", [], LINES) == {}


def test_ranges_use_the_model_or_fall_back_to_padding() -> None:
    chosen = [cand(1, 90)]  # 100 to 130 s
    with_model = scene_ranges(chosen, LINES, LIMITS, SceneChooser(Model(reply((1, 2, 5)))), "t")
    assert with_model["key0001"] == (90.5, 142.0)
    without = scene_ranges(chosen, LINES, LIMITS, None, "t")
    assert without["key0001"] == (96.0, 133.0)


class RangeShorts(FakeShorts):
    """A new Short whose range nobody has moved."""

    def __init__(self, start_s: float = 100.0) -> None:
        super().__init__()
        self.start_s = start_s
        self.renamed: list[tuple[int, str]] = []

    def open_project(self, video_id: int, key: str) -> Any:
        config = ShortConfig(start_s=self.start_s, end_s=130.0)
        return SimpleNamespace(
            id=int(key[3:]), config=config, title="Clip 1",
            original_start_s=100.0, original_end_s=130.0,
        )  # fmt: skip

    def rename(self, project_id: int, title: str) -> None:
        self.renamed.append((project_id, title))


@pytest.mark.parametrize(
    ("moved_to", "expected"), [(100.0, (95.0, 140.0)), (105.0, (105.0, 130.0))]
)
def test_production_renders_the_wider_range_under_the_better_title(
    moved_to: float, expected: tuple[float, float]
) -> None:
    asked: list[float] = []
    shorts = RangeShorts(moved_to)
    plain, _ = make([], shorts, [])

    def bounds(
        _video: int, chosen: list[ClipCandidate], max_length_s: float
    ) -> dict[str, tuple[float, float]]:
        asked.append(max_length_s)
        return {chosen[0].key: (95.0, 140.0)}

    service = ProductionService(
        plain.stages,
        plain.shorts,
        FakeClips([cand(1, 90)]),  # type: ignore[arg-type]
        bounds=bounds,
        titles=lambda _video: {"key0001": "GTA 6 car chase goes wrong"},
    )
    report, _ = run(service, ProductionOptions(max_clips=1), url=None, video_id=7)
    [clip] = report.clips
    # a range the owner moved is left as it is
    assert (clip.start_s, clip.end_s) == expected
    assert clip.title == "GTA 6 car chase goes wrong" and asked == [90.0]
    assert shorts.renamed == [(1, "GTA 6 car chase goes wrong")]
