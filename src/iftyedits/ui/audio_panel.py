"""Audio check shown beside an exported Short. It measures; it never replaces listening."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import streamlit as st

from iftyedits.adapters.audio_review import review_audio
from iftyedits.core import audio_review as ar
from iftyedits.core.errors import ExternalToolError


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
    path: Path,
    duration_s: float,
    has_audio: bool,
    key: str,
    *,
    binary: str = "ffmpeg",
    measure: Callable[..., ar.AudioReview] = review_audio,
) -> ar.AudioReview | None:
    """A button that measures the export once and keeps the result for this file version."""
    stamp = f"{path}:{path.stat().st_mtime_ns if path.is_file() else 0}"
    store = st.session_state.setdefault("audio-review", {})
    if st.button("Check the audio", key=f"{key}-btn", help="Measures loudness and silence."):
        try:
            store[key] = (stamp, measure(path, duration_s, has_audio=has_audio, binary=binary))
        except ExternalToolError as exc:
            store.pop(key, None)
            st.error(str(exc))
    saved = store.get(key)
    if saved is None or saved[0] != stamp:
        return None
    review: ar.AudioReview = saved[1]
    st.table(summary_rows(review))
    for problem in review.problems:
        st.warning(problem)
    (st.warning if review.problems else st.info)(verdict(review))
    return review
