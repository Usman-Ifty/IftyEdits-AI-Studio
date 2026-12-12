"""Editable settings: whitelist, validation, atomic write, private-only protection."""

from __future__ import annotations

from pathlib import Path

import pytest

from iftyedits.services import settings_editor as ed


def test_saves_valid_changes_and_keeps_comments_and_other_lines(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# my notes\nIFTYEDITS_CLIP_MIN_S=10\nOTHER=1\n", encoding="utf-8")
    result = ed.save(tmp_path, {"clip_min_s": 20.0, "clip_max_candidates": 50})
    assert result.clip_min_s == 20.0 and result.clip_max_candidates == 50
    text = env.read_text(encoding="utf-8")
    assert "# my notes" in text and "OTHER=1" in text
    assert "IFTYEDITS_CLIP_MIN_S=20" in text and "IFTYEDITS_CLIP_MAX_CANDIDATES=50" in text
    assert text.count("IFTYEDITS_CLIP_MIN_S") == 1
    assert ed.read_env(tmp_path)["IFTYEDITS_CLIP_MIN_S"] == "20"


def test_creates_the_file_private(tmp_path: Path) -> None:
    ed.save(tmp_path, {"clip_use_audio": False})
    assert (tmp_path / ".env").stat().st_mode & 0o777 == 0o600
    assert "IFTYEDITS_CLIP_USE_AUDIO=false" in (tmp_path / ".env").read_text(encoding="utf-8")


def test_invalid_values_are_refused_and_nothing_is_written(tmp_path: Path) -> None:
    with pytest.raises(ed.SettingsEditError, match="Not saved"):
        ed.save(tmp_path, {"clip_max_candidates": 5000})
    with pytest.raises(ed.SettingsEditError, match="clip durations"):
        ed.save(tmp_path, {"clip_min_s": 50.0, "clip_target_s": 20.0})
    assert not (tmp_path / ".env").exists()


def test_only_listed_settings_can_be_written_and_never_secrets(tmp_path: Path) -> None:
    for name in ("anthropic_api_key", "data_dir", "youtube_channel_id"):
        with pytest.raises(ed.SettingsEditError, match="cannot be edited"):
            ed.save(tmp_path, {name: "x"})
    assert not (tmp_path / ".env").exists()


def test_private_only_can_be_turned_on_but_not_off_without_confirmation(tmp_path: Path) -> None:
    assert ed.save(tmp_path, {"youtube_private_only": True}).youtube_private_only is True
    with pytest.raises(ed.SettingsEditError, match="explicit confirmation"):
        ed.save(tmp_path, {"youtube_private_only": False})
    assert ed.read_env(tmp_path)["IFTYEDITS_YOUTUBE_PRIVATE_ONLY"] == "true"
    off = ed.save(tmp_path, {"youtube_private_only": False}, allow_public=True)
    assert off.youtube_private_only is False
