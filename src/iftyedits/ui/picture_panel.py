"""Picture check shown beside an exported Short. It measures; it never replaces watching."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import streamlit as st

from iftyedits.adapters.visual_review import review_picture
from iftyedits.core import visual_review as vr
from iftyedits.core.errors import ExternalToolError


def summary_rows(review: vr.VisualReview) -> dict[str, str]:
    """Measured numbers as display text; unmeasured values say so."""

    def num(value: float | None) -> str:
        return "not measured" if value is None else f"{value:.0f}"

    return {
        "Frames read": str(review.frames),
        "Edge sharpness": num(review.sharpness),
        "Brightness (0-255)": num(review.brightness),
        "Contrast": num(review.contrast),
        "Frames with text-like lines": f"{review.text_share:.0%}",
    }


def verdict(review: vr.VisualReview) -> str:
    """One honest sentence about what the numbers can and cannot say."""
    if review.problems:
        return "Measured problems found. Watch the clip and decide before approving."
    return "No measured problem. This does not prove the picture is good: watch the clip."


def show(
    path: Path,
    duration_s: float,
    key: str,
    *,
    binary: str = "ffmpeg",
    measure: Callable[..., vr.VisualReview] = review_picture,
) -> vr.VisualReview | None:
    """A button that samples frames once and keeps the result for this file version."""
    stamp = f"{path}:{path.stat().st_mtime_ns if path.is_file() else 0}"
    store = st.session_state.setdefault("picture-review", {})
    if st.button("Check the picture", key=f"{key}-btn", help="Samples a few frames."):
        try:
            store[key] = (stamp, measure(path, duration_s, binary=binary))
        except ExternalToolError as exc:
            store.pop(key, None)
            st.error(str(exc))
    saved = store.get(key)
    if saved is None or saved[0] != stamp:
        return None
    review: vr.VisualReview = saved[1]
    st.table(summary_rows(review))
    for problem in review.problems:
        st.warning(problem)
    (st.warning if review.problems else st.info)(verdict(review))
    return review
