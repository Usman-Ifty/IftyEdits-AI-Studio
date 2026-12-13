"""Short editor: set the time, the view and the captions of one Short, then export it."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from math import ceil
from typing import Any

import streamlit as st
from PIL import Image

from iftyedits.adapters.faces import load_face_detector
from iftyedits.adapters.short_render import crop_guide, framed_still
from iftyedits.config import Settings
from iftyedits.core.captions import CaptionCue, clean_text
from iftyedits.core.errors import IftyEditsError, ShortConfigError
from iftyedits.core.framing import position_at
from iftyedits.core.models import JobStatus
from iftyedits.core.shorts import (
    CAPTION_PRESETS,
    CAPTIONS_SPOKEN,
    LAYOUT_CROP,
    LAYOUT_SPLIT,
    MANUAL_PREFIX,
    MAX_CLIP_S,
    MAX_VIEW_CHANGES,
    MIN_CLIP_S,
    MIN_VIEW_CHANGE_S,
    SAFE_BOTTOM,
    SAFE_TOP,
    SPLIT_CAPTION_POSITION,
    AudioSettings,
    CaptionStyle,
    OutputSettings,
    PolishSettings,
    ShortConfig,
    ViewChange,
    apply_layout,
    compute_crop,
    layout_captions,
    view_at,
)
from iftyedits.pipeline.jobs import JobQueue
from iftyedits.services.shorts import ShortService, build_short_service
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.db import open_database
from iftyedits.storage.shorts import (
    KIND_EXPORT,
    KIND_PREVIEW,
    ShortRender,
    ShortRepository,
)
from iftyedits.storage.videos import VideoRepository
from iftyedits.ui import chrome, notify
from iftyedits.ui.formatting import human_size
from iftyedits.ui.shorts import (
    CAPTION_LANGUAGE_LABELS,
    CAPTION_PRESET_LABELS,
    LAYOUT_LABELS,
    QUALITY_LABELS,
    SIZE_LABELS,
    VIEW_CHANGE_LABELS,
    clock,
    render_row,
)

settings = Settings.from_env()

chrome.heading("Edit Short")


def _service(conn: object) -> ShortService:
    return build_short_service(settings, conn)  # type: ignore[arg-type]


def _flash(kind: notify.Kind, text: str) -> None:
    st.session_state.setdefault("flash-editor", []).append((kind, text))


def _show_flash() -> None:
    for kind, text in st.session_state.pop("flash-editor", []):
        notify.show(kind, text)


# ----------------------------------------------------------------------------- selection

with closing(open_database(settings.db_path)) as conn:
    videos = [
        v
        for v in VideoRepository(conn).list_recent()
        if ClipRepository(conn).current(v.id) is not None
    ]
    analyses = ClipRepository(conn).current_by_video()
    candidates_by_video = {v.id: ClipRepository(conn).candidates(analyses[v.id].id) for v in videos}
    # the owner's own moments first, then the suggestions
    choices_by_video = {
        v.id: [
            (f"★ {p.title}  ({clock(p.original_start_s)})", p.candidate_key)
            for p in ShortRepository(conn).list_projects(v.id)
            if p.candidate_key.startswith(MANUAL_PREFIX)
        ]
        + [(f"#{c.rank}  {c.title}", c.key) for c in candidates_by_video[v.id]]
        for v in videos
    }

if not videos:
    st.info("No clips yet. Make Shorts on the Home page first.")
    chrome.halt()

video_labels = {f"#{v.id}  {v.original_filename}": v for v in videos}
target = st.session_state.pop("editor-target", None)
if target is not None:
    wanted_video, wanted_key = target
    for label, v in video_labels.items():
        if v.id == wanted_video:
            st.session_state["editor-video"] = label
    for label, key in choices_by_video.get(wanted_video, []):
        if key == wanted_key:
            st.session_state[f"editor-clip-{wanted_video}"] = label
pick_video, pick_clip = st.columns(2)
video = video_labels[pick_video.selectbox("Video", list(video_labels), key="editor-video")]
clip_keys = dict(choices_by_video[video.id])
if not clip_keys:
    st.info("No clips in this video.")
    chrome.halt()
clip_key = clip_keys[pick_clip.selectbox("Clip", list(clip_keys), key=f"editor-clip-{video.id}")]

try:
    with closing(open_database(settings.db_path)) as conn:
        service = _service(conn)
        project = service.open_project(video.id, clip_key)
        info = service.source_info(video.id)
except IftyEditsError as exc:
    notify.error(exc)
    chrome.halt()

pid = project.id
_show_flash()


def k(name: str) -> str:
    """Widget key that belongs to this project only, so clips never share settings."""
    return f"ed{pid}-{name}"


def _anchor_of(ss: Any) -> tuple[Any, ...]:
    """What a moving path was made for: the crop slider and the clip range."""
    return (ss.get(k("crop")), ss.get(k("start")), ss.get(k("end")))


def active_path(ss: Any) -> tuple[tuple[float, float], ...]:
    """The moving crop path, or nothing once the crop or range was changed by hand."""
    path = ss.get(k("path")) or []
    if not path or ss.get(k("path-anchor")) != _anchor_of(ss):
        return ()
    return tuple((float(t), float(p)) for t, p in path)


CAM_KEYS = ("cam-x", "cam-y", "cam-w", "cam-h")
NO_CAM_BOX = (70.0, 0.0, 30.0, 35.0)
"""Starting sliders (percent) when the user adds a face camera box by hand: top right."""


def facecam_from(ss: Any) -> tuple[float, float, float, float] | None:
    """The face camera box shown in the widgets, as fractions; only the split layout has one."""
    if ss.get(k("layout")) != LAYOUT_SPLIT:
        return None
    x, y, w, h = (float(ss.get(k(n), d)) for n, d in zip(CAM_KEYS, NO_CAM_BOX, strict=True))
    w, h = min(w, 100.0 - x), min(h, 100.0 - y)  # a box never runs past the picture
    return (round(x / 100, 4), round(y / 100, 4), round(w / 100, 4), round(h / 100, 4))


def set_facecam(
    box: tuple[float, float, float, float] | None,
    reach: tuple[float, float, float, float] | None = None,
    side: tuple[float, float, float, float] | None = None,
) -> None:
    """Show a face camera box in the widgets, with how far it grows and any other camera."""
    st.session_state[k("reach")] = reach
    st.session_state[k("side")] = side
    shown = NO_CAM_BOX if box is None else tuple(round(v * 100, 2) for v in box)
    for name, value in zip(CAM_KEYS, shown, strict=True):
        st.session_state[k(name)] = float(value)
    st.session_state[k("cam-set")] = box is not None


def forget_measured() -> None:
    """A box moved by hand no longer matches what was measured around the found one."""
    st.session_state[k("reach")] = None
    st.session_state[k("side")] = None


def search_facecam() -> None:
    """Look for the speaker's camera in the saved clip range and show what was found."""
    try:
        with closing(open_database(settings.db_path)) as conn:
            camera = _service(conn).find_facecam(pid)
    except IftyEditsError as exc:
        _flash("error", str(exc))
        return
    if camera is None:
        _flash("info", "No camera found. Use Move camera box.")
        return
    set_facecam(camera.box, camera.reach, camera.side)
    _flash("success", "Camera found.")


