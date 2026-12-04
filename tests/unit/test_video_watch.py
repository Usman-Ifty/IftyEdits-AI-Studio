# ruff: noqa: F811
"""Gemini watching a Short. The model is a local stub; nothing here shows real Gemini behaviour."""

from __future__ import annotations

import base64
import json
import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from pydantic import SecretStr

from iftyedits.adapters.gemini_video import MAX_VIDEO_BYTES, GeminiVideoModel
from iftyedits.config import Settings
from iftyedits.core.errors import (
    LlmError,
    LlmFormatError,
    LlmQuotaError,
    LlmUnavailableError,
    PublishError,
)
from iftyedits.pipeline.jobs import JobQueue
from iftyedits.services.publishing import PublishingService
from iftyedits.services.video_watch import (
    VideoWatchService,
    api_key,
    build_video_model,
    model_names,
    video_bitrate,
)
from iftyedits.storage.shorts import ShortProject
from tests.unit.test_ai_providers import Reply, Stub, serve  # noqa: F401
from tests.unit.test_phase69_validation import export, project, video  # noqa: F401
from tests.unit.test_quick_upload import exported  # noqa: F401

KEY = "video-key-not-real"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"
SEEN = {
    "titles": [{"style": "curiosity", "text": "He drops the sink"}],
    "recommended_index": 0,
    "description": "A sink falls.",
    "summary": "A man carries a sink and drops it.",
    "hashtags": ["#sink"],
    "tags": ["sink"],
}


def _answer(text: str) -> bytes:
    return json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode()


def test_the_request_carries_the_video_and_the_key_in_a_header(
    serve: Callable[[list[Reply]], Stub],
) -> None:
    stub = serve([(200, _answer("hello"), {})])
    model = GeminiVideoModel(stub.url, ["watcher"], KEY, 5)
    assert model.watch("what happens?", b"movie") == "hello"
    headers, body = stub.seen[0]
    assert headers["x-goog-api-key"] == KEY
    parts = body["contents"][0]["parts"]  # type: ignore[index]
    assert base64.b64decode(parts[0]["inline_data"]["data"]) == b"movie"
    assert parts[0]["inline_data"]["mime_type"] == "video/mp4"
    assert parts[1] == {"text": "what happens?"}
    assert KEY not in json.dumps(body)


def test_the_next_model_is_asked_when_one_is_missing(
    serve: Callable[[list[Reply]], Stub],
) -> None:
    stub = serve([(404, b"{}", {}), (200, _answer("ok"), {})])
    model = GeminiVideoModel(stub.url, ["gone", "next"], KEY, 5)
    assert model.watch("p", b"m") == "ok"
    assert model.answered_by == "next"


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ((403, b"{}", {}), LlmUnavailableError),
        ((429, b'{"error":{"message":"limit: 0"}}', {}), LlmQuotaError),
        ((200, b"{}", {}), LlmFormatError),
        ((200, _answer("  "), {}), LlmFormatError),
    ],
)
def test_bad_replies_are_clear_and_never_hold_the_key(
    serve: Callable[[list[Reply]], Stub], reply: Reply, error: type[LlmError]
) -> None:
    stub = serve([reply])
    with pytest.raises(error) as caught:
        GeminiVideoModel(stub.url, ["m"], KEY, 5).watch("p", b"m")
    assert KEY not in str(caught.value)


def test_a_too_large_video_and_a_plain_http_address_are_refused() -> None:
    with pytest.raises(LlmUnavailableError):
        GeminiVideoModel("http://example.com", ["m"], KEY, 5)
    model = GeminiVideoModel("https://example.com", ["m"], KEY, 5)
    with pytest.raises(LlmError, match="too large"):
        model.watch("p", b"x" * (MAX_VIDEO_BYTES + 1))


def test_the_copy_of_the_longest_clip_fits_the_request() -> None:
    for seconds in (15, 60, 180, 600):
        assert (video_bitrate(seconds) + 64_000) * seconds / 8 < MAX_VIDEO_BYTES


def test_the_text_key_is_used_only_when_it_is_geminis(settings: Settings) -> None:
    local = settings.model_copy(update={"llm_api_key": SecretStr("k"), "llm_model": "a"})
    assert api_key(local) == "" and build_video_model(local) is None
    gemini = local.model_copy(update={"llm_base_url": GEMINI, "llm_fallback_models": "b, a"})
    assert api_key(gemini) == "k" and model_names(gemini) == ("a", "b")
    own = gemini.model_copy(update={"video_api_key": SecretStr("v"), "video_models": "c"})
    assert api_key(own) == "v" and model_names(own) == ("c",)


class Watcher:
    answered_by = "watcher"

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.sent: list[tuple[str, bytes]] = []

    def watch(self, prompt: str, video_mp4: bytes) -> str:
        self.sent.append((prompt, video_mp4))
        return self.reply


class Copier:
    """Stands in for FFmpeg: writes the target it is asked for."""

    def run(self, args: Sequence[str], **_: object) -> None:
        Path(args[-1]).write_bytes(b"small copy")


def _service(settings: Settings, conn: sqlite3.Connection, model: Watcher) -> VideoWatchService:
    publishing = PublishingService(settings, conn, None)
    return VideoWatchService(publishing, model, Copier)  # type: ignore[arg-type]


def test_watching_saves_what_was_seen_and_removes_the_copy(
    settings: Settings, db_conn: sqlite3.Connection, exported: ShortProject
) -> None:
    model = Watcher(json.dumps(SEEN))
    service = _service(settings, db_conn, model)
    assert service.watch(exported.id) == SEEN["summary"]
    prompt, sent = model.sent[0]
    assert sent == b"small copy" and "Watch the picture" in prompt
    stored = service.publishing.metadata(exported.id)
    assert stored is not None and stored.model == "watched:watcher"
    assert stored.metadata.selected_title == "He drops the sink"
    assert list((settings.derived_dir / "watch").iterdir()) == []


def test_a_title_the_owner_typed_is_kept(
    settings: Settings, db_conn: sqlite3.Connection, exported: ShortProject
) -> None:
    service = _service(settings, db_conn, Watcher(json.dumps(SEEN)))
    service.publishing.edit_metadata(exported.id, selected_title="My own title")
    service.watch(exported.id)
    stored = service.publishing.metadata(exported.id)
    assert stored is not None and stored.metadata.selected_title == "My own title"


def test_without_a_key_nothing_is_sent(
    settings: Settings, db_conn: sqlite3.Connection, exported: ShortProject
) -> None:
    publishing = PublishingService(settings, db_conn, None)
    with pytest.raises(PublishError, match="Gemini API key"):
        VideoWatchService(publishing, None, Copier).watch(exported.id)  # type: ignore[arg-type]


def test_a_short_is_queued_once(db_conn: sqlite3.Connection) -> None:
    queue = JobQueue(db_conn)
    first, created = queue.enqueue_watch(7)
    again, second = queue.enqueue_watch(7)
    assert created and not second and first == again
    latest = queue.latest_watch(7)
    assert latest is not None and latest.id == first and queue.latest_watch(8) is None
