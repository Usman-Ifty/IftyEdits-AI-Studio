"""Audio check shown beside an exported Short. It measures; it never replaces listening."""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from iftyedits.core import audio_review as ar


def summary_rows(review: ar.AudioReview) -> dict[str, str]:
    """Measured numbers as display text. Unmeasured values say so."""

    def db(value: float | None) -> str:
        return "silent" if value is None else f"{value:.1f} dB"

    return {
        "Average level": db(review.mean_db),
        "Loudest point": db(review.peak_db),
        "Silence": f"{review.silence_s:.1f} s of {review.duration_s:.1f} s",
        "Silent at the start": f"{review.leading_silence_s:.1f} s",
    }


def verdict(review: ar.AudioReview) -> str:
    """One honest sentence: what was measured and what that cannot tell."""
    if review.problems:
        return "Measured problems found. Fix them or listen and decide before approving."
    return "No measured problem. This does not prove the speech is clear: listen to the clip."


def show(
    key: str,
    *,
    load: Callable[[], ar.AudioReview | None],
    run: Callable[[], str],
) -> ar.AudioReview | None:
    """A button that measures the export and shows the saved result.

    ``load`` reads the saved review and ``run`` measures and saves it (returning the problem
    that stopped it, if any), so the result is the same one every page sees and survives a
    restart.
    """
    if st.button("Check the audio", key=f"{key}-btn", help="Measures loudness and silence."):
        problem = run()
        if problem:
            st.error(problem)
    review = load()
    if review is None:
        st.caption("The audio has not been checked yet. Approval needs this check.")
        return None
    st.table(summary_rows(review))
    for problem in review.problems:
        st.warning(problem)
    (st.warning if review.problems else st.info)(verdict(review))
    return review