def on_layout() -> None:
    """First switch to the split layout looks for the face camera; captions move with it."""
    ss = st.session_state
    layout = ss[k("layout")]
    if layout == LAYOUT_SPLIT and not ss.get(k("cam-set"), False):
        search_facecam()
    style = CaptionStyle(preset=ss.get(k("preset"), "classic"), position=ss.get(k("pos"), 0.68))
    ss[k("pos")] = round(layout_captions(style, layout).position, 2)
    show_usual_view()


NEW_CHANGE_S = 5.0
"""How long a new view change lasts until the owner sets its end."""


def clip_range(ss: Any) -> tuple[float, float]:
    """Start and end of the Short as the widgets show them."""
    return (
        float(ss.get(k("start"), project.config.start_s)),
        float(ss.get(k("end"), project.config.end_s)),
    )


def show_change(change: dict[str, Any], edge: str = "") -> None:
    """Move the preview inside this stretch, so an edit to it is seen at once.

    ``edge`` ("start" or "end") shows the first or last moment, for a time that was just moved.
    """
    ss = st.session_state
    start, end = clip_range(ss)
    first = round(max(change["start"] - start, 0.0), 3)
    last = round(min(change["end"], end) - start, 3)
    if first >= last:
        return
    opening = ceil(first * 2) / 2  # the preview slider moves in half seconds
    closing_moment = max(opening, (ceil(last * 2) - 1) / 2)
    at = ss.get(k("at"))
    if edge == "end":
        ss[k("at")] = float(closing_moment)
    elif edge == "start" or at is None or not first <= at < last:
        ss[k("at")] = float(min(opening, round(end - start, 1)))


def shown_range(ss: Any, change: dict[str, Any]) -> tuple[float, float]:
    """The part of a view change inside the Short, in seconds from the start of the Short."""
    start, end = clip_range(ss)
    length = round(end - start, 1)
    low, high = (min(max(round(change[f] - start, 1), 0.0), length) for f in ("start", "end"))
    return float(low), float(high)


def show_usual_view() -> None:
    """Move the preview off any view change, so an edit to the usual view is seen at once."""
    ss = st.session_state
    start, end = clip_range(ss)
    changes: list[dict[str, Any]] = ss.get(k("changes"), [])

    def changed(at: float) -> bool:
        return any(c["start"] <= start + at < c["end"] for c in changes)

    now = ss.get(k("at"), 0.0)
    if not changed(now):
        return
    free = [n / 2 for n in range(int((end - start) * 2) + 1) if not changed(n / 2)]
    if free:
        ss[k("at")] = float(min(free, key=lambda t: abs(t - now)))


def stored_change(ident: int, change: ViewChange) -> dict[str, Any]:
    """The widget form of one view change; times stay source-video seconds."""
    return {
        "id": ident,
        "start": change.start_s,
        "end": change.end_s,
        "layout": change.layout,
        "position": round(change.position * 100),
    }


def view_changes_from(ss: Any) -> tuple[ViewChange, ...]:
    """The view changes shown in the widgets (not yet validated)."""
    return tuple(
        ViewChange(c["start"], c["end"], c["layout"], c["position"] / 100)
        for c in ss.get(k("changes"), [])
    )


