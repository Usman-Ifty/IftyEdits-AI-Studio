"""Picture check shown beside an exported Short. It measures; it never replaces watching."""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from iftyedits.core import visual_review as vr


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
    key: str,
    *,
    load: Callable[[], vr.VisualReview | None],
    run: Callable[[], str],
) -> vr.VisualReview | None:
    """A button that samples frames and shows the saved result (see ``audio_panel.show``)."""
    if st.button("Check the picture", key=f"{key}-btn", help="Samples a few frames."):
        problem = run()
        if problem:
            st.error(problem)
    review = load()
    if review is None:
        st.caption("The picture has not been checked yet. Approval needs this check.")
        return None
    st.table(summary_rows(review))
    for problem in review.problems:
        st.warning(problem)
    (st.warning if review.problems else st.info)(verdict(review))
    return review
