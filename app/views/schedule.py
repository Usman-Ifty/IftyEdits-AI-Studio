"""Schedule: several finished Shorts, one look at each, one approval, published at set times."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, tzinfo

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import metadata as md
from iftyedits.core import readiness as rd
from iftyedits.core import schedule as sc
from iftyedits.core import youtube as yt
from iftyedits.core.errors import IftyEditsError
from iftyedits.services.analytics import build_analytics_service
from iftyedits.services.batch import Candidate, candidates, suggested_times
from iftyedits.services.quick_upload import Choices, Plan, QuickUploadService
from iftyedits.services.youtube_upload import build_youtube_service
from iftyedits.storage.db import open_database
from iftyedits.storage.originals import is_within
from iftyedits.ui import chrome, notify, theme, watch, youtube_panel
from iftyedits.ui.formatting import escape_markdown, human_size

settings = Settings.from_env()
CHANNEL_KEY = chrome.UPLOAD_CHANNEL_KEY
AUDIENCE_LABELS = {
    "for_kids": "Yes, it's made for kids",
    "not_for_kids": "No, it's not made for kids",
}
CONFIRMATION = (
    "By pressing the button you confirm that you watched each ticked video, checked its words, "
    "text, language and any disclosures it needs, and that you may use the source video. "
    "**YouTube will make each one public at the time shown, without asking again.** The studio "
    "does not verify rights: that responsibility is yours."
)

st.markdown(
    theme.hero("Schedule Shorts", "Best moments first. You approve; YouTube publishes later."),
    unsafe_allow_html=True,
)


def _when(moment: datetime) -> str:
    return f"{moment:%a %d %b %Y, %H:%M} ({moment:%Z})"


def _scheduled(service: QuickUploadService, zone: tzinfo) -> None:
    records = service.youtube.repo.scheduled()
    if not records:
        return
    rows = []
    for record in records:
        moment = sc.parse_utc(str(record.details.get("publish_at", "")))
        rows.append(
            {
                "Publishes": _when(moment.astimezone(zone)) if moment else "",
                "Title": record.details.get("title", ""),
                "Upload": record.label,
                "YouTube says": record.schedule_note or record.error or "",
                "Link": record.studio_url or "",
            }
        )
    with st.expander(f"Scheduled so far ({len(rows)})", expanded=False):
        st.dataframe(
            rows,
            hide_index=True,
            width="stretch",
            column_config={"Link": st.column_config.LinkColumn(display_text="Studio")},
        )
        st.caption(
            "To change or cancel a time after the upload, use YouTube Studio. An upload that has "
            "not started can be cancelled on the Upload page."
        )


def _queue_all(project_ids: list[int]) -> None:
    for project_id in project_ids:
        watch.queue(settings, project_id)


def _channel(service: QuickUploadService) -> tuple[str, str] | None:
    if CHANNEL_KEY not in st.session_state:
        try:
            st.session_state[CHANNEL_KEY] = service.youtube.client().channel()
        except IftyEditsError as exc:
            notify.error(f"Could not read your YouTube channel. {exc}")
            st.button("Try again", key="sc-channel-retry")
            return None
    found: tuple[str, str] = st.session_state[CHANNEL_KEY]
    return found


def _card(
    service: QuickUploadService,
    item: Candidate,
    moment: datetime,
    channel: tuple[str, str] | None,
) -> tuple[bool, Choices, Plan]:
    """One Short's text, answers and exact details. Returns what was chosen."""
    publishing = service.publishing
    pid = item.project.id
    version = watch.version(settings, pid)
    keys = tuple(f"sc-{box}-{pid}-{version}" for box in ("title", "desc", "hash", "tags"))
    saved = publishing.choices(pid)[0]
    stored = publishing.metadata(pid)
    draft = service.defaults(pid)
    score = f"score {item.score:.0f}" if item.score is not None else "no score"
    with st.container(border=True):
        st.markdown(f"#### {escape_markdown(draft.title)}")
        st.caption(f"{score} · publishes {_when(moment)}")
        video_col, form_col = st.columns([2, 5], gap="large")
        with video_col:
            render = publishing.latest_export(pid)
            path = render.output_path if render else None
            if path is not None and path.is_file() and is_within(path, settings.exports_dir):
                st.video(str(path))
        with form_col:
            watch.control(settings, pid, "sc")
            title = st.text_input("Title", draft.title, max_chars=md.TITLE_MAX, key=keys[0])
            description = st.text_area("Description", draft.description, height=120, key=keys[1])
            with st.expander("Hashtags and tags"):
                hashtags = st.text_input("Hashtags", " ".join(draft.hashtags), key=keys[2])
                tags = st.text_area(
                    "Tags (separate with commas)", ", ".join(draft.tags), key=keys[3]
                )
            audiences = [k for k in rd.AUDIENCES if k]
            chosen = saved.get("audience")
            audience = st.radio(
                "Is this video made for kids?",
                audiences,
                index=audiences.index(chosen) if chosen in audiences else None,
                format_func=lambda k: AUDIENCE_LABELS[k],
                key=f"sc-aud-{pid}",
                horizontal=True,
            )
            categories = list(yt.CATEGORIES)
            suggested = stored.metadata.youtube_category if stored else ""
            start = saved.get("category") or yt.category_id_for(suggested) or yt.DEFAULT_CATEGORY_ID
            category = st.selectbox(
                "Category",
                categories,
                index=categories.index(start) if start in categories else 0,
                format_func=lambda k: yt.CATEGORIES[k],
                key=f"sc-cat-{pid}",
            )
            include = st.checkbox("I watched this video. Schedule it.", key=f"sc-in-{pid}")
            qc_confirmed = youtube_panel.qc_checklist(f"sc-qc-{pid}")
        choices = Choices(
            title=title,
            description=description,
            hashtags=tuple(hashtags.split()),
            tags=tuple(t.strip() for t in tags.replace("\n", ",").split(",") if t.strip()),
            category=category,
            audience=audience or "",
            visibility="private",
            thumbnail=saved.get("thumbnail", ""),
            publish_at=sc.format_utc(moment),
            qc_confirmed=qc_confirmed,
        )
        plan = service.plan(pid, choices, channel)
        details = plan.details
        if details is not None:
            with st.expander("Exactly what will be sent"):
                st.table(
                    {
                        "Channel": f"{details.channel_title} ({details.channel_id})",
                        "Video file": f"{details.file_name} · {human_size(details.file_size)}",
                        "Title": details.title,
                        "Visibility": f"Private, then PUBLIC on {_when(moment)}",
                        "Made for kids": rd.AUDIENCES.get(choices.audience, "Not chosen yet"),
                        "Category": yt.CATEGORIES.get(details.category_id, details.category_id),
                        "Search tags": ", ".join(details.tags) or "none",
                        "Thumbnail": details.thumbnail_name or "none",
                    }
                )
                st.caption("SHA-256 of the video file")
                st.code(details.file_sha256, language="text", wrap_lines=True)
                st.caption("Description as sent")
                st.code(details.description or "(empty)", language="text", wrap_lines=True)
        st.caption(
            f"Saved rights status of the source: {publishing.rights(item.project.video_id).label}."
        )
        if plan.problems:
            st.info("**Still needed**\n\n" + "\n".join(f"- {p}" for p in plan.problems))
    return include, choices, plan


