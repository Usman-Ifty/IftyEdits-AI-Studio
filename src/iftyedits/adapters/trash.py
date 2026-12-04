"""Moving files to the Trash, so a deletion can be taken back.

Files are moved into one dated folder per deletion inside the Trash, keeping their place below
the data directory, which makes them easy to find and put back. Nothing is erased here.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from iftyedits.core.errors import DeletionError

logger = logging.getLogger(__name__)


class TrashMove:
    """One deletion: the moves made so far, which can all be undone."""

    def __init__(self, trash_dir: Path, base: Path) -> None:
        self.base = base.resolve()
        self.folder = trash_dir / f"IftyClips {datetime.now():%Y-%m-%d %H.%M.%S.%f}"
        self._done: list[tuple[Path, Path]] = []

    def move(self, paths: Sequence[Path]) -> None:
        """Move each file or folder, which must lie below the data directory."""
        for path in paths:
            try:
                target = self.folder / path.resolve().relative_to(self.base)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(path, target)
            except (OSError, ValueError) as exc:
                raise DeletionError(f"Could not move {path.name} to the Trash: {exc}") from exc
            self._done.append((path, target))

    def undo(self) -> None:
        """Put everything back where it was. Anything that cannot be stays in the Trash."""
        while self._done:
            source, target = self._done.pop()
            try:
                source.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(target, source)
            except OSError as exc:
                logger.error("Could not restore %s from the Trash: %s", source.name, exc)
