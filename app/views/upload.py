"""Upload: one screen per Short, then one approval. Private or Unlisted only."""

from __future__ import annotations

from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import metadata as md
from iftyedits.core import readiness as rd
from iftyedits.core import rights as rt
from iftyedits.core import thumbnails as th
from iftyedits.core import youtube as yt
from iftyedits.core.errors import IftyEditsError
from iftyedits.core.rights import Rights
from iftyedits.services.quick_upload import STATEMENT, Choices, QuickUploadService, rights_confirmed
from iftyedits.services.thumbnails import ThumbnailService, build_thumbnail_service
from iftyedits.services.youtube_upload import build_youtube_service
from iftyedits.storage.db import open_database
from iftyedits.storage.originals import is_within
from iftyedits.storage.shorts import ShortRepository
from iftyedits.storage.thumbnails import thumbnail_path
from iftyedits.ui import chrome, notify, theme, youtube_panel
from iftyedits.ui.formatting import escape_markdown, human_size
from iftyedits.ui.shorts import clock

settings = Settings.from_env()
CHANNEL_KEY = "up-channel"
AUDIENCE_LABELS = {
    "for_kids": "Yes, it's made for kids",
    "not_for_kids": "No, it's not made for kids",
}
VISIBILITY_NOTES = {
    "private": "Only you can watch the video",
    "unlisted": "Anyone with the link can watch the video",
}

st.markdown(
    theme.hero("Upload Short", "Check the details, then approve. Private or Unlisted only."),
    unsafe_allow_html=True,
)


def _rights_fields(video_id: int, saved: Rights) -> tuple[Rights, bool, bool]:
    """The few rights questions needed once per source video.

    Returns the record, whether the owner ticked it as accurate, and whether a status was chosen.
    """
    keys = list(rt.STATUSES)
    key = f"up-r-{video_id}"
    status = st.selectbox(
        "May you use this video?",
        keys,
        index=keys.index(saved.status) if rights_confirmed(saved) else None,
        format_func=lambda k: rt.STATUSES[k],
        placeholder="Choose one",
        key=f"{key}-status",
    )
    left, right = st.columns(2)
    title = left.text_input("Source title", saved.source_title, key=f"{key}-title")
    creator = right.text_input("Creator / channel", saved.creator, key=f"{key}-creator")
    link = st.text_input("Source link", saved.source_url, key=f"{key}-link")
    evidence = saved.evidence
    if status in rt.EVIDENCE_REQUIRED:
        evidence = st.text_area(
            "Evidence (the message, license or link that allows it)",
            saved.evidence,
            key=f"{key}-evidence",
        )
    credit = st.text_input(
        "Credit line (optional, added to the description)",
        saved.attribution_text,
        key=f"{key}-credit",
    )
    confirmed = st.checkbox(
        "These rights details are accurate. This applies to every Short from this video.",
        key=f"{key}-confirm",
    )
    st.caption(rt.NOT_LEGAL_ADVICE)
    return (
        Rights(
            status=status or rt.UNKNOWN,
            source_type=saved.source_type,
            source_title=title,
            creator=creator,
            source_url=link,
            source_id=saved.source_id,
            owner=saved.owner,
            license_type=saved.license_type,
            license_url=saved.license_url,
            evidence=evidence,
            permission_notes=saved.permission_notes,
            attribution_required=saved.attribution_required,
            attribution_text=credit,
            commercial_use=saved.commercial_use,
            derivatives_allowed=saved.derivatives_allowed,
            expires_on=saved.expires_on,
        ),
        confirmed and status is not None,
        status is not None,
    )


def _text_keys(project_id: int) -> tuple[str, str, str, str]:
    """Widget keys of the title, description, hashtags and tags."""
    return (
        f"up-title-{project_id}",
        f"up-desc-{project_id}",
        f"up-hash-{project_id}",
        f"up-tags-{project_id}",
    )


def _use_idea(idea_key: str, title_key: str) -> None:
    if st.session_state.get(idea_key):
        st.session_state[title_key] = st.session_state[idea_key]


def _use_suggestion(choice_key: str, prompt_key: str) -> None:
    chosen = st.session_state.get(choice_key)
    if chosen:
        st.session_state[prompt_key] = th.SUGGESTIONS.get(chosen, chosen)