def on_change_field(ident: int, field: str) -> None:
    """Copy one edited widget of a view change into the list."""
    ss = st.session_state
    value = ss[k(f"vc-{ident}-{field}")]
    if field in ("start", "end"):
        value = round(clip_range(ss)[0] + float(value), 3)
    for change in ss[k("changes")]:
        if change["id"] == ident:
            change[field] = value
            show_change(change, field if field in ("start", "end") else "")


def on_change_range(ident: int) -> None:
    """Copy a moved time frame slider into the change and preview the end that moved."""
    ss = st.session_state
    low, high = (float(v) for v in ss[k(f"vc-{ident}-range")])
    start, end = clip_range(ss)
    length = round(end - start, 1)
    for change in ss[k("changes")]:
        if change["id"] != ident:
            continue
        old_low, old_high = shown_range(ss, change)
        moved_start = abs(low - old_low) > 0.01
        moved_end = abs(high - old_high) > 0.01
        if high - low < MIN_VIEW_CHANGE_S:  # the handles met: keep the shortest stretch
            if moved_start:
                low = min(low, length - MIN_VIEW_CHANGE_S)
                high = low + MIN_VIEW_CHANGE_S
                moved_end = True
            else:
                high = max(high, MIN_VIEW_CHANGE_S)
                low = high - MIN_VIEW_CHANGE_S
                moved_start = True
        # a side that was not touched keeps its time, even outside the Short
        if moved_start:
            change["start"] = round(start + low, 3)
        if moved_end:
            change["end"] = round(start + high, 3)
        if moved_start or moved_end:
            show_change(change, "start" if moved_start else "end")


def on_remove_change(ident: int) -> None:
    ss = st.session_state
    ss[k("changes")] = [c for c in ss[k("changes")] if c["id"] != ident]


def on_add_change() -> None:
    """A new view change starting at the previewed moment, or after the change covering it."""
    ss = st.session_state
    start, end = clip_range(ss)
    changes: list[dict[str, Any]] = ss.get(k("changes"), [])
    first = start + float(ss.get(k("at"), 0.0))
    for change in sorted(changes, key=lambda c: c["start"]):
        if change["start"] <= first < change["end"]:
            first = change["end"]
    later = [c["start"] for c in changes if c["start"] >= first]
    last = min([first + NEW_CHANGE_S, end, *later])
    if last - first < MIN_VIEW_CHANGE_S:
        _flash("info", "No room here. Move the preview to another moment.")
        return
    ident = ss.get(k("next-change"), 0)
    ss[k("next-change")] = ident + 1
    added = ViewChange(round(first, 3), round(last, 3), position=ss.get(k("crop"), 50) / 100)
    ss[k("changes")] = [*changes, stored_change(ident, added)]
    ss[k("at")] = float(min(round((first - start) * 2) / 2, round(end - start, 1)))


def view_change_controls() -> None:
    """The list of stretches shown differently, each with its time, view and place."""
    ss = st.session_state
    st.markdown("**Change the view for part of this Short**")
    start, end = clip_range(ss)
    changes: list[dict[str, Any]] = ss.get(k("changes"), [])
    for change in sorted(changes, key=lambda c: c["start"]):
        ident = change["id"]
        names = {f: k(f"vc-{ident}-{f}") for f in ("range", "start", "end", "layout", "position")}
        # times are shown from the start of the Short, which may have moved since the last run
        ss[names["start"]] = round(change["start"] - start, 1)
        ss[names["end"]] = round(change["end"] - start, 1)
        ss[names["layout"]] = change["layout"]
        ss[names["position"]] = change["position"]
        low, high = shown_range(ss, change)
        if low < high:
            ss[names["range"]] = (low, high)
        with st.container(border=True):
            if low < high:
                st.slider(
                    "Time frame (s)",
                    0.0,
                    float(round(end - start, 1)),
                    step=0.1,
                    format="%.1f",
                    key=names["range"],
                    on_change=on_change_range,
                    args=(ident,),
                )
            c1, c2, c3 = st.columns([1, 1, 2])
            for column, field, label in ((c1, "start", "From (s)"), (c2, "end", "To (s)")):
                column.number_input(
                    label,
                    step=0.5,
                    format="%.1f",
                    key=names[field],
                    on_change=on_change_field,
                    args=(ident, field),
                )
            c3.selectbox(
                "Show",
                list(VIEW_CHANGE_LABELS),
                format_func=VIEW_CHANGE_LABELS.__getitem__,
                key=names["layout"],
                on_change=on_change_field,
                args=(ident, "layout"),
            )
            if change["layout"] == LAYOUT_CROP:
                st.slider(
                    "Move left or right",
                    0,
                    100,
                    key=names["position"],
                    on_change=on_change_field,
                    args=(ident, "position"),
                )
            if change["end"] <= start or change["start"] >= end:
                st.caption("Outside this Short, so it changes nothing.")
            st.button(
                "Remove", key=k(f"vc-{ident}-remove"), on_click=on_remove_change, args=(ident,)
            )
    st.button(
        "Change the view from the preview time",
        key=k("vc-add"),
        on_click=on_add_change,
        disabled=len(changes) >= MAX_VIEW_CHANGES,
    )


