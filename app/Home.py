"""Streamlit entry point. Run with ``uv run iftyedits ui``.

Everyday pages: Home, My Shorts, Upload, Schedule, Analytics, What to Clip and Settings. The other
tools stay registered but hidden until "Show all tools" is switched on, so nothing is lost. Some
of them group more than one view script (My Videos = Library + Transcripts, Clip Editor = Clips +
Short editor).
"""

from __future__ import annotations

from typing import Literal

import streamlit as st

from iftyedits.ui import chrome
from iftyedits.ui.theme import CSS, brand

st.set_page_config(page_title="IftyClips", page_icon="✂️", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)
st.session_state[chrome.EMBED_KEY] = False  # every rerun starts on a stand-alone page

with st.sidebar:
    st.markdown(brand(), unsafe_allow_html=True)
    show_all = st.toggle("Show all tools", key="nav-all-tools")
extra: Literal["visible", "hidden"] = "visible" if show_all else "hidden"

navigation = st.navigation(
    {
        "": [
            st.Page("views/home.py", title="Home", icon=":material/home:", default=True),
            st.Page("views/exports.py", title="My Shorts", icon=":material/movie:"),
            st.Page("views/upload.py", title="Upload", icon=":material/cloud_upload:"),
            st.Page("views/schedule.py", title="Schedule", icon=":material/event:"),
            st.Page("views/analytics.py", title="Analytics", icon=":material/insights:"),
            st.Page("views/research.py", title="What to Clip", icon=":material/trending_up:"),
            st.Page("views/settings.py", title="Settings", icon=":material/settings:"),
        ],
        "Tools" if show_all else " ": [
            st.Page(
                "views/overview.py",
                title="Dashboard",
                icon=":material/space_dashboard:",
                visibility=extra,
            ),
            st.Page(
                "views/import_videos.py",
                title="Import",
                icon=":material/add_circle:",
                visibility=extra,
            ),
            st.Page(
                "views/my_videos.py",
                title="My Videos",
                icon=":material/video_library:",
                visibility=extra,
            ),
            st.Page(
                "views/clip_editor.py",
                title="Clip Editor",
                icon=":material/content_cut:",
                visibility=extra,
            ),
            st.Page(
                "views/jobs.py",
                title="Processing Queue",
                icon=":material/pending_actions:",
                visibility=extra,
            ),
            st.Page(
                "views/getting_started.py",
                title="Guides & Help",
                icon=":material/help:",
                visibility=extra,
            ),
        ],
    }
)
navigation.run()
