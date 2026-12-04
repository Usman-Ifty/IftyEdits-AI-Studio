"""Home: paste a link, get Shorts, and see them as cards with a score."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import streamlit as st
from PIL import Image

from iftyedits.config import Settings
from iftyedits.core.errors import IftyEditsError
from iftyedits.core.models import JobStatus
from iftyedits.core.shorts import MANUAL_PREFIX
from iftyedits.core.sources import PERMISSION_NOTICE, parse_video_url
from iftyedits.core.wanted import EXAMPLE, parse_wanted_lines
from iftyedits.pipeline.jobs import PRODUCE_VIDEO, JobQueue
from iftyedits.services.ai_clips import Pick, load_picks
from iftyedits.services.moments import MomentService
from iftyedits.services.option_preview import (
    PreviewSource,
    preview_source,
    short_preview,
    subtitle_strip,
)
from iftyedits.services.production import ProductionOptions
from iftyedits.services.publishing import build_publishing_service
from iftyedits.services.shorts import build_short_service
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.db import open_database
from iftyedits.storage.originals import is_within
from iftyedits.storage.shorts import KIND_EXPORT, ShortRender, ShortRepository
from iftyedits.storage.video_urls import VideoUrlRepository
from iftyedits.storage.videos import VideoRepository
from iftyedits.ui import chrome, notify, theme
from iftyedits.ui.delete_panel import confirm_delete, show_done
from iftyedits.ui.formatting import escape_markdown
from iftyedits.ui.shorts import CAPTION_LANGUAGE_LABELS

settings = Settings.from_env()
PER_ROW = 4
FIRST_SHOWN = 12
WATCHED_KEY = "home-watched-job"
NOTE_KEY = "home-note"
LAYOUT_KEY = "home-layout"
PRESET_KEY = "home-preset"
LAYOUT_NAMES = {
    "auto": "Automatic",
    "split": "Speaker + game",
    "full": "Whole picture",
    "crop": "Fill screen",
}
LAYOUT_NOTES = {
    "auto": "Recommended: picks the best view for each clip.",
    "split": "Speaker on top, game below.",
    "full": "Everything stays visible.",
    "crop": "Cuts away most of the picture.",
}
PRESET_NAMES = {
    "boxed": "Boxed",
    "highlight": "Highlight",
    "impact": "Impact",
    "punchy": "Punchy",
    "studio": "Studio",
    "clean": "Clean",
    "classic": "Classic",
    "mobile": "Big box",
    "minimal": "Minimal",
    "cinematic": "Cinematic",
}
GEMINI_LINES = (
    "IFTYEDITS_AI_PROVIDER=ollama\n"
    "IFTYEDITS_LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai\n"
    "IFTYEDITS_LLM_MODEL=gemini-3.6-flash\n"
    "IFTYEDITS_LLM_API_KEY=your-key"
)


@dataclass(frozen=True, slots=True)
class Card:
    """One finished Short."""

    project_id: int
    video_id: int
    candidate_key: str
    title: str
    score: int | None
    ai_scored: bool
    reason: str
    render: ShortRender


def _cards() -> tuple[list[Card], bool]:
    """Finished Shorts, newest video first and best score first; and whether AI is set up."""
    with closing(open_database(settings.db_path)) as conn:
        shorts = ShortRepository(conn)
        clips = ClipRepository(conn)
        videos = VideoRepository(conn)
        publisher = build_publishing_service(settings, conn)
        picks: dict[int, dict[str, Pick]] = {}
        scores: dict[int, dict[str, float]] = {}
        found: list[Card] = []
        for project in shorts.list_projects():
            render = next(
                (
                    r
                    for r in shorts.list_renders(project.id, KIND_EXPORT)
                    if r.status == "succeeded" and r.output_path
                ),
                None,
            )
            if render is None:
                continue
            vid = project.video_id
            if vid not in scores:
                video = videos.get(vid)
                picks[vid] = load_picks(settings, video.sha256) if video else {}
                analysis = clips.current(vid)
                scores[vid] = (
                    {c.key: c.score for c in clips.candidates(analysis.id)} if analysis else {}
                )
            pick = picks[vid].get(project.candidate_key)
            stored = publisher.metadata(project.id)
            plain = scores[vid].get(project.candidate_key)
            title = (
                (stored.metadata.selected_title if stored else "")
                or (pick.title if pick else "")
                or project.title
            )
            found.append(
                Card(
                    project.id,
                    vid,
                    project.candidate_key,
                    title,
                    pick.score if pick else (round(plain) if plain is not None else None),
                    pick is not None,
                    pick.reason if pick else "",
                    render,
                )
            )
        newest = {v: max(c.render.id for c in found if c.video_id == v) for v in scores}
        found.sort(
            key=lambda c: (
                -newest[c.video_id],
                not c.candidate_key.startswith(MANUAL_PREFIX),
                -(c.score or 0),
            )
        )
        return found, publisher.model is not None


@st.dialog("Preview")
def _preview(title: str, path: str) -> None:
    st.markdown(f"**{escape_markdown(title)}**")
    file = Path(path)
    if file.is_file() and is_within(file, settings.exports_dir):
        _, middle, _ = st.columns([1, 3, 1])  # a 9:16 video at full width is too tall
        middle.video(str(file))
    else:
        st.warning("That file is no longer available in the exports folder.")


def _open_upload(project_id: int) -> None:
    st.session_state[chrome.UPLOAD_PROJECT_KEY] = project_id
    st.session_state["home-goto"] = "views/upload.py"


def _use_times(start: str, end: str) -> None:
    st.session_state["moment-start"] = start
    st.session_state["moment-end"] = end


def _open_editor(video_id: int, key: str) -> None:
    st.session_state["editor-target"] = (video_id, key)
    st.session_state[chrome.SECTION_KEY] = chrome.EDITOR_SECTION
    st.session_state["home-goto"] = "views/clip_editor.py"


target = st.session_state.pop("home-goto", None)
if target:
    st.switch_page(target)

st.markdown(
    theme.hero(
        "Long video in, Shorts out",
        "Paste a video or stream link. IftyClips finds the best moments, makes vertical Shorts "
        "with English subtitles and prepares the upload text.",
    ),
    unsafe_allow_html=True,
)


@st.cache_data(show_spinner=False, max_entries=400)
def _picture(
    key: str, layout: str, preset: str, language: str, strip: bool, _source: PreviewSource
) -> Image.Image:
    """One preview picture; ``key`` names the source so the cache can tell them apart."""
    make = subtitle_strip if strip else short_preview
    return make(_source, layout, preset, language)


def _choose(key: str, value: str) -> None:
    st.session_state[key] = value


def _gallery(
    key: str, labels: dict[str, str], pictures: dict[str, Image.Image], chosen: str, width: int
) -> None:
    """Choices as pictures with a button each; the chosen one is highlighted."""
    with st.container(horizontal=True, gap="small"):
        for value, label in labels.items():
            with st.container(width=width, gap="small"):
                st.image(pictures[value], width="stretch")
                selected = value == chosen
                st.button(
                    label,
                    key=f"{key}-{value}",
                    type="primary" if selected else "secondary",
                    icon=":material/check_circle:" if selected else None,
                    on_click=_choose,
                    args=(key, value),
                    width="stretch",
                )


with st.container(border=True):
    link = st.text_input(
        "Video link",
        placeholder="Paste a YouTube video or finished live stream link",
        label_visibility="collapsed",
    )
    allowed = st.checkbox("I have permission to use this video", help=PERMISSION_NOTICE)

    with closing(open_database(settings.db_path)) as conn:
        source = preview_source(settings, conn)
    layout = str(st.session_state.setdefault(LAYOUT_KEY, "auto"))
    preset = str(st.session_state.setdefault(PRESET_KEY, "boxed"))

    shown, choices = st.columns([2, 5], gap="medium")
    with choices:
        look, words, amount = st.tabs(["Video layout", "Subtitles", "How many"])
        with words:
            language = st.radio(
                "Subtitle language",
                list(CAPTION_LANGUAGE_LABELS),
                format_func=CAPTION_LANGUAGE_LABELS.__getitem__,
                horizontal=True,
            )
            _gallery(
                PRESET_KEY,
                PRESET_NAMES,
                {
                    name: _picture(source.key, layout, name, language, True, source)
                    for name in PRESET_NAMES
                },
                preset,
                185,
            )
        with look:
            _gallery(
                LAYOUT_KEY,
                LAYOUT_NAMES,
                {
                    name: _picture(source.key, name, preset, language, False, source)
                    for name in LAYOUT_NAMES
                },
                layout,
                130,
            )
            st.caption(LAYOUT_NOTES[layout])
        with amount:
            count = st.slider("How many Shorts", 1, 20, 8)
            join_best = st.toggle(
                "Also join the best moments",
                help="Makes one extra Short, up to 2 minutes, that plays the strongest moments "
                "one after another with the best one first.",
            )
    with shown, st.container(horizontal_alignment="center"):
        st.image(_picture(source.key, layout, preset, language, False, source), width=250)
        st.caption(
            "Preview on a frame from your library."
            if source.real
            else "Preview on a drawn sample picture."
        )
    with st.expander("Moments you definitely want (optional)", icon=":material/push_pin:"):
        asked = st.text_area(
            "One per line: a time range, or words said in the scene",
            placeholder=f"{EXAMPLE}\nmandy sink",
            height=90,
            key="home-wanted",
        )
        only = st.toggle("Only these moments", key="home-only")
    go = st.button("Get Shorts", type="primary", icon=":material/auto_awesome:", width="stretch")
st.caption(
    f"Any length. Videos over {settings.highlights_above_s / 3600:g} h: only the best parts "
    "are used."
)

if go:
    try:
        if not allowed:
            raise IftyEditsError("Tick the permission box to continue.")
        video_url = parse_video_url(link)
        moments = tuple(w.text for w in parse_wanted_lines(asked))
        options = ProductionOptions(
            max_clips=int(count),
            layout=layout,
            caption_preset=preset,
            caption_language=language,
            wanted=moments,
            only_wanted=only and bool(moments),
            join_best=join_best,
        ).validate()
        with closing(open_database(settings.db_path)) as conn:
            record = VideoUrlRepository(conn).get(video_url.source_key)
            job_id, created = JobQueue(conn).enqueue_production(
                options.as_payload(), url=video_url.canonical
            )
        st.session_state[WATCHED_KEY] = job_id
        if created and record is not None and record.video_id is not None:
            notify.success("Started. Already downloaded, so nothing is downloaded again.")
        elif created:
            notify.success("Started.")
        else:
            notify.info("This link is already being processed.")
    except (IftyEditsError, ValueError) as exc:
        notify.error(exc)


@st.fragment(run_every=3)
def progress() -> None:
    """The newest production: a bar while it runs, a notification if it fails.

    Runs that ended before this visit are not reported here; Processing Queue lists them.
    """
    with closing(open_database(settings.db_path)) as conn:
        queue = JobQueue(conn)
        job = next((j for j in queue.list_recent(limit=50) if j.kind == PRODUCE_VIDEO), None)
        workers = queue.live_workers()
    if job is None:
        return
    if job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
        st.session_state[WATCHED_KEY] = job.id
        st.progress(min(1.0, max(0.0, job.progress)), text=job.message or "Waiting to start")
        if not workers:
            st.warning("No worker is running. Start the app with `uv run iftyedits ui`.")
        return
    if st.session_state.get(WATCHED_KEY) != job.id:
        return
    if job.status is JobStatus.FAILED and job.error:
        notify.error_once(f"The run did not finish. {job.error}", key=f"job-{job.id}")
        return
    del st.session_state[WATCHED_KEY]
    st.session_state[NOTE_KEY] = str((job.result or {}).get("note") or "")
    st.rerun(scope="app")  # show the new Shorts


def moment_box() -> None:
    """One Short from a chosen moment of a video that is already stored."""
    with closing(open_database(settings.db_path)) as conn:
        choices = MomentService(settings, conn).choices()
    if not choices:
        return
    with st.expander("Make a Short from one moment", icon=":material/content_cut:"):
        labels = {f"#{c.video_id}  {c.name}": c for c in choices}
        video = labels[st.selectbox("Video", list(labels), key="moment-video")]
        words = st.text_input(
            "Find a scene by words said in it", placeholder="mandy sink", key="moment-words"
        )
        if words.strip():
            with closing(open_database(settings.db_path)) as conn:
                found = MomentService(settings, conn).find(video.video_id, words)
            if not found:
                st.caption(
                    "Not said in the downloaded video. If you only see it, type its time below."
                )
            for index, scene in enumerate(found):
                text, use = st.columns([5, 1], vertical_alignment="center")
                text.markdown(f"**{scene.start} - {scene.end}** · {escape_markdown(scene.lines)}")
                use.button(
                    "Use",
                    key=f"moment-use-{index}",
                    on_click=_use_times,
                    args=(scene.start, scene.end),
                    width="stretch",
                )
        first, last = st.columns(2)
        start = first.text_input("Start", placeholder="2:47:10", key="moment-start")
        end = last.text_input("End", placeholder="2:48:30", key="moment-end")
        st.caption(
            "Times as on YouTube. Up to 3 minutes. A part that is not downloaded yet is fetched "
            "on its own."
            if video.url
            else "Times in your video file. Up to 3 minutes."
        )
        if st.button("Make this Short", type="primary", icon=":material/movie:", key="moment-go"):
            try:
                if video.url and not allowed:
                    raise IftyEditsError("Tick the permission box to continue.")
                options = ProductionOptions(
                    layout=layout, caption_preset=preset, caption_language=language
                )
                with closing(open_database(settings.db_path)) as conn:
                    job_id, created = MomentService(settings, conn).request(
                        video.video_id, start, end, options
                    )
                st.session_state[WATCHED_KEY] = job_id
                if created:
                    notify.success("Started.")
                else:
                    notify.info("That moment is already being made.")
            except (IftyEditsError, ValueError) as exc:
                notify.error(exc)


moment_box()
progress()
if note := st.session_state.pop(NOTE_KEY, ""):
    notify.warning(note)

show_done()
cards, ai_ready = _cards()
if not ai_ready:
    with st.expander("Connect AI for better picks, subtitles and upload text"):
        st.markdown(
            "**Free: Google Gemini.** Create a key at "
            "[aistudio.google.com/apikey](https://aistudio.google.com/apikey) and add these "
            "lines to the `.env` file in the project folder:"
        )
        st.code(GEMINI_LINES, language="bash")
        st.warning(
            "On the free tier Google may use what is sent (transcript text, video title, "
            "channel description) to improve its products, and people may read it."
        )
        st.markdown(
            "**Paid: Claude.** Create a key at "
            "[platform.claude.com](https://platform.claude.com) (a Claude Pro subscription does "
            "not include it) and add these lines instead:"
        )
        st.code("ANTHROPIC_API_KEY=your-key\nIFTYEDITS_AI_PROVIDER=claude", language="bash")
        st.markdown(
            "Then stop the app and start it again. Never paste a key into a chat or commit it."
        )

if not cards:
    st.markdown(
        theme.empty_state("No Shorts yet", "Paste a link above to make your first ones."),
        unsafe_allow_html=True,
    )
else:
    st.markdown("### Your Shorts")
    if any(c.ai_scored for c in cards):
        st.caption("Score: the AI's estimate of how strong a moment is. It cannot promise views.")
    show_all = len(cards) > FIRST_SHOWN and st.toggle(f"Show all {len(cards)}", key="home-all")
    visible = cards if show_all else cards[:FIRST_SHOWN]
    with closing(open_database(settings.db_path)) as conn:
        service = build_short_service(settings, conn)
        pictures = {c.render.id: service.export_thumbnail(c.render) for c in visible}
    for first in range(0, len(visible), PER_ROW):
        for column, card in zip(
            st.columns(PER_ROW), visible[first : first + PER_ROW], strict=False
        ):
            with column, st.container(border=True):
                picture = pictures.get(card.render.id)
                if picture is not None:
                    st.image(str(picture), width="stretch")
                length = f"{card.render.duration_s:.0f}s" if card.render.duration_s else ""
                badge = ""
                if card.candidate_key.startswith(MANUAL_PREFIX):
                    badge = theme.pill("Your pick", "good")
                elif card.score is not None:
                    tone = "good" if card.score >= 70 else "muted"
                    badge = theme.pill(f"Score {card.score}", tone)
                st.markdown(theme.gallery_card(card.title, length, badge), unsafe_allow_html=True)
                if card.reason:
                    st.caption(escape_markdown(card.reason))
                if st.button(
                    "Watch",
                    key=f"home-watch-{card.render.id}",
                    icon=":material/play_arrow:",
                    width="stretch",
                ):
                    _preview(card.title, str(card.render.output_path))
                st.button(
                    "Upload",
                    key=f"home-up-{card.render.id}",
                    type="primary",
                    icon=":material/cloud_upload:",
                    on_click=_open_upload,
                    args=(card.project_id,),
                    width="stretch",
                )
                st.button(
                    "Edit",
                    key=f"home-edit-{card.render.id}",
                    icon=":material/content_cut:",
                    on_click=_open_editor,
                    args=(card.video_id, card.candidate_key),
                    width="stretch",
                )
                if st.button(
                    "Delete",
                    key=f"home-delete-{card.render.id}",
                    type="tertiary",
                    icon=":material/delete:",
                    width="stretch",
                ):
                    confirm_delete(settings, project_ids=[card.project_id])