def load_widgets(config: ShortConfig) -> None:
    """Copy stored settings into this project's widget state."""
    st.session_state[k("start")] = round(config.start_s, 1)
    st.session_state[k("end")] = round(config.end_s, 1)
    st.session_state[k("crop")] = round(config.crop_position * 100)
    st.session_state[k("lang")] = config.caption_language
    st.session_state[k("path")] = [list(p) for p in config.crop_path]
    st.session_state[k("path-anchor")] = _anchor_of(st.session_state)
    st.session_state[k("layout")] = config.layout
    st.session_state[k("changes")] = [
        stored_change(index, change) for index, change in enumerate(config.view_changes)
    ]
    st.session_state[k("next-change")] = len(config.view_changes)
    set_facecam(config.facecam, config.facecam_reach, config.side_cam)
    c = config.captions
    st.session_state[k("cap-on")] = c.enabled
    st.session_state[k("preset")] = c.preset if c.preset in CAPTION_PRESETS else "classic"
    st.session_state[k("font")] = c.font_size
    st.session_state[k("tcolor")] = c.text_color
    st.session_state[k("ocolor")] = c.outline_color
    st.session_state[k("outline")] = c.outline_px
    st.session_state[k("bg")] = c.background
    st.session_state[k("hl")] = c.highlight
    st.session_state[k("hcolor")] = c.highlight_color
    st.session_state[k("bgop")] = c.background_opacity
    st.session_state[k("emph")] = c.emphasis
    st.session_state[k("ecolor")] = c.emphasis_color
    st.session_state[k("bold")] = c.bold
    st.session_state[k("align")] = c.align
    st.session_state[k("pos")] = round(c.position, 2)
    st.session_state[k("width")] = round(c.width_fraction, 2)
    st.session_state[k("lines")] = c.max_lines
    a, p = config.audio, config.polish
    st.session_state[k("keep")] = a.keep
    st.session_state[k("vol")] = a.volume_percent
    st.session_state[k("afi")] = a.fade_in_s
    st.session_state[k("afo")] = a.fade_out_s
    st.session_state[k("norm")] = a.normalize
    st.session_state[k("vfi")] = p.fade_in_s
    st.session_state[k("vfo")] = p.fade_out_s
    st.session_state[k("bright")] = p.brightness
    st.session_state[k("contrast")] = p.contrast
    st.session_state[k("sat")] = p.saturation
    st.session_state[k("size")] = config.output.size
    st.session_state[k("quality")] = config.output.quality
    for key in [x for x in st.session_state if str(x).startswith(k("text-"))]:
        del st.session_state[key]
    st.session_state[k("overrides")] = dict(config.text_overrides)


# Streamlit drops the value of a widget that was not drawn; keep the framing choices of the
# layout that is currently hidden.
for _name in ("crop", "cam-set", *CAM_KEYS):
    if k(_name) in st.session_state:
        st.session_state[k(_name)] = st.session_state[k(_name)]

if k("ready") not in st.session_state:
    load_widgets(project.config)
    st.session_state[k("ready")] = True


def on_preset() -> None:
    """Apply a caption preset's look to the style widgets."""
    values = CAPTION_PRESETS[st.session_state[k("preset")]]
    mapping = {
        "font_size": "font",
        "text_color": "tcolor",
        "outline_color": "ocolor",
        "outline_px": "outline",
        "background": "bg",
        "highlight": "hl",
        "highlight_color": "hcolor",
        "background_opacity": "bgop",
        "emphasis": "emph",
        "emphasis_color": "ecolor",
        "bold": "bold",
        "position": "pos",
        "width_fraction": "width",
        "max_lines": "lines",
    }
    for field, key in mapping.items():
        if field in values:
            st.session_state[k(key)] = values[field]
    if st.session_state.get(k("layout")) == LAYOUT_SPLIT:
        st.session_state[k("pos")] = SPLIT_CAPTION_POSITION


def on_reset_range() -> None:
    """Back to the AI-suggested start and end."""
    st.session_state[k("start")] = round(project.original_start_s, 1)
    st.session_state[k("end")] = round(project.original_end_s, 1)


def on_reset_frame() -> None:
    """Centre the crop (and drop any moving path)."""
    st.session_state[k("crop")] = 50
    st.session_state[k("path")] = []
    show_usual_view()


def on_reset_captions() -> None:
    """Default caption look and no corrected text."""
    defaults = replace(project.config, captions=CaptionStyle(), text_overrides={})
    load_widgets(apply_layout(defaults, defaults.layout, defaults.facecam))


def on_reset_all() -> None:
    """Everything back to the AI suggestion and default settings."""
    load_widgets(
        ShortConfig(
            start_s=round(project.original_start_s, 1),
            end_s=round(project.original_end_s, 1),
        )
    )


# ----------------------------------------------------------------------------- controls

left, right = st.columns([3, 2], gap="large")

