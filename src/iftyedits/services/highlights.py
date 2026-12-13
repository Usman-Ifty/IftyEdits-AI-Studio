"""Remembers which parts of a long video a stored original was joined from.

Kept as a small file under the derived folder, named by the original's hash. Clip selection
uses it so that no Short runs across two unrelated parts.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from iftyedits.config import Settings
from iftyedits.core.highlights import Curve, Part
from iftyedits.storage.originals import assert_safe_output_path

HIGHLIGHTS_DIR = "highlights"


def parts_path(settings: Settings, sha256: str) -> Path:
    """Where the part list of an original is kept."""
    return settings.derived_dir / HIGHLIGHTS_DIR / f"{sha256[:16]}.json"


def save_parts(
    settings: Settings,
    sha256: str,
    source_url: str,
    parts: Sequence[Part],
    heat: Curve = (),
) -> None:
    """Write the part list, and how replayed each stretch of the file is, atomically."""
    target = assert_safe_output_path(
        parts_path(settings, sha256),
        originals_root=settings.originals_dir,
        allowed_roots=[settings.derived_dir],
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.name}.partial")
    data = {
        "source": source_url,
        "parts": [asdict(p) for p in parts],
        "heat": [list(row) for row in heat],
    }
    partial.write_text(json.dumps(data, indent=1), encoding="utf-8")
    partial.replace(target)


def load_parts(settings: Settings, sha256: str) -> list[Part]:
    """The parts of an original, or an empty list for an ordinary video."""
    try:
        data = json.loads(parts_path(settings, sha256).read_text(encoding="utf-8"))
        return [Part(**{k: float(v) for k, v in row.items()}) for row in data["parts"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def load_heat(settings: Settings, sha256: str) -> list[tuple[float, float, float]]:
    """The "most replayed" rows of a stored original in file time; empty when unknown."""
    try:
        data = json.loads(parts_path(settings, sha256).read_text(encoding="utf-8"))
        return [(float(a), float(b), float(v)) for a, b, v in data["heat"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def joins(settings: Settings, sha256: str) -> list[float]:
    """Times, in the stored file, where one part ends and the next begins."""
    return [part.start_s for part in load_parts(settings, sha256)[1:]]
