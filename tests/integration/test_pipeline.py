"""End-to-end pipeline on synthetic media with a fake transcriber."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from iftyedits.adapters.diarization import Turn
from iftyedits.config import Settings
from iftyedits.core.errors import PipelineCancelledError
from iftyedits.core.transcript import Word
from iftyedits.services.clipping.boundaries import DurationTarget
from iftyedits.services.pipeline.runner import analyze_video, render_candidate
from iftyedits.storage.db import Database

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed"),
]


class FakeTranscriber:
    def __init__(self) -> None:
        self.calls = 0

    def transcribe(self, path: Path, cancelled: Callable[[], bool] | None = None) -> list[Word]:
        self.calls += 1
        toks = ("Why do people quit early? Because they never learn. " * 8).split()
        return [Word(t, 0.4 * i, 0.4 * i + 0.3) for i, t in enumerate(toks)]


@pytest.fixture
def source(tmp_path: Path) -> Path:
    out = tmp_path / "talk.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=30:r=10",
         "-f", "lavfi", "-i", "sine=f=220:d=30", "-pix_fmt", "yuv420p", str(out)],
        check=True,
    )  # fmt: skip
    return out


def test_analyze_then_render_with_review_edit(
    settings: Settings, source: Path, tmp_path: Path
) -> None:
    db = Database(settings.db_path)
    fake = FakeTranscriber()
    stages: list[str] = []
    result = analyze_video(
        settings, db, source, fake, target=DurationTarget(8, 14), limit=3,
        progress=lambda stage, _f: stages.append(stage),
    )  # fmt: skip
    assert result.candidate_ids and fake.calls == 1
    assert stages[0] == "import" and stages[-1] == "done"
    assert result.original.parent.is_relative_to(settings.originals_dir)

    again = analyze_video(settings, db, source, fake, target=DurationTarget(8, 14), limit=3)
    assert again.transcript_cached and fake.calls == 1

    cid = result.candidate_ids[0]
    row = db.get_candidate(cid)
    db.update_bounds(cid, row["start"], min(row["end"], row["start"] + 9))
    path, report = render_candidate(settings, db, cid, "podcast", DurationTarget(3, 14))
    assert path.is_file() and path.is_relative_to(settings.derived_dir)
    assert not report.failures
    assert not report.passed  # framing is still unverified
    stored = db.list_renders(cid)[0]
    assert stored["passed"] == 0 and "framing" in stored["report_json"]


def test_cancellation_stops_before_transcription(settings: Settings, source: Path) -> None:
    db = Database(settings.db_path)
    fake = FakeTranscriber()
    with pytest.raises(PipelineCancelledError):
        analyze_video(settings, db, source, fake, cancelled=lambda: True)
    assert fake.calls == 0


class SlowTranscriber(FakeTranscriber):
    """Checks the cancel callback mid-transcription like the real adapter does."""

    def transcribe(self, path: Path, cancelled: Callable[[], bool] | None = None) -> list[Word]:
        self.calls += 1
        for _ in range(3):
            if cancelled is not None and cancelled():
                raise PipelineCancelledError("Cancelled during transcription")
        return super().transcribe(path, cancelled)


def test_cancel_mid_transcription_then_resume(settings: Settings, source: Path) -> None:
    db = Database(settings.db_path)
    state = {"cancel": False}
    stage_seen: list[str] = []

    def progress(stage: str, _f: float) -> None:
        stage_seen.append(stage)
        if stage == "transcribe":
            state["cancel"] = True  # user presses Cancel while transcription starts

    slow = SlowTranscriber()
    with pytest.raises(PipelineCancelledError):
        analyze_video(
            settings, db, source, slow, progress=progress, cancelled=lambda: state["cancel"]
        )
    assert db.list_videos()  # the import survived the cancel
    assert db.list_candidates(db.list_videos()[0]["id"], "default") == []  # nothing half-saved
    original = Path(db.list_videos()[0]["original_path"])
    assert original.is_file()

    state["cancel"] = False
    result = analyze_video(settings, db, source, slow, target=DurationTarget(8, 14), limit=2)
    assert result.candidate_ids and result.video_id == db.list_videos()[0]["id"]


class TwoSpeakers:
    def diarize(self, wav: Path) -> list[Turn]:
        assert wav.is_file() and wav.is_relative_to(Path(wav.anchor))
        return [Turn(0.0, 6.0, "S1"), Turn(6.0, 60.0, "S2")]


def test_diarization_labels_are_persisted_and_cached(settings: Settings, source: Path) -> None:
    from iftyedits.services.pipeline.runner import load_transcript

    db = Database(settings.db_path)
    result = analyze_video(settings, db, source, FakeTranscriber(), diarizer=TwoSpeakers())
    sha = Path(db.list_videos()[0]["original_path"]).stem
    words = load_transcript(settings, sha)
    assert {w.speaker for w in words if w.end <= 6.0} == {"S1"}
    assert {w.speaker for w in words if w.start >= 6.0} == {"S2"}
    assert result.candidate_ids is not None