with left:
    t_time, t_view, t_caps, t_more = st.tabs(
        ["Time", "View", "Captions", "Sound and quality"],
        key="editor-tab",
        on_change="rerun",
    )

    with t_time:
        c1, c2 = st.columns(2)
        c1.number_input(
            "Start (seconds)", 0.0, float(info.duration_s), step=0.5, format="%.1f", key=k("start")
        )
        c2.number_input(
            "End (seconds)", 0.0, float(info.duration_s), step=0.5, format="%.1f", key=k("end")
        )
        length = st.session_state.get(k("end"), 0.0) - st.session_state.get(k("start"), 0.0)
        st.caption(f"Length {length:.0f}s ({MIN_CLIP_S:.0f} to {MAX_CLIP_S:.0f}s)")
        st.button("Reset time", on_click=on_reset_range, key=k("rr"))

    with t_view:
        st.radio(
            "View",
            list(LAYOUT_LABELS),
            format_func=LAYOUT_LABELS.__getitem__,
            key=k("layout"),
            on_change=on_layout,
            label_visibility="collapsed",
        )
        geometry = compute_crop(info.width, info.height, st.session_state.get(k("crop"), 50) / 100)
        if st.session_state.get(k("layout")) == LAYOUT_SPLIT:
            st.button("Find speaker camera", key=k("fc"), on_click=search_facecam)
            with st.expander("Move camera box"):
                b1, b2 = st.columns(2)
                b1.slider("Left", 0.0, 95.0, step=0.1, key=k("cam-x"), on_change=forget_measured)
                b2.slider("Top", 0.0, 95.0, step=0.1, key=k("cam-y"), on_change=forget_measured)
                b3, b4 = st.columns(2)
                b3.slider("Width", 5.0, 100.0, step=0.1, key=k("cam-w"), on_change=forget_measured)
                b4.slider("Height", 5.0, 100.0, step=0.1, key=k("cam-h"), on_change=forget_measured)
        elif st.session_state.get(k("layout")) == LAYOUT_CROP and not geometry.is_full_frame:
            if settings.face_framing and load_face_detector(settings) is None:
                st.caption("Face model missing: `uv run iftyedits models download yunet`")
            if st.button("Follow faces", key=k("af")):
                with closing(open_database(settings.db_path)) as conn:
                    try:
                        found = _service(conn).suggest_path(pid)
                    except IftyEditsError as exc:
                        notify.error(exc)
                    else:
                        if found.method in ("follow", "steady"):
                            st.session_state[k("crop")] = round(found.keyframes[0][1] * 100)
                            st.session_state[k("path")] = (
                                [list(p) for p in found.keyframes] if found.moves else []
                            )
                            st.session_state[k("path-anchor")] = _anchor_of(st.session_state)
                        notify.info(found.note)
            st.slider("Left to right", 0, 100, key=k("crop"), on_change=show_usual_view)
            if active_path(st.session_state):
                st.caption("Moving with the speaker")
            st.button("Center", on_click=on_reset_frame, key=k("rf"))
        view_change_controls()

    with t_caps:
        st.checkbox("Show captions", key=k("cap-on"))
        l1, l2 = st.columns(2)
        l1.selectbox(
            "Language",
            list(CAPTION_LANGUAGE_LABELS),
            format_func=CAPTION_LANGUAGE_LABELS.__getitem__,
            key=k("lang"),
        )
        l2.selectbox(
            "Style",
            list(CAPTION_PRESETS),
            format_func=lambda n: CAPTION_PRESET_LABELS.get(n, n),
            key=k("preset"),
            on_change=on_preset,
        )
        s1, s2 = st.columns(2)
        s1.slider("Size", 28, 140, key=k("font"))
        s2.slider("Height on screen", float(SAFE_TOP), float(SAFE_BOTTOM), step=0.01, key=k("pos"))
        with st.expander("More style options"):
            s3, s4, s5 = st.columns(3)
            s3.color_picker("Text", key=k("tcolor"))
            s4.color_picker("Outline", key=k("ocolor"))
            s5.color_picker("Spoken word", key=k("hcolor"))
            st.checkbox("Highlight spoken word", key=k("hl"))
            e1, e2 = st.columns(2)
            e1.checkbox("Colour key words", key=k("emph"))
            e2.color_picker("Key words", key=k("ecolor"))
            st.checkbox("Bold", key=k("bold"))
            s6, s7 = st.columns(2)
            s6.selectbox(
                "Background",
                ["none", "box"],
                format_func=lambda v: "None" if v == "none" else "Dark box",
                key=k("bg"),
            )
            s7.selectbox(
                "Align", ["left", "center", "right"], format_func=str.capitalize, key=k("align")
            )
            w1, w2, w3 = st.columns(3)
            w1.slider("Outline width", 0, 20, key=k("outline"))
            w2.slider("Line width", 0.3, 0.88, step=0.01, key=k("width"))
            w3.slider("Lines", 1, 4, key=k("lines"))

    with t_more:
        if info.has_audio:
            st.checkbox("Sound on", key=k("keep"))
            a1, a2 = st.columns(2)
            a1.slider("Volume (%)", 0, 200, key=k("vol"))
            a2.checkbox("Even out loudness", key=k("norm"))
        else:
            st.caption("This video has no sound.")
        o1, o2 = st.columns(2)
        o1.selectbox("Size", list(SIZE_LABELS), format_func=SIZE_LABELS.__getitem__, key=k("size"))
        o2.selectbox(
            "Quality",
            list(QUALITY_LABELS),
            format_func=QUALITY_LABELS.__getitem__,
            key=k("quality"),
        )
        with st.expander("Fades and colour"):
            p1, p2 = st.columns(2)
            p1.slider("Picture fade in (s)", 0.0, 3.0, step=0.1, key=k("vfi"))
            p2.slider("Picture fade out (s)", 0.0, 3.0, step=0.1, key=k("vfo"))
            if info.has_audio:
                f1, f2 = st.columns(2)
                f1.slider("Sound fade in (s)", 0.0, 5.0, step=0.1, key=k("afi"))
                f2.slider("Sound fade out (s)", 0.0, 5.0, step=0.1, key=k("afo"))
            p3, p4, p5 = st.columns(3)
            p3.slider("Brightness", -0.3, 0.3, step=0.01, key=k("bright"))
            p4.slider("Contrast", 0.7, 1.4, step=0.01, key=k("contrast"))
            p5.slider("Saturation", 0.0, 2.0, step=0.05, key=k("sat"))
        st.button("Reset everything", on_click=on_reset_all, key=k("ra"))


