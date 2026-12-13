"""FFmpeg/ffprobe adapter: probing and speech/black-frame analysis.

All calls use argument lists with explicit timeouts and never a shell.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from iftyedits.core.errors import MediaToolError

_TIMEOUT = 600


@dataclass(frozen=True, slots=True)
class MediaInfo:
    """Basic facts about a media file."""

    duration: float
    width: int | None
    height: int | None
    has_audio: bool


def _run(args: list[str], timeout: int = _TIMEOUT) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(  # noqa: S603
            args, check=True, capture_output=True, text=True, timeout=timeout
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
        raise MediaToolError(f"{args[0]} failed: {exc}") from exc


def probe(path: Path) -> MediaInfo:
    """Read duration, resolution and audio presence with ffprobe."""
    result = _run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
         str(path)]
    )  # fmt: skip
    try:
        data = json.loads(result.stdout)
        streams = data.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        return MediaInfo(
            duration=float(data["format"]["duration"]),
            width=int(video["width"]) if video else None,
            height=int(video["height"]) if video else None,
            has_audio=any(s.get("codec_type") == "audio" for s in streams),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise MediaToolError(f"Unusable ffprobe output for {path.name}") from exc


def _intervals(
    stderr: str, start_key: str, end_key: str, total: float
) -> list[tuple[float, float]]:
    """Pair start/end markers; an interval still open at EOF is closed at ``total``."""
    events = sorted(
        (float(m.group(2)), m.group(1) == start_key)
        for m in re.finditer(rf"({start_key}|{end_key}):\s*(-?[\d.]+)", stderr)
    )
    intervals: list[tuple[float, float]] = []
    open_at: float | None = None
    for time, is_start in events:
        if is_start:
            open_at = max(time, 0.0)
        elif open_at is not None:
            intervals.append((open_at, time))
            open_at = None
    if open_at is not None and total > open_at:
        intervals.append((open_at, total))
    return intervals


def detect_silences(
    path: Path, noise_db: float = -35.0, min_seconds: float = 0.5
) -> list[tuple[float, float]]:
    """Return (start, end) silent intervals, usable as speech-activity evidence."""
    result = _run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn",
         "-af", f"silencedetect=noise={noise_db}dB:d={min_seconds}", "-f", "null", "-"]
    )  # fmt: skip
    return _intervals(result.stderr, "silence_start", "silence_end", probe(path).duration)


def detect_black(path: Path, min_seconds: float = 0.5) -> list[tuple[float, float]]:
    """Return (start, end) intervals of black video frames."""
    result = _run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an",
         "-vf", f"blackdetect=d={min_seconds}", "-f", "null", "-"]
    )  # fmt: skip
    return _intervals(result.stderr, "black_start", "black_end", probe(path).duration)


def detect_freeze(path: Path, min_seconds: float = 1.0) -> list[tuple[float, float]]:
    """Return (start, end) intervals where the picture does not change."""
    result = _run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an",
         "-vf", f"freezedetect=n=-60dB:d={min_seconds}", "-f", "null", "-"]
    )  # fmt: skip
    return _intervals(result.stderr, "freeze_start", "freeze_end", probe(path).duration)


def run_ffmpeg(args: list[str], timeout: int = 1800) -> None:
    """Run ffmpeg with the given arguments (without the binary name)."""
    _run(["ffmpeg", "-hide_banner", "-loglevel", "error", *args], timeout=timeout)


def detect_scenes(path: Path, threshold: float = 0.4) -> list[float]:
    """Return timestamps of scene changes using FFmpeg's scene score."""
    result = _run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an",
         "-vf", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"]
    )  # fmt: skip
    return [float(m) for m in re.findall(r"pts_time:\s*([\d.]+)", result.stderr)]


def extract_audio(source: Path, output: Path) -> Path:
    """Write a 16 kHz mono WAV of ``source`` (the input format diarization models expect)."""
    run_ffmpeg(["-y", "-i", str(source), "-vn", "-ac", "1", "-ar", "16000", str(output)])
    return output
