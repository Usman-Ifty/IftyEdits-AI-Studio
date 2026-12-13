"""What the pages need to turn a moment the owner chooses into a Short.

Times are always the ones the owner sees: for a linked video, the times of the video on the
site, even when only parts of it are stored. The work itself runs as a production job that
makes only the asked-for moment.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, replace

from iftyedits.config import Settings
from iftyedits.core.errors import IftyEditsError
from iftyedits.core.highlights import source_time
from iftyedits.core.moments import Limits, widen
from iftyedits.core.wanted import EXAMPLE, clock, find_moments, parse_wanted
from iftyedits.pipeline.jobs import JobQueue
from iftyedits.services.highlights import load_parts
from iftyedits.services.production import ProductionOptions
from iftyedits.storage.transcripts import TranscriptRepository
from iftyedits.storage.video_urls import VideoUrlRepository
from iftyedits.storage.videos import VideoRepository


@dataclass(frozen=True, slots=True)
class VideoChoice:
    """A stored video a moment can be cut from."""

    video_id: int
    name: str
    url: str
    """The link it came from; empty for a file that was uploaded."""


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A scene that mentions the searched words, ready to be requested."""

    start: str
    end: str
    matched: tuple[str, ...]
    lines: str


class MomentService:
    """Use cases of the "make a Short from a moment" box."""

    def __init__(self, settings: Settings, conn: sqlite3.Connection) -> None:
        self.settings = settings
        self.videos = VideoRepository(conn)
        self.transcripts = TranscriptRepository(conn)
        self.urls = VideoUrlRepository(conn)
        self.queue = JobQueue(conn)

    def choices(self) -> list[VideoChoice]:
        """Stored videos, newest first; one entry per link."""
        found: list[VideoChoice] = []
        seen: set[str] = set()
        for video in self.videos.list_recent(-1):
            record = self.urls.for_video(video.id)
            if record is None:
                found.append(VideoChoice(video.id, video.original_filename, ""))
                continue
            section = "@" in record.source_key
            if record.url in seen:
                continue
            if section and any(
                "@" not in r.source_key
                for r in self.urls.family(record.source_key.split("@", 1)[0])
            ):
                continue  # the whole video of this link is listed instead
            seen.add(record.url)
            found.append(VideoChoice(video.id, record.title or video.original_filename, record.url))
        return found

    def find(self, video_id: int, query: str, max_length_s: float = 90.0) -> list[Suggestion]:
        """Scenes of the stored video(s) of this choice that mention the words."""
        chosen = self.videos.get(video_id)
        if chosen is None:
            return []
        record = self.urls.for_video(video_id)
        ids = [video_id]
        if record is not None:
            family = self.urls.family(record.source_key.split("@", 1)[0])
            ids = [r.video_id for r in family if r.video_id is not None]
        found: list[tuple[int, int, Suggestion]] = []
        for stored_id in ids:
            video = self.videos.get(stored_id)
            transcript = self.transcripts.current(stored_id)
            if video is None or transcript is None or video.duration_s is None:
                continue
            segments = self.transcripts.segments(transcript.id)
            parts = load_parts(self.settings, video.sha256)
            joins = tuple(p.start_s for p in parts[1:])
            for scene in find_moments(segments, query, max_length_s=max_length_s, joins=joins):
                start, end = widen(
                    scene.start_s,
                    scene.end_s,
                    segments,
                    Limits(video.duration_s, max_length_s, joins),
                )
                shown = math.floor(source_time(parts, start))
                until = shown + max(3, math.floor(end - start))
                found.append(
                    (
                        len(scene.matched),
                        scene.hits,
                        Suggestion(clock(shown), clock(until), scene.matched, scene.lines),
                    )
                )
        found.sort(key=lambda row: (-row[0], -row[1]))
        return [row[2] for row in found[:5]]

    def request(
        self, video_id: int, start: str, end: str, options: ProductionOptions
    ) -> tuple[int, bool]:
        """Queue one Short for a time range. Returns ``(job_id, created)``."""
        if not start.strip() or not end.strip():
            raise IftyEditsError(f"Type a start and an end, for example {EXAMPLE}.")
        line = f"{start.strip()} - {end.strip()}"
        if parse_wanted(line).span is None:
            raise IftyEditsError(f"Type a start and an end, for example {EXAMPLE}.")
        if self.videos.get(video_id) is None:
            raise IftyEditsError("That video is no longer in the library.")
        asked = replace(options, wanted=(line,), only_wanted=True).validate()
        record = self.urls.for_video(video_id)
        if record is not None:
            return self.queue.enqueue_production(asked.as_payload(), url=record.url)
        return self.queue.enqueue_production(asked.as_payload(), video_id=video_id)
