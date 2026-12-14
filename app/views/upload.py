"""Upload: what YouTube asks, on one screen per Short, then one approval.

TikTok has its own view of the same page: the file and caption to post there by hand.
"""

from __future__ import annotations

from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import metadata as md
from iftyedits.core import readiness as rd
from iftyedits.core import rights as rt
from iftyedits.core import thumbnails as th
from iftyedits.core import tiktok as tt
from iftyedits.core import youtube as yt
from iftyedits.core.errors import IftyEditsError
from iftyedits.services.publishing import PublishingService
from iftyedits.services.quality_review import QualityReviewService
from iftyedits.services.quick_upload import CONFIRMATION, Choices, QuickUploadService
from iftyedits.services.shorts import build_short_service
from iftyedits.services.thumbnails import ThumbnailService, build_thumbnail_service
from iftyedits.services.youtube_upload import build_youtube_service
from iftyedits.storage.db import open_database
from iftyedits.storage.originals import is_within
from iftyedits.storage.shorts import KIND_EXPORT, ShortProject, ShortRepository
from iftyedits.storage.thumbnails import thumbnail_path
from iftyedits.ui import audio_panel, chrome, notify, picture_panel, theme, watch, youtube_panel
from iftyedits.ui.formatting import escape_markdown, human_size
from iftyedits.ui.shorts import clock

settings = Settings.from_env()
CHANNEL_KEY = chrome.UPLOAD_CHANNEL_KEY
AUDIENCE_LABELS = {
    "for_kids": "Yes, it's made for kids",
    "not_for_kids": "No, it's not made for kids",
}
VISIBILITY_NOTES = {
    "private": "Only you can watch the video",
    "unlisted": "Anyone with the link can watch the video",
    "public": "Everyone can watch the video",
}

st.markdown(
    theme.hero("Upload Short", "Check the details, then approve."),
    unsafe_allow_html=True,
)


def _text_keys(project_id: int) -> tuple[str, str, str, str]:
    """Widget keys of the title, description, hashtags and tags."""
    version = watch.version(settings, project_id)
    return (
        f"up-title-{project_id}-{version}",
        f"up-desc-{project_id}-{version}",
        f"up-hash-{project_id}-{version}",
        f"up-tags-{project_id}-{version}",
    )


def _use_idea(idea_key: str, title_key: str) -> None:
    if st.session_state.get(idea_key):
        st.session_state[title_key] = st.session_state[idea_key]


def _use_suggestion(choice_key: str, prompt_key: str) -> None:
    chosen = st.session_state.get(choice_key)
    if chosen:
        st.session_state[prompt_key] = th.SUGGESTIONS.get(chosen, chosen)


