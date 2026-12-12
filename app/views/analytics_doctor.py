"""Zero Views Doctor: ranked reasons Shorts may not be getting views. Read only."""

from __future__ import annotations

from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import doctor
from iftyedits.services.analytics import build_analytics_service
from iftyedits.storage.db import open_database
from iftyedits.storage.youtube import YouTubeRepository

settings = Settings.from_env()

with closing(open_database(settings.db_path)) as conn:
    stored = build_analytics_service(settings, conn).channel_report(settings.youtube_channel_id)
    uploads = [
        {"video_id": r.youtube_video_id, "verification": r.verification}
        for r in YouTubeRepository(conn).recent_uploaded()
    ]

report = stored[1] if stored else None
if stored:
    st.caption(f"Based on the channel numbers read from YouTube at {stored[0]}.")
findings = doctor.diagnose(report, uploads)
st.write(
    "Each finding says how sure it is. **Confirmed** rests on YouTube's own data, **likely** on "
    "a rule over its numbers, **unverified** needs you to look in YouTube Studio. "
    "Nothing here calls a video shadowbanned."
)
tones = {doctor.HIGH: st.error, doctor.MEDIUM: st.warning, doctor.LOW: st.info}
for item in findings:
    with st.container(border=True):
        tones[item.severity](f"**{item.title}** · {item.category}")
        st.write(item.evidence)
        st.markdown(f"**Confidence:** {item.confidence} · **Severity:** {item.severity}")
        st.markdown(f"**What to do:** {item.fix}")
        if item.needs_human:
            st.caption("A person has to check this in YouTube Studio.")