with closing(open_database(settings.db_path)) as conn:
    youtube = build_youtube_service(settings, conn)
    service = QuickUploadService(youtube)
    now = datetime.now().astimezone()
    zone = now.tzinfo
    assert zone is not None  # noqa: S101 - astimezone always sets it
    if message := st.session_state.pop("sc-ok", ""):
        st.success(message)
    for problem in st.session_state.pop("sc-err", []):
        st.error(problem)
    _scheduled(service, zone)
    state = youtube.connection()
    if not (state.configured and state.connected):
        st.session_state.pop(CHANNEL_KEY, None)
        youtube_panel.connection_card(settings)
        st.stop()
    waiting = candidates(youtube)
    if not waiting:
        st.markdown(
            theme.empty_state("Nothing to schedule", "Produce Shorts on Home, then come back."),
            unsafe_allow_html=True,
        )
        st.stop()
    room = youtube.remaining_today()
    most = min(len(waiting), 10 if room is None else room)
    if most < 1:
        st.warning(youtube.limit_problem())
        st.stop()

    start_times, why = suggested_times(
        build_analytics_service(settings, conn), settings.youtube_channel_id, zone, now
    )
    count_col, day_col, time_col = st.columns(3)
    count = int(count_col.number_input("How many Shorts", 1, most, min(3, most), key="sc-count"))
    first_day = day_col.date_input(
        "First day",
        (now + timedelta(days=1)).date(),
        min_value=now.date(),
        max_value=(now + sc.HORIZON).date(),
        key="sc-day",
    )
    written = time_col.text_input("Times each day", start_times, key="sc-times")
    st.caption(f"{why} Times are your Mac's ({now:%Z}). {len(waiting)} Shorts are waiting.")
    try:
        times = sc.parse_times(written)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
    taken = {
        str(r.details.get("publish_at", ""))
        for r in youtube.repo.scheduled()
        if r.status != yt.FAILED
    }
    moments = sc.slots(first_day, times, count, zone, now, taken)
    channel = _channel(service)
    if channel:
        st.markdown(f"Channel: **{escape_markdown(channel[1])}** (`{channel[0]}`)")
    shown_items = waiting[: len(moments)]
    st.button(
        "Let Gemini watch all of these",
        key="sc-watch-all",
        icon=":material/visibility:",
        on_click=_queue_all,
        args=([c.project.id for c in shown_items],),
        disabled=not watch.available(settings),
    )
    cards = []
    for item, moment in zip(shown_items, moments, strict=True):
        try:
            cards.append((item, moment, *_card(service, item, moment, channel)))
        except (IftyEditsError, OSError) as exc:
            notify.error(exc)

    ticked = [c for c in cards if c[2]]
    blocked = [c for c in ticked if c[4].problems or rd.missing_qc(c[3].qc_confirmed)]
    st.markdown(CONFIRMATION)
    st.warning(youtube_panel.PUBLIC_WARNING)
    shown: dict[int, str] = st.session_state.get("sc-shown", {})
    if st.button(
        f"Approve and schedule {len(ticked)} Short(s)",
        type="primary",
        icon=":material/event_available:",
        disabled=not ticked or bool(blocked),
        key="sc-approve",
    ):
        done, failed = 0, []
        for item, _moment, _ticked, choices, _plan in ticked:
            try:
                service.submit(item.project.id, choices, channel, shown.get(item.project.id, ""))
                done += 1
            except (IftyEditsError, OSError) as exc:
                failed.append(f"{choices.title}: {exc}")
        st.session_state.pop("sc-shown", None)
        if done:
            st.session_state["sc-ok"] = (
                f"Approved {done}. They upload now as private; keep the studio running until "
                "the uploads finish."
            )
        st.session_state["sc-err"] = failed
        st.rerun()
    else:
        st.session_state["sc-shown"] = {c[0].project.id: c[4].fingerprint for c in cards}
    if blocked:
        st.caption("Finish what is listed under each ticked Short first.")
