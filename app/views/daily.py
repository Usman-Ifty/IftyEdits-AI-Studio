"""Daily queue: one or two prepared Shorts a day for you to approve. Nothing is uploaded here."""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import clock
from iftyedits.core import daily as dq
from iftyedits.core.errors import IftyEditsError
from iftyedits.pipeline.jobs import JobQueue
from iftyedits.services.daily_queue import DailyConfig, DailyQueueService
from iftyedits.services.quality_review import QualityReviewService
from iftyedits.services.shorts import build_short_service
from iftyedits.storage.daily import EventRepository
from iftyedits.storage.db import open_database
from iftyedits.storage.originals import is_within
from iftyedits.storage.shorts import KIND_EXPORT, ShortRender, ShortRepository
from iftyedits.ui import chrome, notify, theme
from iftyedits.ui import daily as show
from iftyedits.ui.formatting import escape_markdown

settings = Settings.from_env()
st.markdown(
    theme.hero(
        "Daily queue",
        "One or two Shorts prepared for you each day. You approve; nothing is published for you.",
    ),
    unsafe_allow_html=True,
)

with closing(open_database(settings.db_path)) as conn:
    service = DailyQueueService(conn, tz=settings.timezone)
    config = service.config()
    today = service.repo.on_date(dq.local_today(datetime.now(UTC), settings.timezone).isoformat())
    health = service.health()
    events = EventRepository(conn).recent(8, "daily-queue")
    missing = {i.id: service.quality_missing(i) for i in today if i.status == dq.READY}
    recent = service.repo.recent(30)
    workers = JobQueue(conn).live_workers()
    boosts = service.boosts()
    renders = ShortRepository(conn)
    latest: dict[int, ShortRender] = {}
    for i in today:
        found = renders.list_renders(i.project_id, KIND_EXPORT) if i.project_id else []
        if found:
            latest[i.id] = found[0]

for line in show.health_lines(health, workers):
    st.caption(line)
if zone_problem := clock.timezone_problem(settings.timezone):
    st.warning(zone_problem)
else:
    st.caption(f"Your day starts at midnight in {settings.timezone} (change it in Settings).")
if events:
    with st.expander(f"Recent problems ({len(events)})", expanded=bool(health["last_error"])):
        for e in events:
            st.write(f"{e.created_at}: {e.message}")
if settings.youtube_private_only:
    st.info("Private-only mode is on: uploads from the Upload page can only be private.")

with st.form("daily-config"):
    on = st.toggle("Prepare Shorts every day", value=config.enabled)
    per_day = st.radio("Shorts per day", [1, 2], index=config.per_day - 1, horizontal=True)
    min_score = st.slider(
        "Lowest score to suggest",
        0,
        100,
        int(config.min_score),
        help="Higher means fewer, safer picks.",
    )
    st.caption(
        "Only videos whose rights you recorded and confirmed (your own footage, written "
        "permission or a verified licence) are used. Everything else is skipped."
    )
    if st.form_submit_button("Save", type="primary"):
        with closing(open_database(settings.db_path)) as conn:
            DailyQueueService(conn).save_config(DailyConfig(on, int(per_day), float(min_score)))
        st.rerun()

if st.button(
    "Plan now", help="Looks for today's Shorts right away instead of waiting for the worker."
):
    try:
        with st.spinner("Choosing clips..."), closing(open_database(settings.db_path)) as conn:
            report = DailyQueueService(
                conn,
                build_short_service(settings, conn),
                tz=settings.timezone,
                reviewer=QualityReviewService(conn, settings),
            ).tick()
        if report.proposed:
            st.success(f"Proposed {len(report.proposed)} Short(s).")
        for note in report.notes:
            st.info(note)
        for _vid, reason in report.skipped:
            st.warning(f"A source was skipped: {reason}")
        for error in report.errors:
            st.warning(error)
    except IftyEditsError as exc:
        notify.error(exc)

st.subheader("Today")
if not today:
    st.markdown(
        theme.empty_state(
            "Nothing prepared yet",
            "Switch the queue on and make sure at least one source has confirmed rights and "
            "analysed clips.",
        ),
        unsafe_allow_html=True,
    )
for item in today:
    label, tone = show.status_label(item)
    with st.container(border=True):
        st.markdown(
            f"**{escape_markdown(item.title)}** {theme.pill(label, tone)}", unsafe_allow_html=True
        )
        st.caption(f"Score {item.score:.0f}. {item.why}")
        render = latest.get(item.id)
        path = render.output_path if render and render.status == "succeeded" else None
        if (
            path is not None
            and Path(path).is_file()
            and is_within(Path(path), settings.exports_dir)
        ):
            _, mid, _ = st.columns([1, 2, 1])
            mid.video(str(path))
        if item.error:
            st.error(item.error)
        if item.status == dq.READY:
            gaps = missing.get(item.id, [])
            st.caption(show.quality_note(gaps))
            if gaps and st.button("Run quality checks", key=f"d-q-{item.id}"):
                with closing(open_database(settings.db_path)) as conn:
                    problems = DailyQueueService(
                        conn, tz=settings.timezone, reviewer=QualityReviewService(conn, settings)
                    ).run_quality(item.id)
                for problem in problems:
                    notify.error(problem)
                if not problems:
                    st.rerun()
        ok, bad, again = st.columns(3)
        try:
            if ok.button(
                "Approve",
                key=f"d-ok-{item.id}",
                disabled=item.status != dq.READY or bool(missing.get(item.id)),
            ):
                with closing(open_database(settings.db_path)) as conn:
                    DailyQueueService(conn, tz=settings.timezone).approve(item.id)
                st.rerun()
            if bad.button(
                "Reject", key=f"d-no-{item.id}", disabled=item.status in (dq.APPROVED, dq.REJECTED)
            ):
                with closing(open_database(settings.db_path)) as conn:
                    DailyQueueService(conn).reject(item.id)
                st.rerun()
            if again.button("Retry", key=f"d-re-{item.id}", disabled=item.status != dq.FAILED):
                with closing(open_database(settings.db_path)) as conn:
                    DailyQueueService(
                        conn, build_short_service(settings, conn), tz=settings.timezone
                    ).retry(item.id)
                st.rerun()
        except IftyEditsError as exc:
            notify.error(exc)
        if (
            item.status == dq.APPROVED
            and item.project_id
            and st.button("Open on Upload", key=f"d-up-{item.id}")
        ):
            st.session_state[chrome.UPLOAD_PROJECT_KEY] = item.project_id
            st.switch_page("views/upload.py")

st.subheader("What your results are teaching the queue")
if boosts:
    st.dataframe(
        [{"Clip type": c, "Score adjustment": f"{b:+.1f}"} for c, b in sorted(boosts.items())],
        hide_index=True,
        width="stretch",
    )
    st.caption(
        f"From the real view counts of your own Shorts, at least {dq.MIN_PER_CATEGORY} per type, "
        f"at most {dq.MAX_BOOST:g} points either way."
    )
else:
    st.caption(
        f"Nothing yet: a clip type needs {dq.MIN_PER_CATEGORY} of your published Shorts with "
        "refreshed view counts (Insights) before it moves any ranking."
    )

st.subheader("History")
if recent:
    st.dataframe(show.item_rows(recent), hide_index=True, width="stretch")
else:
    st.caption("No Shorts have been proposed yet.")
