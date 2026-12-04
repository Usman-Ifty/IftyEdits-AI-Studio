"""The "let Gemini watch this clip" control, shared by the Upload and Schedule pages."""

from __future__ import annotations

from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core.models import JobStatus
from iftyedits.pipeline.jobs import JobQueue
from iftyedits.services.video_watch import NOT_SET_UP, build_video_model, build_video_watch_service
from iftyedits.storage.db import open_database
from iftyedits.storage.publishing import PublishRepository
from iftyedits.ui.formatting import escape_markdown

SENDS = (
    "Sends a small copy of this clip to Google. On a free Gemini key, Google may use it to "
    "improve its products and people there may review it."
)
RUNNING = (JobStatus.QUEUED, JobStatus.RUNNING)


def version(settings: Settings, project_id: int) -> str:
    """Changes whenever Gemini writes new text. Put it in the keys of the boxes that show the
    text: a browser keeps what a box with an unchanged key already holds."""
    with closing(open_database(settings.db_path)) as conn:
        stored = PublishRepository(conn).get_metadata(project_id)
    return stored.updated_at if stored and stored.model.startswith("watched:") else ""


def available(settings: Settings) -> bool:
    """True when a watching model is set up."""
    return build_video_model(settings) is not None


def queue(settings: Settings, project_id: int) -> None:
    """Ask the worker to let Gemini watch a Short."""
    with closing(open_database(settings.db_path)) as conn:
        JobQueue(conn).enqueue_watch(project_id)


def control(settings: Settings, project_id: int, prefix: str) -> None:
    """The button, its progress and what Gemini saw."""
    with closing(open_database(settings.db_path)) as conn:
        service = build_video_watch_service(settings, conn)
        job = JobQueue(conn).latest_watch(project_id)
        stored = service.publishing.metadata(project_id)
        available = service.available
    busy = job is not None and job.status in RUNNING
    st.button(
        "Let Gemini watch this clip and write everything",
        key=f"{prefix}-watch-{project_id}",
        icon=":material/visibility:",
        disabled=busy or not available,
        on_click=queue,
        args=(settings, project_id),
    )
    st.caption(SENDS if available else NOT_SET_UP)
    if busy:
        _wait(settings, project_id)
    elif job is not None and job.status == JobStatus.FAILED:
        st.error(f"Gemini could not watch this clip. {escape_markdown(job.error or '')}")
    if stored and stored.model.startswith("watched:") and stored.metadata.summary:
        st.info(f"**What Gemini saw:** {escape_markdown(stored.metadata.summary)}")


def _wait(settings: Settings, project_id: int) -> None:
    @st.fragment(run_every=2)
    def block() -> None:
        with closing(open_database(settings.db_path)) as conn:
            job = JobQueue(conn).latest_watch(project_id)
        if job is None or job.status not in RUNNING:
            st.rerun(scope="app")
        st.progress(job.progress, text=job.message or "Waiting for the background worker")

    block()
