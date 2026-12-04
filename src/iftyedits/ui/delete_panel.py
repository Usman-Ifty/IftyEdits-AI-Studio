"""The confirmation shown before anything is moved to the Trash."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection
from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core.errors import IftyEditsError
from iftyedits.services.deletion import DeletionService
from iftyedits.storage.db import open_database
from iftyedits.ui import notify
from iftyedits.ui.formatting import escape_markdown, human_size

DONE_KEY = "delete-done"
SHOWN_NAMES = 6


def _counted(videos: int, shorts: int) -> str:
    """ "1 video and 2 Shorts", leaving out whichever there is none of."""
    parts = [
        f"{n} {word}{'' if n == 1 else 's'}"
        for n, word in ((videos, "video"), (shorts, "Short"))
        if n
    ]
    return " and ".join(parts)


@st.dialog("Move to Trash?")
def confirm_delete(
    settings: Settings, video_ids: Collection[int] = (), project_ids: Collection[int] = ()
) -> None:
    """Show what will go and move it only after the box is ticked and the button pressed."""
    with closing(open_database(settings.db_path)) as conn:
        plan = DeletionService(settings, conn).plan(video_ids, project_ids)
    if plan.busy:
        names = ", ".join(escape_markdown(n) for n in plan.busy[:SHOWN_NAMES])
        st.warning(
            f"Still being worked on, so kept: {names}. Cancel the run on Processing Queue or "
            "wait for it to finish."
        )
    if plan.empty:
        st.write("There is nothing to delete.")
        return
    for name in plan.names[:SHOWN_NAMES]:
        st.markdown(f"- {escape_markdown(name)}")
    if len(plan.names) > SHOWN_NAMES:
        st.caption(f"and {len(plan.names) - SHOWN_NAMES} more")
    counted = _counted(len(plan.video_ids), len(plan.project_ids))
    st.write(f"**{counted}**, {human_size(plan.size_bytes)} of files.")
    st.caption(
        "The files go to the Trash, where you can recover them; space is freed when you empty "
        "it. Records in the studio (transcripts, upload text, history) are removed and do not "
        "come back with the files. Files in your own folders are not touched."
    )
    if plan.on_youtube:
        st.warning(f"{plan.on_youtube} upload(s) stay on YouTube. Remove them in YouTube Studio.")
    sure = st.checkbox("Yes, delete these", key="delete-sure")
    if st.button(
        "Move to Trash",
        type="primary",
        icon=":material/delete:",
        disabled=not sure,
        width="stretch",
    ):
        try:
            with closing(open_database(settings.db_path)) as conn:
                done = DeletionService(settings, conn).delete(plan.video_ids, plan.project_ids)
        except (IftyEditsError, OSError, sqlite3.Error) as exc:
            notify.error(f"Nothing was deleted. {exc}")
            return
        counted = _counted(len(done.video_ids), len(done.project_ids))
        st.session_state[DONE_KEY] = f"Moved {counted or 'nothing'} to the Trash."
        st.session_state.pop("delete-sure", None)
        st.rerun()


def show_done() -> None:
    """Tell the owner what the last deletion did."""
    message = st.session_state.pop(DONE_KEY, None)
    if message:
        notify.success(message, icon=":material/delete:")


def delete_manager(settings: Settings) -> None:
    """Choose whole videos (by link) or single Shorts: some of them, or all."""
    show_done()
    with closing(open_database(settings.db_path)) as conn:
        library = DeletionService(settings, conn).library()
    if not library:
        return
    with st.expander("Delete videos or Shorts", icon=":material/delete:"):
        kind = st.radio(
            "What to delete",
            ["Videos with all their Shorts", "Single Shorts"],
            horizontal=True,
            key="delete-kind",
        )
        whole = kind == "Videos with all their Shorts"
        if whole:
            labels = {
                v.video_id: f"{v.name} ({len(v.shorts)} Shorts) · {v.link or 'file from this Mac'}"
                for v in library
            }
        else:
            labels = {s.project_id: f"{s.title} · {v.name}" for v in library for s in v.shorts}
        if not labels:
            st.caption("There are no Shorts yet.")
            return
        every = st.checkbox(f"Select all {len(labels)}", key=f"delete-all-{whole}")
        if every:
            picked = list(labels)
        else:
            picked = st.multiselect(
                "Search by name or link",
                list(labels),
                format_func=lambda i: labels.get(i, str(i)),
                key=f"delete-pick-{whole}",
                placeholder="Choose one or more",
            )
        if st.button("Delete selected", disabled=not picked, key="delete-selected"):
            if whole:
                confirm_delete(settings, video_ids=picked)
            else:
                confirm_delete(settings, project_ids=picked)
