"""Joined Shorts: several stretches of one video played as one."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from iftyedits.core.errors import ShortConfigError
from iftyedits.core.moments import joined_order
from iftyedits.core.shorts import MAX_JOINED, AudioSettings, ShortConfig
from iftyedits.services.production import ProductionOptions
from tests.unit.test_production import FakeShorts, cand, make, run


def part(start: float, length: float = 20.0, **kw: Any) -> ShortConfig:
    return ShortConfig(start_s=start, end_s=start + length, **kw)


def test_a_joined_config_knows_its_parts_and_length() -> None:
    config = replace(part(10), then=(part(100, 15), part(50, 5))).validate(600)
    assert [(p.start_s, p.end_s) for p in config.pieces] == [(10, 30), (100, 115), (50, 55)]
    assert config.duration_s == 20 and config.total_s == 40
    assert all(not p.then for p in config.pieces)


def test_a_joined_config_survives_storage() -> None:
    config = replace(part(10), then=(part(100),)).validate(600)
    assert ShortConfig.from_json(config.to_json()) == config


def test_an_ordinary_short_is_stored_as_before() -> None:
    assert "then" not in part(10).validate(600).to_dict()


def test_the_parts_change_the_render_identity() -> None:
    plain = part(10).validate(600)
    joined = replace(plain, then=(part(100),)).validate(600)
    args: dict[str, Any] = {"video_sha256": "a" * 64, "kind": "export", "has_audio": True}
    assert plain.config_hash(**args) != joined.config_hash(**args)


@pytest.mark.parametrize(
    "then",
    [
        (part(100, 170),),  # together over three minutes
        tuple(part(100 + 30 * n, 5) for n in range(MAX_JOINED)),  # too many
        (part(590, 30),),  # past the end of the video
        (replace(part(100), then=(part(200),)),),  # nested
        (part(100, audio=AudioSettings(keep=False)),),  # sound differs
    ],
)
def test_joins_that_cannot_work_are_refused(then: tuple[ShortConfig, ...]) -> None:
    with pytest.raises(ShortConfigError):
        replace(part(10), then=then).validate(600)


def test_the_best_plays_first_and_the_rest_in_time_order() -> None:
    parts = [(1, 60.0, 0.0, 30.0), (2, 70.0, 100.0, 130.0), (3, 95.0, 200.0, 230.0)]
    assert joined_order(parts, 120.0, 4) == [3, 1, 2]


def test_joining_respects_length_count_and_overlap() -> None:
    parts = [(1, 90.0, 0.0, 60.0), (2, 80.0, 30.0, 90.0), (3, 70.0, 100.0, 170.0),
             (4, 60.0, 200.0, 230.0), (5, 50.0, 300.0, 320.0)]  # fmt: skip
    assert joined_order(parts, 120.0, 2) == [1, 4]
    assert joined_order(parts, 120.0, 4) == [1, 4, 5]


def test_one_moment_is_not_a_join() -> None:
    assert joined_order([(1, 90.0, 0.0, 30.0)], 120.0, 4) == []
    assert joined_order([], 120.0, 4) == []


def test_join_choice_is_kept_with_the_job() -> None:
    options = ProductionOptions(join_best=True, min_ai_score=70)
    assert ProductionOptions.from_payload(options.as_payload()) == options


def test_a_run_with_one_finished_short_says_why_nothing_was_joined() -> None:
    service, _ = make([cand(1, 90)], FakeShorts(), [])
    report, _ = run(service, ProductionOptions(join_best=True), url=None, video_id=7)
    assert report.succeeded == 1 and "No joined Short" in report.note