def _make_thumbnail(maker: ThumbnailService, project_id: int, length_s: float) -> None:
    """The free and the Gemini maker, for owners who have no picture of their own."""
    prompt_key = f"up-tp-{project_id}"
    chosen_key = f"up-thumb-{project_id}"
    pick_key = f"up-ts-{project_id}"
    st.pills(
        "Suggestions",
        list(th.SUGGESTIONS),
        key=pick_key,
        on_change=_use_suggestion,
        args=(pick_key, prompt_key),
    )
    ideas_key = f"up-ideas-{project_id}"
    if maker.publishing.model is not None and st.button(
        "Ideas for this Short (AI)", key=f"up-ti-{project_id}"
    ):
        try:
            with st.spinner("Thinking..."):
                st.session_state[ideas_key] = list(maker.ideas(project_id))
        except IftyEditsError as exc:
            notify.error(exc)
    if st.session_state.get(ideas_key):
        idea_key = f"up-ti-pick-{project_id}"
        st.pills(
            "Ideas",
            st.session_state[ideas_key],
            key=idea_key,
            on_change=_use_suggestion,
            args=(idea_key, prompt_key),
        )
    prompt = st.text_area(
        "Your prompt (optional)",
        key=prompt_key,
        max_chars=th.PROMPT_MAX,
        placeholder="For example: surprised mood, headline about the sink, red colours",
    )
    left, right = st.columns(2)
    headline = left.text_input(
        "Headline (optional)", key=f"up-th-{project_id}", max_chars=th.HEADLINE_MAX
    )
    look = right.selectbox(
        "Look",
        ["", *th.LOOKS],
        format_func=lambda k: th.LOOKS[k].label if k else "Automatic",
        key=f"up-tl-{project_id}",
        help="Used by the free thumbnail.",
    )
    longest = float(round(length_s, 1))
    at = st.slider(
        "Picture taken at (s)",
        0.0,
        longest,
        min(1.5, longest / 2),
        step=0.5,
        key=f"up-ta-{project_id}",
    )
    free_col, paid_col = st.columns(2)
    free = free_col.button(
        "Make free thumbnail", key=f"up-tm-{project_id}", icon=":material/image:", width="stretch"
    )
    paid = paid_col.button(
        "Draw with Gemini (paid)",
        key=f"up-tg-{project_id}",
        icon=":material/brush:",
        width="stretch",
        disabled=maker.image_model is None,
    )
    if maker.image_model is None:
        st.caption(
            "Gemini pictures are off. They need a key with billing: set IFTYEDITS_IMAGE_API_KEY "
            "in .env and restart."
        )
    else:
        st.caption(
            "Each press of the paid button sends one frame and your prompt to Google and is "
            "billed to your image key."
        )
    if free or paid:
        try:
            with st.spinner("Making the thumbnail..."):
                if paid:
                    made = maker.draw(project_id, at_s=at, prompt=prompt, headline=headline)
                else:
                    made = maker.design(
                        project_id, at_s=at, prompt=prompt, headline=headline, look=look
                    )
        except IftyEditsError as exc:
            notify.error(exc)
        else:
            st.session_state[chosen_key] = made.name
            if made.note:
                notify.info(made.note)


def _add_own(maker: ThumbnailService, project_id: int, data: bytes) -> None:
    """Keep the owner's picture and select it."""
    try:
        made = maker.add_own(project_id, data)
    except IftyEditsError as exc:
        notify.error(exc)
    else:
        st.session_state[f"up-thumb-{project_id}"] = made.name


def _own_thumbnail(maker: ThumbnailService, project_id: int) -> None:
    """Choose, drop or paste a picture made elsewhere."""
    seen_key = f"up-own-seen-{project_id}"
    chosen = st.file_uploader(
        "Your own thumbnail (JPG, PNG or WEBP)",
        type=list(th.OWN_TYPES),
        max_upload_size=th.OWN_MAX_MB,
        key=f"up-own-{project_id}",
    )
    if chosen is not None and st.session_state.get(seen_key) != chosen.file_id:
        st.session_state[seen_key] = chosen.file_id  # each file is added once
        _add_own(maker, project_id, chosen.getvalue())
    pasted = st.chat_input(
        "Or paste a copied picture here (Cmd+V), then press Enter",
        accept_file=True,
        file_type=list(th.OWN_TYPES),
        max_upload_size=th.OWN_MAX_MB,
        key=f"up-paste-{project_id}",
    )
    if pasted is not None:
        if pasted.files:
            _add_own(maker, project_id, pasted.files[0].getvalue())
        else:
            notify.error("No picture was pasted. Copy the picture itself, then paste it here.")


def _thumbnail_label(name: str) -> str:
    return {"own": "yours", "gemini": "Gemini"}.get(name.split("-", 1)[0], "free")


