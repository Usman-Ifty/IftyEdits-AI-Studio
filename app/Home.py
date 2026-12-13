"""IftyEdits dashboard: import, analyse, review, edit, render, check and export clips.

Thin UI over ``iftyedits.services``. Analysis runs in a background job so it can be cancelled;
manual approval is required before export and nothing is ever published from here.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import streamlit as st

from iftyedits.adapters.diarization import PyannoteDiarizer
from iftyedits.adapters.transcriber import FasterWhisperTranscriber
from iftyedits.config import Settings
from iftyedits.core.errors import IftyEditsError, ProviderUnavailableError
from iftyedits.services.benchmark.evaluate import evaluate_configs
from iftyedits.services.clipping.boundaries import DurationTarget
from iftyedits.services.editing.render import PRESETS
from iftyedits.services.pipeline.export import export_candidate
from iftyedits.services.pipeline.jobs import MANAGER, JobState, Work
from iftyedits.services.pipeline.runner import analyze_video, render_candidate
from iftyedits.storage.db import Database

CONFIG = "default"
JOB = "analysis"


def analysis_work(
    settings: Settings,
    source: Path,
    model: str,
    target: DurationTarget,
    limit: int,
    diarize: bool,
) -> Work:
    """Build the background work for one analysis; the upload copy is removed afterwards."""

    def work(progress, cancelled):  # type: ignore[no-untyped-def]
        db = Database(settings.db_path)
        try:
            diarizer = None
            if diarize:
                try:
                    diarizer = PyannoteDiarizer(settings.hf_token)
                except ProviderUnavailableError as exc:
                    progress(f"continuing without diarization ({exc})", 0.0)
            transcriber = FasterWhisperTranscriber(model, settings.models_dir)
            analyze_video(
                settings, db, source, transcriber, CONFIG, target, None, limit,
                progress=progress, cancelled=cancelled, diarizer=diarizer,
            )  # fmt: skip
        finally:
            db.close()
            source.unlink(missing_ok=True)

    return work


@st.fragment(run_every=1)
def job_panel() -> None:
    """Live progress for the running analysis with a Cancel button."""
    job = MANAGER.get(JOB)
    if job is None:
        return
    status = job.status()
    if status.state is JobState.RUNNING:
        st.progress(min(status.fraction, 1.0), text=f"Analysing: {status.stage}")
        label = "Cancelling..." if status.cancel_requested else "Cancel analysis"
        if st.button(label, key="cancel-analysis", disabled=status.cancel_requested):
            job.cancel()
            st.rerun(scope="fragment")
    elif status.state is JobState.CANCELLED:
        st.warning(
            "Analysis cancelled. Import and transcript progress is kept; analyse again to resume."
        )
    elif status.state is JobState.FAILED:
        st.error(f"Analysis failed: {status.error}")
    else:
        st.success("Analysis complete. Refresh the page to see new candidates.")


def show_candidate(
    settings: Settings, db: Database, row: sqlite3.Row, target: DurationTarget
) -> None:
    """Render one candidate card with scores, editing, feedback, render and export controls."""
    cid = int(row["id"])
    score = json.loads(row["score_json"])
    title = f"#{cid}  {row['start']:.1f}s-{row['end']:.1f}s  est. quality {row['total']:.2f}"
    with st.expander(f"{title}  [{row['status']}]"):
        st.caption("Estimated editorial quality from transcript heuristics, not a view prediction.")
        st.write(row["text"])
        for name, value in score["dimensions"].items():
            st.write(f"**{name}** {value:.2f}: {score['reasons'][name]}")
        start = st.number_input("Start (s)", value=float(row["start"]), key=f"s{cid}")
        end = st.number_input("End (s)", value=float(row["end"]), key=f"e{cid}")
        if st.button("Save boundaries", key=f"b{cid}"):
            try:
                db.update_bounds(cid, start, end)
                st.success("Boundaries saved")
            except ValueError as exc:
                st.error(str(exc))
        left, mid, right = st.columns(3)
        if left.button("Accept", key=f"a{cid}"):
            db.set_feedback(cid, "accepted", row["rating"])
        if mid.button("Reject", key=f"r{cid}"):
            db.set_feedback(cid, "rejected", row["rating"])
        rating = right.selectbox("Rating", [None, 1, 2, 3, 4, 5], key=f"q{cid}")
        if rating is not None and rating != row["rating"]:
            db.set_feedback(cid, row["status"], rating)
        preset = st.selectbox("Preset", sorted(PRESETS), key=f"p{cid}")
        music_path = st.text_input("Background music file (optional)", key=f"m{cid}")
        if st.button("Render", key=f"d{cid}"):
            with st.spinner("Rendering"):
                try:
                    render_candidate(
                        settings, db, cid, preset, target,
                        music=Path(music_path) if music_path else None,
                    )  # fmt: skip
                except IftyEditsError as exc:
                    st.error(f"Render failed: {exc}")
        for render in db.list_renders(cid)[:1]:
            st.video(render["path"])
            st.write("Quality report" + (" (all checks passed)" if render["passed"] else ""))
            for name, text in json.loads(render["report_json"]).items():
                st.write(f"- {name}: {text}")
        show_reference_form(db, cid, row)
        if st.button("Export approved clip", key=f"x{cid}"):
            try:
                st.success(f"Exported to {export_candidate(settings, db, cid)}")
            except (IftyEditsError, FileExistsError) as exc:
                st.error(str(exc))


def show_reference_form(db: Database, cid: int, row: sqlite3.Row) -> None:
    """Optional benchmark references: corrected boundaries, caption text, framing rating."""
    existing = db.get_evaluation(cid)

    def stored(field: str, fallback: float) -> float:
        value = existing[field] if existing else None
        return float(fallback if value is None else value)

    st.markdown("**Benchmark reference (optional)**")
    c1, c2 = st.columns(2)
    ref_start = c1.number_input(
        "Reference start (s)", value=stored("ref_start", row["start"]), key=f"rs{cid}"
    )
    ref_end = c2.number_input(
        "Reference end (s)", value=stored("ref_end", row["end"]), key=f"re{cid}"
    )
    saved_caption = (existing["caption_reference"] if existing else "") or ""
    caption = st.text_area("Reference caption text", value=saved_caption, key=f"rc{cid}")
    framing = st.selectbox("Framing rating (1-5)", [None, 1, 2, 3, 4, 5], key=f"rf{cid}")
    if st.button("Save reference", key=f"rv{cid}"):
        try:
            db.save_evaluation(cid, ref_start, ref_end, caption or None, framing)
            st.success("Reference saved")
        except ValueError as exc:
            st.error(str(exc))


def main() -> None:
    """Streamlit entry point."""
    settings = Settings.from_env()
    db = Database(settings.db_path)
    st.title("IftyEdits AI Studio")
    with st.sidebar:
        lo = st.number_input("Min clip seconds", 5.0, 120.0, 20.0)
        hi = st.number_input("Max clip seconds", 10.0, 180.0, 60.0)
        limit = st.slider("Clips to propose", 1, 20, 8)
        model = st.selectbox("Whisper model", ["tiny", "base", "small", "medium"], index=2)
        diarize = st.checkbox(
            "Speaker diarization (optional)",
            help="Needs pyannote.audio, IFTYEDITS_HF_TOKEN and accepted model terms. "
            "Falls back to mouth-motion speaker detection.",
        )
    if lo > hi:
        st.error("Min duration must not exceed max duration")
        return
    target = DurationTarget(lo, hi)

    st.header("1. Import and analyse")
    upload = st.file_uploader("Video", type=["mp4", "mov", "mkv", "webm"])
    if upload and st.button("Analyse"):
        uploads = settings.derived_dir / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)
        source = uploads / Path(upload.name).name
        source.write_bytes(upload.getbuffer())
        work = analysis_work(settings, source, model, target, limit, diarize)
        if not MANAGER.start(JOB, work):
            source.unlink(missing_ok=True)
            st.warning("An analysis is already running; cancel it first.")
    job_panel()

    st.header("2. Review candidates")
    videos = db.list_videos()
    if not videos:
        st.info("No videos analysed yet.")
        return
    labels = {v["id"]: f"{v['title']} ({v['duration']:.0f}s)" for v in videos}
    chosen = st.selectbox("Video", list(labels), format_func=labels.__getitem__)
    reports = evaluate_configs(db, chosen)
    if reports:
        st.subheader("Benchmark (your judgements and references; estimates only)")
        st.table(
            [
                {
                    "config": r.config_name, "candidates": r.candidates, "judged": r.judged,
                    "precision@5": r.precision_at_k, "mean rating": r.mean_rating,
                    "boundary error (s)": r.boundary_error, "caption WER": r.caption_wer,
                    "framing rating": r.framing_rating, "analysis s": r.seconds,
                    "render s": r.render_seconds,
                }
                for r in reports
            ]
        )  # fmt: skip
    for row in db.list_candidates(chosen, CONFIG):
        show_candidate(settings, db, row, target)


main()
