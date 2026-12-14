"""Streamlit entry point. Run with ``uv run iftyedits ui``.

Sections: Today, Discover, Create, Publish, Insights and Settings. Some pages group more than one
view script (My Videos = Library + Transcripts, Clip Editor = Clips + Short editor).
"""

from __future__ import annotations

import streamlit as st

from iftyedits.ui import chrome
from iftyedits.ui.theme import CSS, brand

st.set_page_config(page_title="IftyClips", page_icon="✂️", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)
st.session_state[chrome.EMBED_KEY] = False  # every rerun starts on a stand-alone page

with st.sidebar:
    st.markdown(brand(), unsafe_allow_html=True)

navigation = st.navigation(
    {
        "Today": [
            st.Page("views/home.py", title="Today", icon=":material/home:", default=True),
            st.Page("views/daily.py", title="Daily Queue", icon=":material/today:"),
        ],
        "Discover": [
            st.Page("views/research.py", title="Discover", icon=":material/travel_explore:"),
        ],
        "Create": [
            st.Page("views/import_videos.py", title="Import", icon=":material/add_circle:"),
            st.Page("views/my_videos.py", title="My Videos", icon=":material/video_library:"),
            st.Page("views/clip_editor.py", title="Clip Editor", icon=":material/content_cut:"),
            st.Page("views/exports.py", title="My Shorts", icon=":material/movie:"),
            st.Page("views/jobs.py", title="Processing Queue", icon=":material/pending_actions:"),
        ],
        "Publish": [
            st.Page("views/upload.py", title="Upload", icon=":material/cloud_upload:"),
            st.Page("views/schedule.py", title="Schedule", icon=":material/event:"),
        ],
        "Insights": [
            st.Page("views/analytics.py", title="Analytics", icon=":material/insights:"),
            st.Page("views/overview.py", title="Dashboard", icon=":material/space_dashboard:"),
        ],
        "Settings": [
            st.Page("views/settings.py", title="Settings", icon=":material/settings:"),
            st.Page("views/getting_started.py", title="Guides & Help", icon=":material/help:"),
        ],
    },
    expanded=True,
)
navigation.run()
