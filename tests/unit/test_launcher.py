"""The double-click launcher: valid shell, executable, and it only runs the normal command."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parents[2] / "IftyClips.command"


def test_the_launcher_can_be_double_clicked() -> None:
    assert os.access(LAUNCHER, os.X_OK)
    assert LAUNCHER.read_text().startswith("#!/bin/bash\n")


def test_the_launcher_is_valid_shell() -> None:
    bash = shutil.which("bash")
    assert bash is not None
    subprocess.run([bash, "-n", str(LAUNCHER)], check=True, timeout=30)


def test_the_launcher_starts_the_app_the_normal_way() -> None:
    text = LAUNCHER.read_text()
    assert 'uv run iftyedits ui --port "$PORT"' in text
    assert "--start-worker" not in text  # a running studio is never given a second worker
    assert "http://127.0.0.1:" in text and "--address" not in text  # local only
