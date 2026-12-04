"""Where the thumbnail pictures of a Short are kept. The file names are chosen by the studio."""

from __future__ import annotations

import re
from pathlib import Path

from iftyedits.config import Settings

THUMBNAIL_DIR = "thumbnails"
_NAME = re.compile(r"^(design|gemini|own)-[0-9a-f]{12}\.jpg$")


def thumbnail_folder(settings: Settings, project_id: int) -> Path:
    """Where a Short's thumbnails are kept."""
    return settings.derived_dir / THUMBNAIL_DIR / f"p{int(project_id)}"


def thumbnail_path(settings: Settings, project_id: int, name: str) -> Path | None:
    """The file of a named thumbnail, or None when the name is not one or the file is gone."""
    if not _NAME.match(name):
        return None
    path = thumbnail_folder(settings, project_id) / name
    return path if path.is_file() and not path.is_symlink() else None
