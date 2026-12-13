"""Background job lifecycle and cancellation."""

from __future__ import annotations

import threading
from collections.abc import Callable

from iftyedits.core.errors import PipelineCancelledError
from iftyedits.services.pipeline.jobs import JobManager, JobState


def test_job_runs_to_completion_with_progress() -> None:
    manager = JobManager()

    def work(progress: Callable[[str, float], None], cancelled: Callable[[], bool]) -> None:
        progress("transcribe", 0.5)

    assert manager.start("a", work)
    job = manager.get("a")
    assert job is not None
    job.join(5)
    status = job.status()
    assert status.state is JobState.DONE and status.fraction == 1.0 and status.stage == "transcribe"


def test_cancel_stops_at_checkpoint_and_allows_restart() -> None:
    manager = JobManager()
    entered, release = threading.Event(), threading.Event()

    def work(progress: Callable[[str, float], None], cancelled: Callable[[], bool]) -> None:
        entered.set()
        release.wait(5)
        if cancelled():
            raise PipelineCancelledError("stop")

    assert manager.start("a", work)
    assert not manager.start("a", work)  # one running job per name
    assert entered.wait(5)
    job = manager.get("a")
    assert job is not None
    job.cancel()
    assert job.status().cancel_requested and job.status().state is JobState.RUNNING
    release.set()
    job.join(5)
    assert job.status().state is JobState.CANCELLED
    assert manager.start("a", lambda p, c: None)  # resumable: can be started again


def test_failure_is_reported_not_raised() -> None:
    manager = JobManager()

    def work(progress: Callable[[str, float], None], cancelled: Callable[[], bool]) -> None:
        raise OSError("disk full")

    manager.start("a", work)
    job = manager.get("a")
    assert job is not None
    job.join(5)
    status = job.status()
    assert status.state is JobState.FAILED and status.error == "OSError: disk full"
