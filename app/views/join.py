"""Join: several finished Shorts of one video played one after another as one Short."""

from __future__ import annotations

from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core.errors import IftyEditsError
from iftyedits.core.shorts import MAX_CLIP_S, MAX_JOINED
from iftyedits.services.shorts import build_short_service
from iftyedits.storage.db import open_database
from iftyedits.storage.shorts import KIND_EXPORT, ShortProject, ShortRepository
from iftyedits.storage.videos import VideoRepository
from iftyedits.ui import notify

settings = Settings.from_env()
st.caption(
    "Pick Shorts of one video in the order they should play. Each keeps its framing and "
    f"captions. Up to {MAX_JOINED} parts and {MAX_CLIP_S:.0f} seconds. The first part is the "
    "hook, so put the strongest one first."
)

with closing(open_database(settings.db_path)) as conn:
    shorts = ShortRepository(conn)
    videos = VideoRepository(conn)
    found: dict[str, list[ShortProject]] = {}
    for project in shorts.list_projects():
        done = any(r.status == "succeeded" for r in shorts.list_renders(project.id, KIND_EXPORT))
        video = videos.get(project.video_id)
        if done and video is not None and not project.config.then:
            found.setdefault(f"#{video.id}  {video.original_filename}", []).append(project)

usable = {name: projects for name, projects in found.items() if len(projects) >= 2}
if not usable:
    st.info("Joining needs at least two finished Shorts of the same video.")
else:
    name = st.selectbox("Video", list(usable), key="join-video")
    labels = {f"#{p.id}  {p.title} ({p.config.duration_s:.0f} s)": p for p in usable[name]}
    picked = st.multiselect(
        "Shorts, in playing order",
        list(labels),
        key=f"join-parts-{name}",
        max_selections=MAX_JOINED,
    )
    total = sum(labels[label].config.duration_s for label in picked)
    st.caption(f"Together: {total:.0f} of {MAX_CLIP_S:.0f} seconds.")
    title = st.text_input("Title (optional)", key="join-title", max_chars=100)
    if st.button(
        "Join into one Short",
        type="primary",
        icon=":material/merge:",
        disabled=len(picked) < 2 or total > MAX_CLIP_S,
    ):
        try:
            with closing(open_database(settings.db_path)) as conn:
                service = build_short_service(settings, conn)
                joined = service.join([labels[label].id for label in picked], title)
                request = service.request_render(joined.id, KIND_EXPORT)
            if request.created:
                notify.success(
                    "Joining started. See Processing Queue; the new Short then appears in Upload."
                )
            else:
                notify.info(request.reason)
        except IftyEditsError as exc:
            notify.error(exc)
