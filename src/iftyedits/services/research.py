"""Topic research on YouTube. Read only; runs when the owner asks."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from iftyedits.config import Settings
from iftyedits.core import research as rs
from iftyedits.core.errors import AnalyticsError
from iftyedits.services.youtube_upload import YouTubeUploadService, build_youtube_service
from iftyedits.storage.analytics import AnalyticsRepository

MAX_WORDS = 100


class ResearchService:
    """Use cases of the What to Clip page."""

    def __init__(
        self,
        youtube: YouTubeUploadService,
        repo: AnalyticsRepository,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.youtube = youtube
        self.repo = repo
        self._now = now

    def latest(self) -> tuple[str, rs.Research] | None:
        """``(fetched at, research)`` of the last search; None before the first."""
        stored = self.repo.latest_research()
        if stored is None:
            return None
        try:
            return stored[0], rs.Research.from_dict(json.loads(stored[2]))
        except (KeyError, TypeError, ValueError):
            return None

    def search(
        self,
        words: str,
        days: int = 7,
        *,
        creative_commons: bool = False,
        long_only: bool = False,
    ) -> rs.Research:
        """The most viewed videos for ``words`` published in the last ``days`` days. Uses one
        of the 100 YouTube searches allowed per day."""
        words = " ".join(words.split())
        if not words or len(words) > MAX_WORDS:
            raise AnalyticsError(f"Type what to search for (at most {MAX_WORDS} characters).")
        if not 1 <= days <= 365:
            raise AnalyticsError("Choose between 1 and 365 days.")
        connection = self.youtube.connection()
        if not connection.configured or not connection.connected:
            raise AnalyticsError(
                f"{connection.problem or 'YouTube is not connected.'} Connect it in Settings."
            )
        client = self.youtube.client()
        since = (self._now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ids = rs.search_ids(
            client.search_videos(
                words, since, creative_commons=creative_commons, long_only=long_only
            )
        )
        videos = rs.parse_found(client.video_list(ids)) if ids else []
        research = rs.Research(words, since, creative_commons, long_only, tuple(videos))
        self.repo.save_research(words, json.dumps(research.to_dict()))
        return research


def build_research_service(settings: Settings, conn: sqlite3.Connection) -> ResearchService:
    """The service wired to the saved YouTube connection."""
    return ResearchService(build_youtube_service(settings, conn), AnalyticsRepository(conn))