def comparable(config: ShortConfig) -> str:
    """Settings rounded the way the widgets show them, to tell whether a video is out of date."""
    captions = replace(
        config.captions,
        position=round(config.captions.position, 2),
        width_fraction=round(config.captions.width_fraction, 2),
    )
    return replace(
        config,
        start_s=round(config.start_s, 1),
        end_s=round(config.end_s, 1),
        crop_position=round(config.crop_position * 100) / 100,
        captions=captions,
    ).to_json()


def collect() -> ShortConfig:
    """Settings as currently shown in the widgets (not yet validated).

    Streamlit forgets the state of widgets that were not drawn in a run (for example the
    audio controls of a silent video), so every read has a default.
    """
    ss = st.session_state

    def g(name: str, default: Any) -> Any:
        return ss.get(k(name), default)

    overrides: dict[int, str] = dict(g("overrides", {}))
    originals: dict[int, str] = g("orig", {})
    prefix = k("text-")
    for key in [x for x in ss if isinstance(x, str) and x.startswith(prefix)]:
        position = int(key[len(prefix) :])
        text = clean_text(str(ss[key]))
        if text and text != originals.get(position, text):
            overrides[position] = text
        else:
            overrides.pop(position, None)
    ss[k("overrides")] = overrides
    split = g("layout", LAYOUT_CROP) == LAYOUT_SPLIT
    return ShortConfig(
        start_s=float(g("start", project.config.start_s)),
        end_s=float(g("end", project.config.end_s)),
        crop_position=g("crop", 50) / 100,
        crop_path=() if split else active_path(ss),
        captions=CaptionStyle(
            enabled=bool(g("cap-on", True)),
            preset=g("preset", "classic"),
            font_size=int(g("font", 64)),
            text_color=g("tcolor", "#FFFFFF"),
            outline_color=g("ocolor", "#000000"),
            outline_px=int(g("outline", 6)),
            background=g("bg", "none"),
            background_opacity=float(g("bgop", 0.72)),
            highlight=bool(g("hl", False)),
            highlight_color=g("hcolor", "#FFD400"),
            emphasis=bool(g("emph", False)),
            emphasis_color=g("ecolor", "#FFD400"),
            bold=bool(g("bold", True)),
            align=g("align", "center"),
            position=float(g("pos", 0.68)),
            width_fraction=float(g("width", 0.86)),
            max_lines=int(g("lines", 2)),
        ),
        text_overrides=overrides,
        audio=AudioSettings(
            keep=bool(g("keep", True)),
            volume_percent=int(g("vol", 100)),
            fade_in_s=float(g("afi", 0.0)),
            fade_out_s=float(g("afo", 0.0)),
            normalize=bool(g("norm", False)),
        ),
        polish=PolishSettings(
            fade_in_s=float(g("vfi", 0.0)),
            fade_out_s=float(g("vfo", 0.0)),
            brightness=float(g("bright", 0.0)),
            contrast=float(g("contrast", 1.0)),
            saturation=float(g("sat", 1.0)),
        ),
        output=OutputSettings(size=g("size", "1080p"), quality=g("quality", "high")),
        layout=g("layout", LAYOUT_CROP),
        facecam=facecam_from(ss),
        facecam_reach=g("reach", None) if split else None,
        side_cam=g("side", None) if split else None,
        caption_language=g("lang", CAPTIONS_SPOKEN),
        view_changes=view_changes_from(ss),
    )


try:
    config = collect().validate(info.duration_s)
    problem = ""
except ShortConfigError as exc:
    config = project.config
    problem = str(exc)

# ----------------------------------------------------------------------------- captions text

cues: list[CaptionCue] = []
segments = []
waiting = False
if not problem:
    try:
        with closing(open_database(settings.db_path)) as conn:
            service = _service(conn)
            segments = service.caption_segments(video.id, config)
            cues = service.cues(video.id, config)
            waiting = (
                config.captions.enabled
                and service.translates(video.id, config)
                and not service.translation_path(video.id, config).is_file()
            )
    except IftyEditsError as exc:
        problem = str(exc)