def _thumbnail_box(maker: ThumbnailService, project_id: int, length_s: float, saved: str) -> str:
    """Add or make the thumbnail and choose it. Returns the chosen name, empty for none."""
    st.markdown("### Thumbnail")
    chosen_key = f"up-thumb-{project_id}"
    _own_thumbnail(maker, project_id)
    with st.expander("Make one for me instead"):
        _make_thumbnail(maker, project_id, length_s)
    names = maker.listed(project_id)
    if not names:
        return ""
    shown = names[:4]
    current = st.session_state.get(chosen_key, saved)
    if current in names and current not in shown:
        shown = [current, *shown[:3]]
    labels = {"": "No thumbnail"}
    for number, (column, name) in enumerate(zip(st.columns(4), shown, strict=False), start=1):
        path = thumbnail_path(maker.settings, project_id, name)
        labels[name] = f"{number} ({_thumbnail_label(name)})"
        if path is not None:
            column.image(str(path), caption=labels[name], width="stretch")
    options = ["", *shown]
    if current not in options:
        current = ""
    st.session_state[chosen_key] = current
    chosen: str = st.radio(
        "Thumbnail to send with the upload",
        options,
        format_func=labels.__getitem__,
        horizontal=True,
        key=chosen_key,
    )
    path = thumbnail_path(maker.settings, project_id, chosen) if chosen else None
    if path is not None:
        st.download_button(
            "Download this picture", path.read_bytes(), file_name=path.name, mime="image/jpeg"
        )
    return chosen


def _export_again(project_id: int) -> None:
    """Shown when the export is out of date: make a new one without leaving the page."""

    @st.fragment(run_every=2)
    def block() -> None:
        wait_key = f"up-exporting-{project_id}"
        with closing(open_database(settings.db_path)) as conn:
            shorts = build_short_service(settings, conn)
            shorts.sync_renders(project_id)
            exports = shorts.shorts.list_renders(project_id, KIND_EXPORT)
        if any(r.active for r in exports):
            st.session_state[wait_key] = True
            st.info("Exporting. This page updates when it is ready.")
            return
        if st.session_state.pop(wait_key, False):
            st.rerun()  # the export ended: read the page again
        st.warning("You changed this Short after its last export. The video above is the old one.")
        if exports and exports[0].status == "failed":
            st.error(f"The last export failed: {exports[0].error}")
        if st.button(
            "Export it now",
            type="primary",
            icon=":material/movie:",
            key=f"up-export-{project_id}",
        ):
            try:
                with closing(open_database(settings.db_path)) as conn:
                    build_short_service(settings, conn).request_render(
                        project_id, KIND_EXPORT, force=True
                    )
            except IftyEditsError as exc:
                notify.error(exc)
            else:
                st.session_state[wait_key] = True
                st.rerun()

    block()


def _pick(projects: dict[int, ShortProject]) -> ShortProject:
    ids = list(projects)
    if st.session_state.get(chrome.UPLOAD_PROJECT_KEY) not in ids:
        st.session_state[chrome.UPLOAD_PROJECT_KEY] = ids[0]
    chosen: int = st.selectbox(
        "Short",
        ids,
        format_func=lambda i: (
            f"{projects[i].title} · {clock(projects[i].config.start_s)} to "
            f"{clock(projects[i].config.end_s)}"
        ),
        key=chrome.UPLOAD_PROJECT_KEY,
    )
    return projects[chosen]


def _ai_button(
    publishing: PublishingService, pid: int, label: str, widgets: tuple[str, ...]
) -> None:
    """Write the text with AI and show it in these widgets."""
    if publishing.model is None:
        st.caption("Connect AI on Home for better titles.")
        return
    if st.button(
        label,
        icon=":material/auto_awesome:",
        key=f"up-ai-{pid}",
        help="Sends the clip's transcript to your AI model. Replaces the text below.",
    ):
        with st.spinner("Writing..."):
            result = publishing.generate_metadata(pid)
        if result.ok:
            for widget in widgets:
                st.session_state.pop(widget, None)
            st.rerun()
        notify.error(result.message)


