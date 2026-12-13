"""Export of approved clips. Publishing to YouTube is never done here."""

from __future__ import annotations

from pathlib import Path

from iftyedits.config import Settings
from iftyedits.core.errors import IftyEditsError
from iftyedits.storage.db import Database
from iftyedits.storage.originals import assert_safe_output_path


class NotApprovedError(IftyEditsError):
    """A clip was exported without manual approval or without a render."""


def export_candidate(settings: Settings, db: Database, candidate_id: int) -> Path:
    """Copy the latest render of an *accepted* candidate into the exports directory.

    Never overwrites an existing export.
    """
    candidate = db.get_candidate(candidate_id)
    if candidate["status"] != "accepted":
        raise NotApprovedError("Clip must be accepted before export")
    renders = db.list_renders(candidate_id)
    if not renders:
        raise NotApprovedError("Clip has not been rendered")
    latest = Path(renders[0]["path"])
    if not latest.is_file():
        raise NotApprovedError("Rendered file is missing; render the clip again")
    target = assert_safe_output_path(
        settings.exports_dir / latest.name,
        originals_root=settings.originals_dir,
        allowed_roots=settings.output_roots,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    with latest.open("rb") as src, target.open("xb") as dst:
        dst.write(src.read())
    return target