with t_caps, st.expander(f"Fix caption words ({len(segments)} lines)"):
    if waiting:
        st.caption("English text appears after the first export.")
    elif not segments:
        st.caption("No speech in this clip.")
    originals = st.session_state.setdefault(k("orig"), {})
    for segment in segments:
        original = clean_text(segment.text)
        originals[segment.position] = original
        key = k(f"text-{segment.position}")
        if key not in st.session_state:
            st.session_state[key] = st.session_state[k("overrides")].get(segment.position, original)
        st.text_input(clock(segment.start_s), key=key)
    st.button("Reset captions", on_click=on_reset_captions, key=k("rc"))

# ----------------------------------------------------------------------------- preview

PICTURE = "Picture"
PLAY = "Play video"


def preview_videos(service: ShortService, wanted: str) -> tuple[list[ShortRender], bool]:
    """``(preview renders of these settings, newest first; whether one is ready or on its way)``."""
    service.sync_renders(pid)
    matching = [
        r for r in service.shorts.list_renders(pid, KIND_PREVIEW) if comparable(r.config) == wanted
    ]
    usable = any(r.active or playable(r) for r in matching)
    return matching, usable


def playable(render: ShortRender) -> bool:
    path = render.output_path
    return render.status == "succeeded" and path is not None and path.is_file()


def request_preview(config: ShortConfig) -> None:
    """Make a preview video of the shown settings, without saving them."""
    try:
        with closing(open_database(settings.db_path)) as conn:
            _service(conn).request_render(pid, KIND_PREVIEW, config=config)
    except IftyEditsError as exc:
        notify.error(exc)


def follow_changes(config: ShortConfig) -> None:
    """While the owner watches video, keep one being made for what the controls show now."""
    wanted = comparable(config)
    with closing(open_database(settings.db_path)) as conn:
        service = _service(conn)
        matching, usable = preview_videos(service, wanted)
        for render in service.shorts.list_renders(pid, KIND_PREVIEW):
            if render.active and comparable(render.config) != wanted:
                service.cancel_render(render.id)  # made for settings that changed since
    # a failed one is not repeated by itself; the owner can press Try again
    if not usable and not (matching and matching[0].status == "failed"):
        request_preview(config)


@st.fragment(run_every=2)
def play_preview(config: ShortConfig, at: float) -> None:
    """The preview video of these settings, or how far it is. Refreshed every two seconds."""
    with closing(open_database(settings.db_path)) as conn:
        service = _service(conn)
        matching, _ = preview_videos(service, comparable(config))
        queue = JobQueue(conn)
        ready = next((r for r in matching if playable(r)), None)
        active = next((r for r in matching if r.active), None)
        job = queue.get(active.job_id) if active and active.job_id is not None else None
        workers = queue.live_workers()
    if ready is not None and ready.output_path is not None:
        start = max(0, int(at) - 1)
        with st.container(key="live-video"):
            st.video(str(ready.output_path), start_time=start)
        st.caption(f"Your changes. Starts at {start}s, just before the preview time.")
    elif active is not None:
        fraction = job.progress if job else 0.0
        note = job.message if job and job.message else "Waiting to start"
        st.progress(min(1.0, max(0.0, fraction)), text=f"Making the video: {note}")
        if not workers:
            st.warning("Nothing is processing. Start the app with `uv run iftyedits ui`.")
    else:
        if matching and matching[0].status == "failed":
            notify.error_once(f"The video failed: {matching[0].error}")
        if st.button("Try again", key=k("play-again")):
            request_preview(config)
            st.rerun()


with right, st.container(key="live-preview"):
    if problem:
        notify.error_once(problem)
    else:
        try:
            longest = float(round(config.duration_s, 1))
            # seeded here, not with a default value, because editing the view moves it
            shown = st.session_state.get(k("at"), min(1.5, config.duration_s / 2))
            st.session_state[k("at")] = float(min(shown, longest))
            mode = st.segmented_control(
                "Preview as",
                [PICTURE, PLAY],
                default=PICTURE,
                key=k("mode"),
                label_visibility="collapsed",
            )
            heading = st.empty()
            picture = st.container(key="live-shot")
            at = st.slider("Preview at (s)", 0.0, longest, step=0.5, key=k("at"))
            with closing(open_database(settings.db_path)) as conn:
                still_path = _service(conn).still(video.id, config.start_s + at)
            frame = Image.open(still_path)
            changed = view_at(config, at)
            if changed is not None and changed.layout == LAYOUT_CROP:
                position = changed.position
            elif config.crop_path:
                position = position_at(config.crop_path, at)
            else:
                position = config.crop_position
            geometry = compute_crop(info.width, info.height, position)
            active = next((c for c in cues if c.start_s <= at < c.end_s), None)
            if active is None and cues:
                active = min(cues, key=lambda c: abs(c.start_s - at))
            word = None
            if active is not None and config.captions.highlight and active.can_highlight:
                word = next(
                    (i for i, w in enumerate(active.words) if w.start_s <= at < w.end_s), None
                )
            layout = changed.layout if changed else config.layout
            shot = framed_still(
                frame,
                geometry,
                active,
                config.captions,
                active_word=word,
                layout=layout,
                facecam=config.facecam,
                reach=config.facecam_reach,
                side=config.side_cam,
            )
            what = "changed view" if changed else "usual view"
            heading.markdown(f"**Live preview** · {at:.1f}s · {what}")
            if mode == PLAY:
                follow_changes(config)
                with picture:
                    play_preview(config, at)
            else:
                picture.image(shot, width="stretch")
            if layout == LAYOUT_CROP and not geometry.is_full_frame:
                st.image(
                    crop_guide(frame, geometry),
                    caption="The yellow box is the part shown at this time.",
                    width="stretch",
                )
            if waiting:
                st.caption("English captions appear after export.")
            elif config.captions.enabled and not cues:
                st.caption("No speech in this clip.")
        except IftyEditsError as exc:
            notify.error_once(exc)

