"""Measure the audio of an exported file with FFmpeg. Read only: the file is never changed."""

from __future__ import annotations

import subprocess
from pathlib import Path

from iftyedits.core import audio_review as ar
from iftyedits.core.errors import ExternalToolError

_TIMEOUT_S = 120.0


def review_audio(
    path: Path, duration_s: float, *, has_audio: bool = True, binary: str = "ffmpeg"
) -> ar.AudioReview:
    """Measure loudness and silence of ``path``. Raises ``ExternalToolError`` if FFmpeg fails."""
    if not has_audio:
        return ar.judge("", duration_s, has_audio=False)
    filters = f"volumedetect,silencedetect=n={ar.SILENCE_FLOOR_DB}dB:d={ar.SILENCE_MIN_S}"
    try:
        proc = subprocess.run(  # noqa: S603 - argument list, no shell
            [binary, "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-af", filters,
             "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
            check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ExternalToolError(f"Could not measure the audio: {exc}") from exc
    if proc.returncode != 0:
        raise ExternalToolError("FFmpeg could not read the audio of this file.")
    return ar.judge(proc.stderr, duration_s, has_audio=True)
