"""Export requires manual approval and never overwrites."""

from __future__ import annotations

from pathlib import Path

import pytest

from iftyedits.config import Settings
from iftyedits.core.clips import ClipCandidate, ClipScore
from iftyedits.services.pipeline.export import NotApprovedError, export_candidate
from iftyedits.storage.db import Database


def test_export_gate(settings: Settings, tmp_path: Path) -> None:
    db = Database(settings.db_path)
    vid = db.add_video("h", "t", 1.0)
    (cid,) = db.save_candidates(vid, "c", [ClipCandidate(0, 5, "x", ClipScore({}, {}, 0.5))])
    with pytest.raises(NotApprovedError):
        export_candidate(settings, db, cid)  # pending
    db.set_feedback(cid, "accepted")
    with pytest.raises(NotApprovedError):
        export_candidate(settings, db, cid)  # no render
    clip = settings.derived_dir / "clip.mp4"
    clip.write_bytes(b"data")
    db.add_render(cid, "default", clip, True, {})
    out = export_candidate(settings, db, cid)
    assert out.parent == settings.exports_dir.resolve() and out.read_bytes() == b"data"
    with pytest.raises(FileExistsError):
        export_candidate(settings, db, cid)
