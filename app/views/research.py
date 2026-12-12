"""Discover: what got views on a topic lately, and who made it. Read only."""

from __future__ import annotations

import urllib.parse
from contextlib import closing
from datetime import UTC, datetime

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import research as rs
from iftyedits.core.errors import IftyEditsError
from iftyedits.services.analytics import build_analytics_service
from iftyedits.services.research import build_research_service
from iftyedits.storage.db import open_database
from iftyedits.ui import notify, theme
from iftyedits.ui import research as show
from iftyedits.ui.formatting import utc_short

settings = Settings.from_env()
TRENDS = "https://trends.google.com/trends/explore?gprop=youtube&q="

st.markdown(
    theme.hero("Discover", "See what is getting views now, and who is making it."),
    unsafe_allow_html=True,
)

with closing(open_database(settings.db_path)) as conn:
    stored = build_research_service(settings, conn).latest()
    channel = build_analytics_service(settings, conn).channel_report(settings.youtube_channel_id)

with st.form("research-form"):
    words = st.text_input("Search words", "GTA 6 stream highlights", max_chars=100)
    period, kind = st.columns(2)
    days = period.selectbox(
        "Published in", [1, 7, 30], index=1, format_func=lambda d: f"Last {d} day(s)"
    )
    long_only = kind.toggle("Only long videos (over 20 minutes)", value=True)
    commons = kind.toggle(
        "Only Creative Commons",
        help="Videos whose uploader chose the Creative Commons licence, which allows reuse "
        "with credit. Check that the uploader really owns the footage.",
    )
    pressed = st.form_submit_button("Search YouTube", type="primary", icon=":material/search:")
if pressed:
    try:
        with st.spinner("Asking YouTube..."), closing(open_database(settings.db_path)) as conn:
            build_research_service(settings, conn).search(
                words, int(days), creative_commons=commons, long_only=long_only
            )
    except IftyEditsError as exc:
        notify.error(exc)
    else:
        st.rerun()
st.caption("YouTube allows 100 searches a day. The last result stays here until you search again.")

st.warning(
    "A popular video is not free to reuse. Clip only with the creator's permission or under a "
    "licence that allows it, and add your own commentary. Re-uploads can bring copyright "
    "claims, strikes and lower reach."
)

if stored is None:
    st.info("Press **Search YouTube** to see what is getting views.")
else:
    fetched, research = stored
    filters = [f for f, on in (("long videos", research.long_only),
                               ("Creative Commons", research.creative_commons)) if on]  # fmt: skip
    st.caption(
        f"“{research.words}”, published since {research.published_after[:10]}, "
        f"{', '.join(filters) or 'all videos'}. Read {utc_short(fetched)} UTC. Only the "
        f"{len(research.videos)} most viewed results are counted."
    )
    if not research.videos:
        st.info("Nothing found. Try other words, a longer period or fewer filters.")
    else:
        own = settings.youtube_channel_id
        found = rs.creators(research.videos, own)
        st.subheader("Creators getting the views")
        st.bar_chart(
            show.creator_bars(found), x="Creator", y="Views", horizontal=True, sort="-Views",
            color="#3987e5", x_label="Views on these videos", y_label="",
        )  # fmt: skip
        st.dataframe(
            show.creator_rows(found),
            hide_index=True,
            width="stretch",
            column_config={"Top video": st.column_config.LinkColumn(display_text="Open")},
        )
        st.subheader("Videos rising fastest")
        st.dataframe(
            show.video_rows(research.videos, datetime.now(UTC)),
            hide_index=True,
            width="stretch",
            column_config={"Link": st.column_config.LinkColumn(display_text="Open")},
        )
        words_found = rs.topics(research.videos, research.words)
        if words_found:
            st.subheader("Words these videos share")
            st.bar_chart(
                show.topic_bars(words_found), x="Word", y="Videos", horizontal=True,
                sort="-Videos", color="#3987e5", x_label="Videos using the word", y_label="",
            )  # fmt: skip
            st.caption("From titles and tags. It shows what creators write, not what people type.")

        st.subheader("Audience, freshness and rights")
        st.caption(
            "Measured: views, age, licence field. Estimated: the audience is read from each "
            "title's wording, and speed is compared only with this search's own median. "
            "Search volume and competition are not available from YouTube, so none is shown."
        )
        now = datetime.now(UTC)
        groups = rs.split_by_audience(research.videos)
        tabs = st.tabs([f"{name} ({len(items)})" for name, items in groups.items()])
        for tab, items in zip(tabs, groups.values(), strict=True):
            with tab:
                if items:
                    st.dataframe(
                        show.audience_rows(items, now),
                        hide_index=True,
                        width="stretch",
                        column_config={"Link": st.column_config.LinkColumn(display_text="Open")},
                    )
                else:
                    st.info("No results written for this audience in this search.")
        open_gaps = rs.gaps(research.videos, research.words, now)
        st.subheader("Possible content gaps")
        if open_gaps:
            st.dataframe(show.gap_rows(open_gaps), hide_index=True, width="stretch")
            st.caption("Estimate from this search only: few channels, faster than typical.")
        else:
            st.info("No gap stood out in these results.")

st.subheader("What people search")
if channel is not None and channel[1].search_terms:
    st.write("Searches that led viewers to your channel:")
    st.dataframe(
        [{"Searched words": w, "Views": v} for w, v in channel[1].search_terms],
        hide_index=True,
        width="stretch",
    )
else:
    st.write(
        "No searches have led to your channel in the numbers read so far "
        "(refresh them on Analytics)."
    )
query = urllib.parse.quote(stored[1].words if stored else "GTA 6")
st.markdown(
    "YouTube gives apps no figures for what everyone searches. See them here: "
    f"[Google Trends for YouTube search]({TRENDS}{query}) "
    "and the **Research** or **Trends** tab in [YouTube Studio](https://studio.youtube.com)."
)
