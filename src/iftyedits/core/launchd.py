"""A macOS launchd job description that keeps ``iftyedits worker`` running without the app.

This only builds the property list. Nothing here starts, loads or checks launchd: whether the
agent really starts at login and restarts after a crash must be confirmed on the Mac itself.
"""

from __future__ import annotations

import plistlib
import re
from pathlib import Path

LABEL = "com.iftyedits.worker"
# launchd starts jobs with a bare PATH (/usr/bin:/bin:...), which hides Homebrew's ffmpeg.
PATH = "/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
_SAFE_LABEL = re.compile(r"^[A-Za-z0-9._-]+$")


def plist_bytes(
    *, python: Path, home: Path, log_dir: Path | None = None, label: str = LABEL
) -> bytes:
    """The launchd property list for the worker (runs at login, restarts if it stops)."""
    if not _SAFE_LABEL.fullmatch(label):
        raise ValueError(f"unsafe launchd label: {label!r}")
    logs = log_dir or home / "data" / "logs"
    spec: dict[str, object] = {
        "Label": label,
        "ProgramArguments": [str(python), "-m", "iftyedits.cli", "worker"],
        "WorkingDirectory": str(home),
        "EnvironmentVariables": {"IFTYEDITS_HOME": str(home), "PATH": PATH},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "StandardOutPath": str(logs / "worker.out.log"),
        "StandardErrorPath": str(logs / "worker.err.log"),
    }
    return plistlib.dumps(spec)


def agent_path(label: str = LABEL, user_home: Path | None = None) -> Path:
    """Where a per-user launch agent is stored on macOS."""
    return (user_home or Path.home()) / "Library" / "LaunchAgents" / f"{label}.plist"
