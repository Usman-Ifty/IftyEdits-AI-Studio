"""Background jobs with progress and cooperative cancellation for the dashboard.

Work runs in a daemon thread and receives ``progress`` and ``cancelled`` callbacks that map onto
the pipeline's own checkpoints. A cancelled job leaves whatever the pipeline already persisted
(vault import, cached transcript); candidates are written only on completion, so a cancelled
run never leaves half-saved results and can simply be started again to resume.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from iftyedits.core.errors import PipelineCancelledError

logger = logging.getLogger(__name__)

Work = Callable[[Callable[[str, float], None], Callable[[], bool]], None]


class JobState(StrEnum):
    """Lifecycle of a job."""

    RUNNING = "running"
    DONE = "done"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class JobStatus:
    """Snapshot of a job for display."""

    state: JobState
    stage: str
    fraction: float
    error: str | None
    cancel_requested: bool


class Job:
    """One unit of background work."""

    def __init__(self, work: Work) -> None:
        self._work = work
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._state = JobState.RUNNING
        self._stage = "starting"
        self._fraction = 0.0
        self._error: str | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        """Start the worker thread."""
        self._thread.start()

    def cancel(self) -> None:
        """Ask the work to stop at its next checkpoint."""
        self._cancel.set()

    def join(self, timeout: float | None = None) -> None:
        """Wait for the worker to finish (used by tests and shutdown)."""
        self._thread.join(timeout)

    def status(self) -> JobStatus:
        """Current state, stage and progress."""
        with self._lock:
            return JobStatus(
                self._state, self._stage, self._fraction, self._error, self._cancel.is_set()
            )

    def _progress(self, stage: str, fraction: float) -> None:
        with self._lock:
            self._stage, self._fraction = stage, fraction

    def _run(self) -> None:
        try:
            self._work(self._progress, self._cancel.is_set)
            outcome, error = JobState.DONE, None
        except PipelineCancelledError:
            outcome, error = JobState.CANCELLED, None
        except Exception as exc:
            logger.exception("Background job failed")
            outcome, error = JobState.FAILED, f"{type(exc).__name__}: {exc}"
        with self._lock:
            self._state, self._error = outcome, error
            if outcome is JobState.DONE:
                self._fraction = 1.0


class JobManager:
    """Keeps the latest job per name and refuses to start a second while one is running."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(self, name: str, work: Work) -> bool:
        """Start ``work`` unless a job with this name is still running; return whether started."""
        with self._lock:
            current = self._jobs.get(name)
            if current is not None and current.status().state is JobState.RUNNING:
                return False
            job = Job(work)
            self._jobs[name] = job
        job.start()
        return True

    def get(self, name: str) -> Job | None:
        """The latest job with this name, if any."""
        with self._lock:
            return self._jobs.get(name)


MANAGER = JobManager()