def _tiktok(service: QuickUploadService, project: ShortProject) -> None:
    """The video and caption to post on TikTok. The studio sends nothing there."""
    publishing = service.publishing
    pid = project.id
    rights = publishing.rights(project.video_id)
    if rights.status == rt.RESTRICTED:
        st.error("The source video is marked restricted or not cleared. Do not post this Short.")
        return
    render = publishing.latest_export(pid)
    key = f"up-tt-{pid}"
    handle = settings.tiktok_handle
    if handle:
        st.markdown(f"Post to [{escape_markdown(handle)}](https://www.tiktok.com/{handle})")
    _ai_button(publishing, pid, "Write the caption with AI", (key,))
    draft = service.defaults(pid)
    form_col, video_col = st.columns([5, 3], gap="large")
    with video_col, st.container(border=True):
        path = render.output_path if render else None
        if path is not None and path.is_file() and is_within(path, settings.exports_dir):
            st.video(str(path))
            st.download_button(
                "Save the video file",
                path.read_bytes(),
                file_name=path.name,
                mime="video/mp4",
                icon=":material/download:",
                width="stretch",
                key=f"up-tt-save-{pid}",
            )
            st.caption("Or drag it from this folder")
            st.code(str(path), language="text", wrap_lines=True)
        else:
            st.warning("The exported video is missing. Export this Short again.")
        if not publishing.export_checks(project, render)[2]:
            _export_again(pid)
    with form_col:
        text = st.text_area(
            "Caption (TikTok has no separate title)",
            tt.caption(draft.title, draft.description, draft.hashtags),
            height=260,
            key=key,
        )
        used = tt.length(text)
        st.caption(f"{used}/{tt.CAPTION_MAX}")
        if used > tt.CAPTION_MAX:
            st.error("The caption is too long for TikTok. Shorten it.")
        else:
            st.caption("Copy it with the button in the corner of this box")
            st.code(text or "(empty)", language="text", wrap_lines=True)
        credit = rights.attribution_text.strip()
        if rights.attribution_required == "yes" and credit and credit not in text:
            st.warning(
                f"Credit is required. Add this line to the caption: {escape_markdown(credit)}"
            )
        st.markdown(
            "1. Save the video file.\n"
            "2. Copy the caption.\n"
            "3. Open TikTok's upload page, check the signed-in account, add the file and paste "
            "the caption.\n"
            "4. Choose who can watch, check the settings, then press **Post** there."
        )
        st.link_button(
            "Open TikTok upload page", tt.UPLOAD_URL, type="primary", icon=":material/open_in_new:"
        )
        st.caption(
            f"Saved rights status of the source video: {rights.label}. Rights are not verified "
            "by the studio."
        )


def _channel(service: QuickUploadService) -> tuple[str, str] | None:
    """The destination channel, read from YouTube once per visit."""
    if CHANNEL_KEY not in st.session_state:
        try:
            st.session_state[CHANNEL_KEY] = service.youtube.client().channel()
        except IftyEditsError as exc:
            notify.error(f"Could not read your YouTube channel. {exc}")
            st.caption("Your YouTube channel has not been read.")
            st.button("Try again", key="up-channel-retry")
            return None
    found: tuple[str, str] = st.session_state[CHANNEL_KEY]
    return found


