"""English caption files and the local translator's model check."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from iftyedits.config import Settings
from iftyedits.core.errors import LlmUnavailableError, TranscriptionError
from iftyedits.core.models import TranscriptSegment
from iftyedits.core.shorts import ShortConfig
from iftyedits.services.ai_clips import SubtitleWriter
from iftyedits.services.shorts import ShortService
from iftyedits.services.translation import (
    ENGLISH_POSITION_BASE,
    LocalTranslator,
    load_translation,
    save_translation,
    translation_name,
)


def test_segments_are_stored_in_video_time_and_kept_inside_the_clip(tmp_path: Path) -> None:
    target = tmp_path / "t.json"
    found = [
        TranscriptSegment(0.0, 1.5, " Hello  there "),
        TranscriptSegment(2.0, 2.0, "empty span"),
        TranscriptSegment(3.0, 4.0, "   "),
        TranscriptSegment(8.0, 40.0, "Past the end"),
    ]
    save_translation(target, found, 100.0, 110.0)
    loaded = load_translation(target)
    assert loaded is not None
    assert [(s.start_s, s.end_s, s.text) for s in loaded] == [
        (100.0, 101.5, "Hello there"),
        (108.0, 110.0, "Past the end"),
    ]
    assert loaded[0].position == ENGLISH_POSITION_BASE + 100_000
    assert [p.name for p in tmp_path.iterdir()] == ["t.json"]


@pytest.mark.parametrize("content", [None, "not json", '[{"text": "no times"}]', "5"])
def test_an_unreadable_file_counts_as_missing(tmp_path: Path, content: str | None) -> None:
    target = tmp_path / "t.json"
    if content is not None:
        target.write_text(content, encoding="utf-8")
    assert load_translation(target) is None


def test_name_depends_on_video_range_and_model() -> None:
    names = {
        translation_name("a" * 64, 1, 2, "small"),
        translation_name("b" * 64, 1, 2, "small"),
        translation_name("a" * 64, 1, 3, "small"),
        translation_name("a" * 64, 1, 2, "medium"),
    }
    assert len(names) == 4


def test_a_missing_model_gives_the_download_command(settings: Settings, tmp_path: Path) -> None:
    with pytest.raises(TranscriptionError, match="models download small"):
        LocalTranslator(settings).translate(tmp_path / "a.wav", "hi")


class _Writer:
    def __init__(self, fail: bool) -> None:
        self.fail = fail

    def write(self, *_: object) -> list[TranscriptSegment]:
        if self.fail:
            raise LlmUnavailableError("offline")
        return [TranscriptSegment(0.0, 1.0, "Written by the model")]


class _Local:
    def __init__(self) -> None:
        self.calls = 0

    def translate(
        self, audio: Path, language: str | None, *, cancel: object = None
    ) -> list[TranscriptSegment]:
        self.calls += 1
        return [TranscriptSegment(0.0, 1.0, "Translated here")]


@pytest.mark.parametrize(
    ("fail", "expected", "local_calls", "cached_empty", "speech"),
    [
        (False, "Written by the model", 0, False, True),
        (True, "Translated here", 1, False, True),
        (False, "Written by the model", 0, True, True),  # an empty file was a failed answer
        (False, None, 0, True, False),  # nothing is said: the empty file is right
    ],
)
def test_ai_subtitles_are_used_and_fall_back_to_this_mac(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail: bool,
    expected: str | None,
    local_calls: int,
    cached_empty: bool,
    speech: bool,
) -> None:
    local = _Local()
    target = tmp_path / "english.json"
    service = ShortService.__new__(ShortService)
    service.settings = settings
    service.translator = local
    service.subtitles = cast(SubtitleWriter, _Writer(fail))
    video = SimpleNamespace(original_filename="v.mp4")
    stream = SimpleNamespace(codec_type="audio")
    service.videos = cast(Any, SimpleNamespace(streams=lambda _: [stream]))
    service.transcripts = cast(
        Any, SimpleNamespace(current=lambda _: SimpleNamespace(language="hi"))
    )
    monkeypatch.setattr(service, "translation_path", lambda *_: target)
    monkeypatch.setattr(service, "segments", lambda *_: [])
    monkeypatch.setattr(service, "_video", lambda _: video)
    monkeypatch.setattr(service, "original_path", lambda _: tmp_path / "v.mp4")
    monkeypatch.setattr(service, "_safe", lambda path: path)
    fake = SimpleNamespace(run=lambda *a, **k: None)
    monkeypatch.setattr(service, "transcoder", lambda: fake, raising=False)
    config = ShortConfig(start_s=0.0, end_s=5.0, caption_language="english")
    if cached_empty:
        target.write_text("[]", encoding="utf-8")
        monkeypatch.setattr(service, "segments", lambda *_: ["spoken line"] if speech else [])
    service.make_translation(1, config, tmp_path / "work")
    loaded = load_translation(target)
    assert loaded is not None
    assert [s.text for s in loaded] == ([expected] if expected else [])
    assert local.calls == local_calls
