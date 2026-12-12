"""Analytics: reach, best upload time and each video. Read only."""

from __future__ import annotations

import streamlit as st

from iftyedits.ui import chrome, theme

st.markdown(
    theme.hero("Analytics", "Your channel's own numbers from YouTube. Nothing there changes."),
    unsafe_allow_html=True,
)
tab_reach, tab_timing, tab_videos, tab_doctor, tab_experiment = st.tabs(
    ["Reach", "Best upload time", "Videos", "Zero Views Doctor", "14-day experiment"]
)
with tab_reach:
    chrome.run_view("analytics_reach")
with tab_timing:
    chrome.run_view("analytics_timing")
with tab_videos:
    chrome.run_view("analytics_videos")
with tab_doctor:
    chrome.run_view("analytics_doctor")
with tab_experiment:
    chrome.run_view("analytics_experiment")