with closing(open_database(settings.db_path)) as conn:
    youtube = build_youtube_service(settings, conn)
    service = QuickUploadService(youtube)
    publishing = service.publishing
    projects = {
        p.id: p
        for p in ShortRepository(conn).list_projects()
        if publishing.latest_export(p.id) is not None
    }
    if not projects:
        st.markdown(
            theme.empty_state(
                "Nothing to upload yet",
                "Open Home, produce a Short, then come back here.",
            ),
            unsafe_allow_html=True,
        )
        st.stop()
    where = st.radio("Upload to", ["YouTube", "TikTok"], horizontal=True, key="up-where")
    if where == "TikTok":
        _tiktok(service, _pick(projects))
        st.stop()
    state = youtube.connection()
    if not (state.configured and state.connected):
        st.session_state.pop(CHANNEL_KEY, None)
        youtube_panel.connection_card(settings)
        st.stop()

    project = _pick(projects)
    pid = project.id
    youtube_panel.latest_upload(settings, pid)
    records = youtube.records(pid)
    if records and records[0].status in (yt.APPROVED, yt.UPLOADING):
        st.caption("Choose another Short above to prepare the next one.")
        st.stop()

    channel = _channel(service)
    render = publishing.latest_export(pid)
    keys = _text_keys(pid)
    watch.control(settings, pid, "up")
    _ai_button(publishing, pid, "Write title, description and tags with AI (words only)", keys)
    defaults = service.defaults(pid)
    stored = publishing.metadata(pid)
    settings_saved = publishing.choices(pid)[0]
    outdated = not publishing.export_checks(project, render)[2]

    form_col, video_col = st.columns([5, 3], gap="large")
    with video_col, st.container(border=True):
        path = render.output_path if render else None
        if path is not None and path.is_file() and is_within(path, settings.exports_dir):
            st.video(str(path))
            st.caption("Filename")
            st.markdown(escape_markdown(path.name))
            if render is not None:
                checked = render
                reviewer = QualityReviewService(youtube.conn, settings)
                audio_panel.show(
                    f"up-audio-{pid}-{checked.id}",
                    load=lambda: reviewer.load_audio(checked.id),
                    run=lambda: reviewer.run_audio(checked),
                )
                picture_panel.show(
                    f"up-picture-{pid}-{checked.id}",
                    load=lambda: reviewer.load_picture(checked.id),
                    run=lambda: reviewer.run_picture(checked),
                )
        else:
            st.warning("The exported video is missing. Export this Short again.")
        if outdated:
            _export_again(pid)
        if channel:
            st.caption("Channel")
            st.markdown(f"**{escape_markdown(channel[1])}**")
            st.caption(channel[0])
            if youtube.channel_problem(*channel):
                st.error("This is not your channel. See Still needed below.")

    with form_col:
        st.markdown("### Details")
        title_key, desc_key, hash_key, tags_key = keys
        title = st.text_input("Title", defaults.title, max_chars=md.TITLE_MAX, key=title_key)
        ideas = [t.text for t in stored.metadata.titles] if stored else []
        if ideas:
            st.pills(
                "Title ideas",
                ideas,
                key=f"up-idea-{pid}",
                on_change=_use_idea,
                args=(f"up-idea-{pid}", title_key),
            )
        description = st.text_area("Description", defaults.description, height=140, key=desc_key)

        thumbnail = _thumbnail_box(
            build_thumbnail_service(settings, conn),
            pid,
            project.config.duration_s,
            settings_saved.get("thumbnail", ""),
        )

        st.markdown("### Audience")
        audiences = [k for k in rd.AUDIENCES if k]
        chosen = settings_saved.get("audience")
        audience = st.radio(
            "Is this video made for kids?",
            audiences,
            index=audiences.index(chosen) if chosen in audiences else None,
            format_func=lambda k: AUDIENCE_LABELS[k],
            key=f"up-aud-{pid}",
        )

        st.markdown("### Visibility")
        planned = settings_saved.get("visibility")
        visibility = st.radio(
            "Visibility",
            list(yt.ALLOWED_VISIBILITY),
            # Public is never preselected, even when it was saved: it is chosen for each upload
            index=yt.ALLOWED_VISIBILITY.index("unlisted" if planned == "unlisted" else "private"),
            format_func=lambda k: rd.VISIBILITIES[k],
            captions=[VISIBILITY_NOTES[k] for k in yt.ALLOWED_VISIBILITY],
            key=f"up-vis-{pid}",
        )
        if visibility == "public":
            st.warning(youtube_panel.PUBLIC_WARNING)

        with st.expander("Show more: hashtags, tags and category"):
            hashtags = st.text_input("Hashtags", " ".join(defaults.hashtags), key=hash_key)
            tags = st.text_area(
                "Tags (separate with commas)", ", ".join(defaults.tags), height=100, key=tags_key
            )
            st.caption(f"{len(tags)}/{yt.TAGS_MAX_CHARS}")
            categories = list(yt.CATEGORIES)
            suggested = stored.metadata.youtube_category if stored else ""
            start = (
                settings_saved.get("category")
                or yt.category_id_for(suggested)
                or yt.DEFAULT_CATEGORY_ID
            )
            category = st.selectbox(
                "Category",
                categories,
                index=categories.index(start) if start in categories else 0,
                format_func=lambda k: yt.CATEGORIES[k],
                key=f"up-cat-{pid}",
            )

        again = False
        if any(r.status == yt.UPLOADED for r in records):
            again = st.checkbox(
                "Upload again even if this exact video was uploaded before",
                key=f"up-again-{pid}-{render.id if render else 0}",
            )

    qc_confirmed = youtube_panel.qc_checklist(f"up-qc-{pid}")
    choices = Choices(
        title=title,
        description=description,
        hashtags=tuple(hashtags.split()),
        tags=tuple(t.strip() for t in tags.replace("\n", ",").split(",") if t.strip()),
        category=category,
        audience=audience or "",
        visibility=visibility or "",
        upload_again=again,
        thumbnail=thumbnail,
        qc_confirmed=qc_confirmed,
    )
    try:
        plan = service.plan(pid, choices, channel)
    except (IftyEditsError, OSError) as exc:
        notify.error(exc)
        st.caption("The upload cannot be prepared yet.")
        st.stop()

    details = plan.details
    if details is not None:
        st.markdown("#### Exactly what will be sent")
        st.table(
            {
                "Channel": f"{details.channel_title} ({details.channel_id})",
                "Video file": f"{details.file_name} · {human_size(details.file_size)}",
                "Title": details.title,
                "Visibility": rd.VISIBILITIES.get(details.visibility, "Not chosen"),
                "Made for kids": rd.AUDIENCES.get(choices.audience, "Not chosen yet"),
                "Category": yt.CATEGORIES.get(details.category_id, details.category_id),
                "Search tags": ", ".join(details.tags) or "none",
                "Thumbnail": (
                    f"{details.thumbnail_name} · {human_size(details.thumbnail_size)}"
                    if details.thumbnail_name
                    else "none"
                ),
            }
        )
        if details.thumbnail_name:
            picture = thumbnail_path(settings, pid, details.thumbnail_name)
            if picture is not None:
                st.image(str(picture), width=180)
            st.caption(f"SHA-256 of the thumbnail: {details.thumbnail_sha256}")
        st.caption("SHA-256 of the video file")
        st.code(details.file_sha256, language="text", wrap_lines=True)
        st.caption("Description as sent")
        st.code(details.description or "(empty)", language="text", wrap_lines=True)

    if plan.problems:
        st.info("**Still needed**\n\n" + "\n".join(f"- {p}" for p in plan.problems))

    st.markdown(CONFIRMATION)
    st.caption(
        f"Saved rights status of the source video: {publishing.rights(project.video_id).label}."
    )
    shown_key = f"up-shown-{pid}"
    shown = str(st.session_state.get(shown_key, ""))
    if st.button(
        "Approve and upload",
        type="primary",
        icon=":material/cloud_upload:",
        disabled=bool(plan.problems) or bool(rd.missing_qc(qc_confirmed)),
        key=f"up-approve-{pid}",
    ):
        try:
            with st.spinner("Checking everything again..."):
                service.submit(pid, choices, channel, shown)
        except (IftyEditsError, OSError) as exc:
            st.session_state.pop(CHANNEL_KEY, None)
            st.session_state[shown_key] = plan.fingerprint
            notify.error(exc)
        else:
            st.session_state.pop(shown_key, None)
            st.session_state["yt-ok"] = "Approved. The upload is queued; keep the studio running."
            st.rerun()
    else:
        st.session_state[shown_key] = plan.fingerprint
    st.caption("This button approves exactly the details above.")
