"""Edit a small, safe set of settings in the project's ``.env`` file.

Only the names listed in ``EDITABLE`` can be written, every change is validated by the same
``Settings`` model the app uses, the file is replaced atomically and keeps its other lines and
comments. Secrets (API keys, tokens) are never accepted here. Changes apply the next time the
app and worker start.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from iftyedits.config import Settings
from iftyedits.core import clock
from iftyedits.core.errors import IftyEditsError

PREFIX = "IFTYEDITS_"


class SettingsEditError(IftyEditsError):
    """A requested change is not allowed or not valid."""


@dataclass(frozen=True, slots=True)
class Field:
    """One editable setting."""

    name: str
    label: str
    kind: str
    """``float``, ``int``, ``bool`` or ``text``."""
    help: str


EDITABLE: dict[str, Field] = {
    f.name: f
    for f in (
        Field("clip_min_s", "Shortest clip (s)", "float", "Clips shorter than this are skipped."),
        Field("clip_target_s", "Target clip length (s)", "float", "The length clips aim for."),
        Field("clip_max_s", "Longest clip (s)", "float", "Clips longer than this are trimmed."),
        Field("clip_max_candidates", "Most suggestions per video", "int", "1 to 200."),
        Field("clip_use_audio", "Use loudness to find moments", "bool", "Needs prepared audio."),
        Field("clip_use_scenes", "Use scene changes", "bool", "Helps place clean cuts."),
        Field(
            "timezone",
            "Time zone (decides when the daily queue's day starts)",
            "text",
            "A name like Asia/Karachi or Europe/London. Default UTC.",
        ),
        Field("youtube_daily_upload_limit", "Uploads per day limit", "int", "0 means no limit."),
        Field(
            "youtube_private_only",
            "Private-only uploads (test safety)",
            "bool",
            "Refuses any upload that is not Private or that has a publish time.",
        ),
    )
}


def _env_path(base_dir: Path) -> Path:
    return base_dir / ".env"


def read_env(base_dir: Path) -> dict[str, str]:
    """Active ``KEY=VALUE`` lines of the ``.env`` file (comments and blanks ignored)."""
    path = _env_path(base_dir)
    if not path.is_file():
        return {}
    found: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, _, value = text.partition("=")
        found[key.strip()] = value.strip().strip("\"'")
    return found


def _render(value: object) -> str:
    return (
        ("true" if value else "false")
        if isinstance(value, bool)
        else f"{value:g}"
        if isinstance(value, float)
        else str(value)
    )


def validate(base_dir: Path, changes: Mapping[str, object]) -> Settings:
    """The settings that would result. Raises ``SettingsEditError`` listing every problem."""
    unknown = sorted(set(changes) - set(EDITABLE))
    if unknown:
        raise SettingsEditError(f"These settings cannot be edited here: {', '.join(unknown)}.")
    zone_name = changes.get("timezone")
    if isinstance(zone_name, str) and (bad := clock.timezone_problem(zone_name)):
        raise SettingsEditError(f"Not saved. {bad}")
    environ = {k: v for k, v in read_env(base_dir).items() if k.startswith(PREFIX)}
    for name, value in changes.items():
        environ[f"{PREFIX}{name}".upper()] = _render(value)
    try:
        return Settings.from_env(environ, base_dir)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        raise SettingsEditError(f"Not saved. {problems}") from exc


def save(base_dir: Path, changes: Mapping[str, object], *, allow_public: bool = False) -> Settings:
    """Validate, then write ``changes`` to ``.env``. Returns the validated settings.

    Turning ``youtube_private_only`` off needs ``allow_public=True``, which only a person who
    confirmed it on the page passes; it is never switched off any other way.
    """
    if changes.get("youtube_private_only") is False and not allow_public:
        raise SettingsEditError(
            "Turning private-only off needs your explicit confirmation on the Settings page."
        )
    result = validate(base_dir, changes)
    path = _env_path(base_dir)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    remaining = {f"{PREFIX}{n}".upper(): _render(v) for n, v in changes.items()}
    out: list[str] = []
    for line in lines:
        key = (
            line.split("=", 1)[0].strip()
            if "=" in line and not line.lstrip().startswith("#")
            else ""
        )
        if key in remaining:
            out.append(f"{key}={remaining.pop(key)}")
        else:
            out.append(line)
    out.extend(f"{key}={value}" for key, value in remaining.items())
    mode = path.stat().st_mode & 0o777 if path.is_file() else 0o600
    fd, tmp = tempfile.mkstemp(dir=base_dir, prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(out) + "\n")
        Path(tmp).chmod(mode)
        Path(tmp).replace(path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return result
