"""Upload: one screen per Short, then one approval. Private or Unlisted only."""

from __future__ import annotations

from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core import metadata as md
from iftyedits.core import readiness as rd
from iftyedits.core import rights as rt
from iftyedits.core import youtube as yt
from iftyedits.core.errors import IftyEditsError
from iftyedits.core.rights import Rights
from iftyedits.services.quick_upload import STATEMENT, Choices, QuickUploadService, rights_confirmed
from iftyedits.services.youtube_upload import build_youtube_service
from iftyedits.storage.db import open_database
from iftyedits.storage.originals import is_within
from iftyedits.storage.shorts import ShortRepository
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
            }
        )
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
