"""Best time: what the channel's own uploads say about when to upload."""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import reach as rc
from iftyedits.services.analytics import build_analytics_service
from iftyedits.storage.db import open_database
from iftyedits.ui import reach as show

settings = Settings.from_env()

with closing(open_database(settings.db_path)) as conn:
    stored = build_analytics_service(settings, conn).channel_report(settings.youtube_channel_id)

if stored is None:
    st.info("Press **Refresh from YouTube** on the Reach tab first.")
else:
    fetched, report = stored
    now = datetime.now().astimezone()
    zone = now.tzinfo or UTC
    st.caption(f"{show.fetched_line(fetched, report)} Times are your computer's ({now:%Z}).")
    timing = rc.upload_timing(report.uploads, zone)
    if timing.best_hours:
        st.success(f"**Best so far: upload between {timing.best_hours}.** {timing.advice}")
    else:
        st.info(timing.advice)
    if timing.best_weekday:
        st.write(f"Best weekday so far: **{timing.best_weekday}**.")
    for title, slots in (("By time of day", timing.hours), ("By weekday", timing.weekdays)):
        if slots:
            st.markdown(f"**{title}: median early views (n = videos)**")
            st.bar_chart(
                show.slot_bars(slots), x="Group", y="Median early views",
                color="#3987e5", sort=False, x_label="",
            )  # fmt: skip
    tries = rc.trial_times(report.countries, zone, now.date())
    if tries:
        st.markdown("**Times to try**")
        st.dataframe(show.trial_rows(tries), hide_index=True, width="stretch")
        st.caption(
            f"A starting guess, not a measured result: {rc.EVENING_HOUR}:00 in the countries "
            "that watch you most, shown in your time. Upload at one of these, change between "
            "them, and let the charts above decide."
        )