def _thumbnail_box(maker: ThumbnailService, project_id: int, length_s: float, saved: str) -> str:
    """Make and choose the thumbnail. Returns the chosen name, empty for none."""
    st.markdown("### Thumbnail")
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
        labels[name] = f"{number} ({'Gemini' if name.startswith('gemini') else 'free'})"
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
    state = youtube.connection()
    if not (state.configured and state.connected):
        st.session_state.pop(CHANNEL_KEY, None)
        youtube_panel.connection_card(settings)
        st.stop()

    ids = list(projects)
    if st.session_state.get(chrome.UPLOAD_PROJECT_KEY) not in ids:
        st.session_state[chrome.UPLOAD_PROJECT_KEY] = ids[0]
    pid: int = st.selectbox(
        "Short",
        ids,
        format_func=lambda i: (
            f"{projects[i].title} · {clock(projects[i].config.start_s)} to "
            f"{clock(projects[i].config.end_s)}"
        ),
        key=chrome.UPLOAD_PROJECT_KEY,
    )
    project = projects[pid]
    youtube_panel.latest_upload(settings, pid)
    records = youtube.records(pid)
    if records and records[0].status in (yt.APPROVED, yt.UPLOADING):
        st.caption("Choose another Short above to prepare the next one.")
        st.stop()

    channel = _channel(service)
    render = publishing.latest_export(pid)
    keys = _text_keys(pid)
    if publishing.model is not None and st.button(
        "Write title, description and tags with AI",
        icon=":material/auto_awesome:",
        key=f"up-ai-{pid}",
        help="Sends the clip's transcript to your AI model. Replaces the text below.",
    ):
        with st.spinner("Writing..."):
            result = publishing.generate_metadata(pid)
        if result.ok:
            for widget in keys:
                st.session_state.pop(widget, None)
            st.rerun()
        notify.error(result.message)
    elif publishing.model is None:
        st.caption("Connect AI on Home for better titles.")
    defaults = service.defaults(pid)
    stored = publishing.metadata(pid)
    saved_rights = publishing.rights(project.video_id)
    settings_saved, ack_saved = publishing.choices(pid)

    form_col, video_col = st.columns([5, 3], gap="large")
    with video_col, st.container(border=True):
        path = render.output_path if render else None
        if path is not None and path.is_file() and is_within(path, settings.exports_dir):
            st.video(str(path))
            st.caption("Filename")
            st.markdown(escape_markdown(path.name))
        else:
            st.warning("The exported video is missing. Export this Short again.")
        if channel:
            st.caption("Channel")
            st.markdown(f"**{escape_markdown(channel[1])}**")
            st.caption(channel[0])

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
        hashtags = st.text_input("Hashtags", " ".join(defaults.hashtags), key=hash_key)

        thumbnail = _thumbnail_box(
            build_thumbnail_service(settings, conn),
            pid,
            project.config.duration_s,
            settings_saved.get("thumbnail", ""),
        )

        st.markdown("#### Audience")
        audiences = [k for k in rd.AUDIENCES if k]
        chosen = settings_saved.get("audience")
        audience = st.radio(
            "Is this video made for kids?",
            audiences,
            index=audiences.index(chosen) if chosen in audiences else None,
            format_func=lambda k: AUDIENCE_LABELS[k],
            key=f"up-aud-{pid}",
        )

        with st.expander("Show more: tags and category"):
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

        st.markdown("#### Source rights")
        change = True
        if rights_confirmed(saved_rights):
            st.write(f"{saved_rights.label} · you confirmed this on {saved_rights.reviewed_on}.")
            change = st.checkbox(
                "Change the rights for this video", key=f"up-r-change-{project.video_id}"
            )
        new_rights: Rights | None = None
        rights_ok = False
        status_chosen = True
        if change:
            new_rights, rights_ok, status_chosen = _rights_fields(project.video_id, saved_rights)
        status = new_rights.status if new_rights else saved_rights.status
        ack = False
        if status_chosen and status in rt.UNVERIFIED:
            ack = st.checkbox(
                "I understand the rights for this source are not verified, and I accept "
                "responsibility for that.",
                value=ack_saved,
                key=f"up-ack-{pid}",
            )

        st.markdown("### Visibility")
        planned = settings_saved.get("visibility")
        visibility = st.radio(
            "Visibility",
            list(yt.ALLOWED_VISIBILITY),
            index=yt.ALLOWED_VISIBILITY.index(planned) if planned in yt.ALLOWED_VISIBILITY else 0,
            format_func=lambda k: rd.VISIBILITIES[k],
            captions=[VISIBILITY_NOTES[k] for k in yt.ALLOWED_VISIBILITY],
            key=f"up-vis-{pid}",
        )
        st.caption("Make it public later in YouTube Studio.")

        st.markdown("### Checks")
        file_key = f"{pid}-{render.id if render else 0}"
        reviewed = st.checkbox(STATEMENT, key=f"up-reviewed-{file_key}")
        again = False
        if any(r.status == yt.UPLOADED for r in records):
            again = st.checkbox(
                "Upload again even if this exact video was uploaded before",
                key=f"up-again-{file_key}",
            )

    choices = Choices(
        title=title,
        description=description,
        hashtags=tuple(hashtags.split()),
        tags=tuple(t.strip() for t in tags.replace("\n", ",").split(",") if t.strip()),
        category=category,
        rights=new_rights,
        rights_confirmed=rights_ok,
        rights_ack=ack,
        audience=audience or "",
        visibility=visibility or "",
        reviewed=reviewed,
        upload_again=again,
        thumbnail=thumbnail,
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

    shown_key = f"up-shown-{pid}"
    shown = str(st.session_state.get(shown_key, ""))
    if st.button(
        "Approve and upload",
        type="primary",
        icon=":material/cloud_upload:",
        disabled=bool(plan.problems),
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