# ----------------------------------------------------------------------------- actions

st.divider()
a1, a2, a3 = st.columns(3)


def _persist_and_request(kind: str, force: bool = False) -> None:
    try:
        with closing(open_database(settings.db_path)) as conn:
            service = _service(conn)
            service.save_config(pid, config)
            result = service.request_render(pid, kind, force=force)
    except IftyEditsError as exc:
        _flash("error", str(exc))
        return
    if result.created:
        _flash("success", "Export started." if kind == KIND_EXPORT else "Preview started.")
    else:
        _flash("info", f"{result.reason}.")


if a1.button("Export Short", key=k("exp"), type="primary", disabled=bool(problem), width="stretch"):
    _persist_and_request(KIND_EXPORT)
    st.rerun()
if a2.button("Preview video", key=k("prev"), disabled=bool(problem), width="stretch"):
    _persist_and_request(KIND_PREVIEW)
    st.rerun()
if a3.button("Save", key=k("save"), disabled=bool(problem), width="stretch"):
    try:
        with closing(open_database(settings.db_path)) as conn:
            _service(conn).save_config(pid, config)
        _flash("success", "Saved.")
    except IftyEditsError as exc:
        _flash("error", str(exc))
    st.rerun()


def show_video(
    column: Any, kind: str, heading: str, done: ShortRender | None, shown_settings: str
) -> None:
    """One of the two videos of a Short, or how to make it."""
    column.markdown(f"**{heading}**")
    press = "Press Export Short" if kind == KIND_EXPORT else "Press Preview video"
    if done is None or done.output_path is None:
        column.caption(f"Not made yet. {press} to make it.")
        return
    column.video(str(done.output_path))
    if comparable(done.config) != shown_settings:
        column.caption(f":material/history: Made with earlier settings. {press} to update it.")
    column.caption(
        f"{done.duration_s or 0:.0f}s, {human_size(done.size_bytes or 0)}  \n"
        f"`{done.output_path.name}`"
    )


@st.fragment(run_every=2)
def render_status(project_id: int, shown_settings: str) -> None:
    """Progress, results and errors of this Short's renders; refreshed every two seconds."""
    with closing(open_database(settings.db_path)) as conn:
        service = _service(conn)
        service.sync_renders(project_id)
        renders = ShortRepository(conn).list_renders(project_id)
        queue = JobQueue(conn)
        jobs = {r.id: queue.get(r.job_id) for r in renders if r.job_id is not None}
        workers = queue.live_workers()
    if not renders:
        return
    for render in renders:
        if not render.active:
            continue
        job = jobs.get(render.id)
        kind = "Export" if render.kind == KIND_EXPORT else "Preview"
        with st.container(border=True):
            fraction = job.progress if job else 0.0
            note = job.message if job and job.message else "Waiting to start"
            st.progress(min(1.0, max(0.0, fraction)), text=f"{kind}: {note}")
            if not workers and (job is None or job.status is JobStatus.QUEUED):
                st.warning("Nothing is processing. Start the app with `uv run iftyedits ui`.")
            if st.button("Cancel", key=f"cancel-render-{render.id}"):
                with closing(open_database(settings.db_path)) as conn:
                    stopped = _service(conn).cancel_render(render.id)
                notify.info("Cancelling." if stopped else "Already finished.")
    shown = ((KIND_PREVIEW, "Preview video"), (KIND_EXPORT, "Your Short"))
    finished: dict[str, ShortRender] = {}
    for kind_name, heading in shown:
        done = next(
            (
                r
                for r in renders
                if r.kind == kind_name
                and r.status == "succeeded"
                and r.output_path is not None
                and r.output_path.is_file()
            ),
            None,
        )
        failed = next((r for r in renders if r.kind == kind_name and r.status == "failed"), None)
        if failed is not None and (done is None or failed.id > done.id):
            notify.error_once(f"{heading} failed: {failed.error}")
        if done is not None:
            finished[kind_name] = done
    if finished:
        # side by side, so the two can be compared; the outer columns keep 9:16 videos small
        with st.container(key="video-pair"):
            _, first, second, _ = st.columns([1, 2, 2, 1], gap="medium")
            for column, (kind_name, heading) in zip((first, second), shown, strict=True):
                show_video(column, kind_name, heading, finished.get(kind_name), shown_settings)
    with st.expander("History"):
        st.dataframe([render_row(r) for r in renders], hide_index=True, width="stretch")


render_status(pid, comparable(config))
