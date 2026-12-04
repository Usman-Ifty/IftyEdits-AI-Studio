"""The small copy sent to the watching model, made with real FFmpeg from generated media."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from iftyedits.adapters.ffmpeg import FFmpeg
from iftyedits.adapters.gemini_video import MAX_VIDEO_BYTES
from iftyedits.config import Settings
from iftyedits.services.publishing import PublishingService
from iftyedits.services.video_watch import VideoWatchService
from tests.integration.conftest import run_ffmpeg

pytestmark = pytest.mark.ffmpeg


@pytest.mark.parametrize("audio", [True, False])
def test_the_small_copy_is_a_small_playable_mp4(
    ffmpeg: str, tmp_path: Path, settings: Settings, db_conn: sqlite3.Connection, audio: bool
) -> None:
    source = tmp_path / "short.mp4"
    sound = ["-f", "lavfi", "-i", "sine=duration=3"] if audio else []
    run_ffmpeg(
        ffmpeg,
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=1080x1920:rate=30:duration=3",
        *sound,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        str(source),
    )
    before = source.read_bytes()
    service = VideoWatchService(
        PublishingService(settings, db_conn, None), None, lambda: FFmpeg(ffmpeg)
    )

    copy = service.small_copy(source, 3.0, None)

    assert copy[4:8] == b"ftyp" and 0 < len(copy) < MAX_VIDEO_BYTES
    assert len(copy) < len(before)
    assert source.read_bytes() == before
    out = tmp_path / "copy.mp4"
    out.write_bytes(copy)
    run_ffmpeg(ffmpeg, "-i", str(out), "-f", "null", "-")
    assert list((settings.derived_dir / "watch").iterdir()) == []
