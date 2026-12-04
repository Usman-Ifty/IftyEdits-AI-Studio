"""Reach: is YouTube showing the Shorts, with the channel's own daily numbers."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import reach as rc
from iftyedits.core.errors import IftyEditsError
from iftyedits.services.analytics import build_analytics_service
from iftyedits.storage.db import open_database
from iftyedits.ui import notify
from iftyedits.ui import reach as show

settings = Settings.from_env()
NOTES = "reach-notes"


def _load(conn: sqlite3.Connection) -> tuple[str, rc.ChannelReport] | None:
    return build_analytics_service(settings, conn).channel_report(settings.youtube_channel_id)


with closing(open_database(settings.db_path)) as conn:
    service = build_analytics_service(settings, conn)
    status = service.status()
    stored = _load(conn)

window, press = st.columns([2, 1], vertical_alignment="bottom")
days = window.selectbox(
    "Period to read on refresh",
    [28, 90, 365],
    format_func=lambda d: f"Last {d} days",
    key="reach-days",
)
if press.button(
    "Refresh from YouTube",
    type="primary",
    icon=":material/refresh:",
    disabled=not status.connected,
    width="stretch",
):
    try:
        with (
            st.spinner("Reading your channel. This takes up to a minute."),
            closing(open_database(settings.db_path)) as conn,
        ):
            build_analytics_service(settings, conn).refresh_channel(int(days))
        st.session_state[NOTES] = True
    except IftyEditsError as exc:
        notify.error(exc)
    else:
        st.rerun()
if st.session_state.pop(NOTES, False):
    notify.success("Channel numbers updated.")
if not status.connected:
    st.info(f"{status.problem} Connect your YouTube account in Settings.")
elif not status.detailed:
    st.warning(
        "Detailed analytics are not allowed yet. Open the Videos tab, then "
        "**Allow detailed analytics**."
    )

if stored is None:
    st.info("Press **Refresh from YouTube** to see your channel.")
else:
    fetched, report = stored
    st.caption(show.fetched_line(fetched, report))
    for note in report.notes:
        st.warning(note)
    if report.detailed:
        verdict = rc.reach(report)
        st.subheader("Is YouTube pushing your Shorts?")
        box = {"pushed": st.success, "some": st.warning, "low": st.error}
        box.get(verdict.level, st.info)(f"**{verdict.headline}**")
        for fact in verdict.facts:
            st.write(f"- {fact}")
        st.caption(
            "Worked out from where your views came from. YouTube publishes no official "
            "'pushed' signal, and its 'viewed vs swiped away' figure is only in YouTube Studio."
        )
    if report.days:
        for column, (label, value) in zip(st.columns(4), show.totals(report), strict=True):
            column.metric(label, value, border=True)
        st.markdown("**Views per day**")
        st.line_chart(
            show.view_series(report),
            x="Day",
            y=["All views", "From the Shorts feed"],
            color=["#3987e5", "#d95926"],
            y_label="Views",
        )
        left, right = st.columns(2)
        with left:
            st.markdown("**Watch hours per day**")
            st.bar_chart(show.watch_series(report), x="Day", y="Watch hours", color="#3987e5")
        with right:
            st.markdown("**Subscribers gained per day**")
            st.bar_chart(
                show.subscriber_series(report), x="Day", y="Subscribers gained", color="#3987e5"
            )
        with st.expander("Daily numbers as a table"):
            st.dataframe(show.day_rows(report), hide_index=True, width="stretch")
    left, right = st.columns(2)
    for column, title, data in (
        (left, "How viewers found you", show.source_bars(report)),
        (right, "Subscribers or new people", show.audience_bars(report)),
        (left, "Countries", show.country_bars(report)),
    ):
        if data["Views"]:
            with column:
                st.markdown(f"**{title}**")
                st.bar_chart(
                    data, x="Name", y="Views", horizontal=True, sort="-Views",
                    color="#3987e5", x_label="Views", y_label="",
                )  # fmt: skip
    if report.search_terms:
        with right:
            st.markdown("**Words people searched before watching you**")
            st.dataframe(show.search_rows(report), hide_index=True, width="stretch")
    if report.uploads:
        st.markdown("**Each video**")
        st.dataframe(show.upload_rows(report), hide_index=True, width="stretch")
        st.caption(
            f"The newest {rc.MAX_DEEP_UPLOADS} videos get their own verdict. Early views are "
            "the publish day and the next one."
        )
