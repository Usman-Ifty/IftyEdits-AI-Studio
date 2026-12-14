"""14-day growth experiment log. Numbers are typed from YouTube Studio; nothing is invented."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import experiment as ex
from iftyedits.storage.db import open_database
from iftyedits.storage.experiment import ExperimentRepository, Metrics

settings = Settings.from_env()
HOOKS = ["", "question", "bold claim", "surprise", "story start", "result first", "other"]


def _number(label: str, key: str, *, whole: bool = False) -> float | int | None:
    """A number box that stays empty (not zero) until the owner types a value."""
    text = st.text_input(label, key=key).strip()
    if not text:
        return None
    try:
        return int(text) if whole else float(text)
    except ValueError:
        st.warning(f"“{label}” must be a number.")
        return None


with closing(open_database(settings.db_path)) as conn:
    repo = ExperimentRepository(conn)
    entries = repo.entries()
    start = date.fromisoformat(entries[0].upload_date) if entries else date.today()
    today_day = ex.experiment_day(start, date.today())
    phase, instruction = ex.phase_for_day(today_day)
    st.markdown(f"**Day {today_day} of {ex.EXPERIMENT_DAYS} · {phase}.** {instruction}")
    st.caption(
        "Copy each number from YouTube Studio (Analytics, Reach). Leave a box empty when you "
        "have not read it: empty means not recorded, and it is never exported as zero."
    )

    with st.form("experiment-add", clear_on_submit=True):
        left, right = st.columns(2)
        video_id = left.text_input("YouTube video ID")
        upload_date = right.date_input("Upload date", value=date.today())
        topic = left.text_input("Topic")
        hook = right.selectbox("Hook type", HOOKS)
        language = left.text_input("Language")
        duration = _number("Duration (seconds)", "exp-duration")
        if st.form_submit_button("Log this Short") and video_id.strip():
            try:
                repo.add(
                    upload_date.isoformat(),
                    video_id,
                    topic=topic,
                    hook_type=hook,
                    language=language,
                    duration_s=float(duration) if duration is not None else None,
                )
            except sqlite3.IntegrityError:
                st.error("That video is already logged.")
            else:
                st.rerun()

    if entries:
        labels = {
            e.id: f"{e.upload_date} · {e.video_id} · {e.topic or 'no topic'}" for e in entries
        }
        chosen = st.selectbox("Record numbers for", list(labels), format_func=labels.__getitem__)
        current = next(e for e in entries if e.id == chosen)
        with st.form(f"experiment-record-{chosen}"):
            a, b = st.columns(2)
            shown = a.text_input(
                "Shown in feed", "" if current.shown_in_feed is None else str(current.shown_in_feed)
            )
            views = b.text_input("Views", "" if current.views is None else str(current.views))
            viewed = a.text_input(
                "Viewed (not swiped away) %",
                "" if current.viewed_percent is None else str(current.viewed_percent),
            )
            avg_s = b.text_input(
                "Average view duration (s)",
                "" if current.avg_view_seconds is None else str(current.avg_view_seconds),
            )
            avg_pct = a.text_input(
                "Average percentage viewed",
                "" if current.avg_percent_viewed is None else str(current.avg_percent_viewed),
            )
            traffic = b.text_input("Traffic sources", current.traffic_sources)
            notes = st.text_area("Notes", current.notes)
            if st.form_submit_button("Save numbers"):
                try:
                    repo.record(
                        chosen,
                        Metrics(
                            shown_in_feed=int(shown) if shown.strip() else None,
                            views=int(views) if views.strip() else None,
                            viewed_percent=float(viewed) if viewed.strip() else None,
                            avg_view_seconds=float(avg_s) if avg_s.strip() else None,
                            avg_percent_viewed=float(avg_pct) if avg_pct.strip() else None,
                            traffic_sources=traffic,
                            notes=notes,
                        ),
                    )
                except ValueError:
                    st.error("Every number box must hold a number or stay empty.")
                else:
                    st.rerun()
        st.dataframe(
            [{k: getattr(e, k) for k in ex.CSV_COLUMNS[2:]} for e in entries],
            hide_index=True,
            width="stretch",
        )
        st.download_button(
            "Download CSV",
            ex.to_csv(entries, start),
            file_name="iftyedits-experiment.csv",
            mime="text/csv",
        )
