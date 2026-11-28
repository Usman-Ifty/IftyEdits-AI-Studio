"""AI clip ranking, AI subtitles, channel-aware upload text and the Claude request. No paid
calls: models are fakes."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from iftyedits.adapters.claude import FALLBACK_BETA, AnthropicModel
from iftyedits.config import Settings
from iftyedits.core import prompts
from iftyedits.core import youtube as yt
from iftyedits.core.clip_models import ClipDecision
from iftyedits.core.errors import LlmError, LlmFormatError, LlmUnavailableError
from iftyedits.core.models import StoredSegment
from iftyedits.services.ai_clips import (
    ClipRanker,
    SubtitleWriter,
    load_picks,
    parse_lines,
    parse_picks,
)
from iftyedits.services.production import ProductionOptions, ProductionService, select_candidates
from tests.unit.test_ai_providers import Reply, Stub, message, serve  # noqa: F401
from tests.unit.test_production import FakeClips, FakeShorts, cand, make, run
from tests.unit.test_youtube import details


class Model:
    name = "fake"

    def __init__(self, *replies: str, fail: bool = False) -> None:
        self.replies = list(replies)
        self.fail = fail
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, *, max_tokens: int = 2048) -> str:
        self.prompts.append((system, user))
        if self.fail:
            raise LlmUnavailableError("offline")
        return self.replies.pop(0)


def seg(start: float, end: float, text: str) -> StoredSegment:
    return StoredSegment(1, 1, int(start), start, end, text, None, None)


def picks(*rows: tuple[int, int, str]) -> str:
    return json.dumps(
        {"picks": [{"id": i, "score": s, "title": t, "reason": "why"} for i, s, t in rows]}
    )


def test_ranking_is_validated_stored_and_read_back(settings: Settings) -> None:
    model = Model(picks((2, 140, "Second <b>"), (1, 30, "First"), (9, 99, "no such clip")))
    found = ClipRanker(settings, model).rank(
        "a" * 64, "Stream", [cand(1, 80), cand(2, 70)], [seg(100, 110, "hello there")]
    )
    assert {k: p.score for k, p in found.items()} == {"key0001": 30, "key0002": 100}
    assert load_picks(settings, "a" * 64) == found
    system, user = model.prompts[0]
    assert system == prompts.PICKS_SYSTEM
    assert "hello there" in user and settings.channel_profile in user


@pytest.mark.parametrize("model", [Model(fail=True), Model("no json"), Model('{"picks": []}')])
def test_a_failed_ranking_changes_nothing(settings: Settings, model: Model) -> None:
    assert ClipRanker(settings, model).rank("b" * 64, "S", [cand(1, 80)], []) == {}
    assert load_picks(settings, "b" * 64) == {}


def test_nothing_to_rank_asks_nothing(settings: Settings) -> None:
    model = Model()
    assert ClipRanker(settings, model).rank("c" * 64, "S", [], []) == {}
    assert model.prompts == []


def test_bad_pick_rows_are_dropped() -> None:
    reply = json.dumps(
        {"picks": ["x", {"id": "1"}, {"id": 1, "score": True}, {"id": 1, "score": -5}]}
    )
    assert parse_picks(reply, ["k"])["k"].score == 0
    with pytest.raises(LlmFormatError):
        parse_picks('{"picks": 3}', ["k"])


def lines(*texts: str) -> str:
    return json.dumps({"lines": [{"id": i, "english": t} for i, t in enumerate(texts, 1)]})


def test_subtitles_keep_the_timing_of_the_speech() -> None:
    model = Model(lines("What should I do?", ""))
    found = SubtitleWriter(model).write(
        [seg(100.5, 102, "kya karun"), seg(103, 104, "umm")], "hi", "Stream", 101.0
    )
    assert [(s.start_s, s.end_s, s.text) for s in found] == [(0.0, 1.0, "What should I do?")]
    assert "<<<CLIP TRANSCRIPT" in model.prompts[0][1]


def test_a_missing_subtitle_line_is_an_error() -> None:
    with pytest.raises(LlmFormatError, match="1 subtitle"):
        parse_lines(lines("one"), 2)


def test_ai_scores_order_the_selection_and_set_the_minimum() -> None:
    found = [cand(1, 90), cand(2, 80), cand(3, 20), cand(4, 70, ClipDecision.FAVORITE)]
    picked = select_candidates(
        found, ProductionOptions(max_clips=4), {"key0001": 10, "key0002": 60, "key0003": 95}
    )
    assert [c.rank for c in picked] == [4, 3, 2]


def test_production_skips_joined_moments_ranks_and_writes_upload_text() -> None:
    written: list[int] = []

    def describe(project_id: int) -> None:
        written.append(project_id)
        raise RuntimeError("writing the text must not fail the export")

    plain, shorts = make([], FakeShorts(), [])
    service = ProductionService(
        plain.stages,
        plain.shorts,
        FakeClips([cand(1, 90), cand(2, 80), cand(3, 70)]),  # type: ignore[arg-type]
        rank=lambda _video, found: {c.key: c.rank * 30 for c in found},
        joins=lambda _video: [115.0],  # inside the first suggestion (100 to 130 s)
        describe=describe,
    )
    report, _ = run(service, ProductionOptions(max_clips=2), url=None, video_id=7)
    assert shorts.rendered == ["key0003", "key0002"]
    assert report.succeeded == 2 and written == [3, 2]


def test_upload_prompt_names_the_channel_and_language() -> None:
    text = prompts.metadata_prompt(
        ["titles"], transcript="x", duration_s=10, source_title="s", source_channel="c",
        topic_hint="", channel="Gaming Shorts", language="English",
    )  # fmt: skip
    assert "Gaming Shorts" in text and "in English" in text


def test_a_default_category_keeps_old_approvals_valid() -> None:
    plain = details()
    assert "category_id" not in plain.to_dict()
    gaming = details(category_id="20")
    assert gaming.fingerprint() != plain.fingerprint()
    body: Any = yt.video_resource(gaming)
    assert body["snippet"]["categoryId"] == "20"
    assert yt.validate(details(category_id="999"))
    assert yt.category_id_for("gaming") == "20" and yt.category_id_for("") == ""


def test_first_party_requests_ask_for_a_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[bytes, dict[str, str]]] = []

    def post(self: AnthropicModel, payload: bytes, headers: dict[str, str]) -> bytes:
        sent.append((payload, headers))
        return message("ok")

    monkeypatch.setattr(AnthropicModel, "_post", post)
    AnthropicModel("https://api.anthropic.com", "claude-opus-5-5", "k", 5).complete("s", "u")
    AnthropicModel("http://127.0.0.1:1", "claude-opus-5-5", "k", 5).complete("s", "u")
    first, second = (json.loads(p) for p, _ in sent)
    assert first["fallbacks"] == "default" and sent[0][1]["anthropic-beta"] == FALLBACK_BETA
    assert "fallbacks" not in second and "anthropic-beta" not in sent[1][1]


def test_a_refusal_is_reported(serve: Callable[[list[Reply]], Stub]) -> None:  # noqa: F811
    stub = serve([(200, message("", stop="refusal"), {})])
    with pytest.raises(LlmError, match="declined"):
        AnthropicModel(stub.url, "claude-opus-5-5", "k", 5).complete("s", "u")


def test_claude_opus_is_the_default_model(tmp_path: Path) -> None:
    loaded = Settings.from_env({}, base_dir=tmp_path)
    assert loaded.claude_model == "claude-opus-5-5" and loaded.ai_max_output_tokens == 16000
