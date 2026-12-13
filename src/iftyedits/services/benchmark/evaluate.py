"""Compare analysis configurations on one video using the user's stored judgements.

Every number comes from something the user entered (accept/reject, rating, corrected
boundaries, reference caption text, framing rating) or from measured timings. Metrics with no
supporting evaluations are None, never a default.
"""

from __future__ import annotations

from dataclasses import dataclass

from iftyedits.services.benchmark.metrics import (
    Judged,
    boundary_error,
    precision_at_k,
    word_error_rate,
)
from iftyedits.storage.db import Database


@dataclass(frozen=True, slots=True)
class ConfigReport:
    """Measured results for one configuration. Estimates of quality, not of views."""

    config_name: str
    candidates: int
    judged: int
    precision_at_k: float | None
    mean_rating: float | None
    seconds: float | None
    boundary_error: float | None = None  # mean seconds vs the user's reference range
    boundary_references: int = 0
    caption_wer: float | None = None  # transcript text vs the user's reference caption
    caption_references: int = 0
    framing_rating: float | None = None  # mean of the user's 1-5 framing ratings
    render_seconds: float | None = None  # mean render time


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def evaluate_configs(db: Database, video_id: int, k: int = 5) -> list[ConfigReport]:
    """Per-configuration precision@k, ratings, boundary/caption/framing accuracy and timings."""
    reports: list[ConfigReport] = []
    for name in db.config_names(video_id):
        rows = db.list_candidates(video_id, name)
        judged = [
            Judged(r["total"], r["status"] == "accepted", r["start"], r["end"])
            for r in rows
            if r["status"] != "pending"
        ]
        ratings = [r["rating"] for r in rows if r["rating"] is not None]
        bounds: list[float] = []
        wers: list[float] = []
        framing: list[float] = []
        render_times: list[float] = []
        for row in rows:
            evaluation = db.get_evaluation(row["id"])
            seconds = db.latest_render_seconds(row["id"])
            if seconds is not None:
                render_times.append(seconds)
            if evaluation is None:
                continue
            if evaluation["ref_start"] is not None:
                auto = (row["auto_start"], row["auto_end"])
                bounds.append(
                    boundary_error(auto, (evaluation["ref_start"], evaluation["ref_end"]))
                )
            reference = (evaluation["caption_reference"] or "").strip()
            if reference:
                wers.append(word_error_rate(reference, row["text"]))
            if evaluation["framing_rating"] is not None:
                framing.append(float(evaluation["framing_rating"]))
        reports.append(
            ConfigReport(
                name,
                len(rows),
                len(judged),
                precision_at_k(judged, k),
                _mean([float(r) for r in ratings]),
                db.latest_run_seconds(video_id, name),
                _mean(bounds),
                len(bounds),
                _mean(wers),
                len(wers),
                _mean(framing),
                _mean(render_times),
            )
        )
    return reports
