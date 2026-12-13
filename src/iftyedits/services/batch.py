"""Which Shorts are waiting to be scheduled, best score first, and when to try publishing.

This only reads saved data. Every upload still goes through
:class:`~iftyedits.services.quick_upload.QuickUploadService` and the owner's approval.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, tzinfo

from iftyedits.core import reach as rc
from iftyedits.core import youtube as yt
from iftyedits.services.analytics import AnalyticsService
from iftyedits.services.youtube_upload import YouTubeUploadService
from iftyedits.storage.shorts import ShortProject, ShortRepository

DEFAULT_TIME = "18:00"
_BUSY = (yt.APPROVED, yt.UPLOADING, yt.UPLOADED)


@dataclass(frozen=True, slots=True)
class Candidate:
    """A finished Short that has not been uploaded."""

    project: ShortProject
    score: float | None
    """The moment's score from clip analysis (0-100), when it has one."""


def scores(conn: sqlite3.Connection) -> dict[tuple[int, str], float]:
    """The newest analysis score of every suggested moment."""
    rows = conn.execute(
        "SELECT video_id, candidate_key, score FROM clip_candidates ORDER BY analysis_id"
    ).fetchall()
    return {(r["video_id"], r["candidate_key"]): float(r["score"]) for r in rows}


def candidates(youtube: YouTubeUploadService) -> list[Candidate]:
    """Shorts with an up-to-date export and no upload yet: highest score, then newest."""
    publishing = youtube.publishing
    scored = scores(publishing.conn)
    found: list[Candidate] = []
    for project in ShortRepository(publishing.conn).list_projects():
        render = publishing.latest_export(project.id)
        if render is None or not publishing.export_checks(project, render)[2]:
            continue
        if any(r.status in _BUSY for r in youtube.records(project.id)):
            continue
        found.append(Candidate(project, scored.get((project.video_id, project.candidate_key))))
    # list_projects is newest first and sorting keeps that order among equal scores
    return sorted(found, key=lambda c: -(c.score if c.score is not None else -1.0))


def suggested_times(
    analytics: AnalyticsService, channel_id: str, zone: tzinfo, now: datetime
) -> tuple[str, str]:
    """``(times of day to start with, why)`` from the channel's saved report."""
    stored = analytics.channel_report(channel_id)
    if stored is not None:
        report = stored[1]
        timing = rc.upload_timing(report.uploads, zone)
        if timing.best_hours:
            return timing.best_hours[:5], "The best part of the day for your uploads so far."
        tries = rc.trial_times(report.countries, zone, now.date(), count=2)
        if tries:
            return (
                ", ".join(sorted({t.local_time for t in tries})),
                "A starting guess: evening in the countries that watch you most.",
            )
    return (
        DEFAULT_TIME,
        "A plain starting guess. Refresh the Reach tab in Analytics for better times.",
    )
