"""What to clip: the most watched recent videos on a topic, read from YouTube search.

YouTube publishes no search-volume figures through its API, so nothing here claims to know what
people type. It reports what did get views: the videos, the channels behind them and the words
their titles and tags share. Popular is not the same as allowed: reuse needs permission or a
licence. Pure functions: no I/O.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from iftyedits.core.reach import parse_time

CREATIVE_COMMONS = "creativeCommon"
MIN_TOPIC_VIDEOS = 3
"""A word has to appear in this many videos to count as a topic."""
MAX_TOPICS = 20
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
_STOP_TEXT = (
    "a about after all am an and are as at be been but by can do does for from get got had has "
    "have he her here him his how i if in into is it its just like me more most my new no not "
    "of off on one or our out over she so some than that the their them then there these they "
    "this to too up us was we were what when where which who why will with you your vs ft "
    "video videos short shorts youtube viral trending official full part ep episode live "
    "stream streamer gameplay game games gaming watch ka ki ke ko hai se aur"
)
STOPWORDS = frozenset(_STOP_TEXT.split())


@dataclass(frozen=True, slots=True)
class Found:
    """One video the search returned."""

    video_id: str
    title: str
    channel_id: str
    channel: str
    published_at: str
    views: int
    license: str = ""
    tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Creator:
    """One channel among the results."""

    channel: str
    channel_id: str
    videos: int
    views: int
    reusable: int
    """Videos its uploader marked Creative Commons."""
    top_title: str
    top_video_id: str


@dataclass(frozen=True, slots=True)
class Topic:
    """A word shared by several of the results."""

    word: str
    videos: int
    views: int


@dataclass(frozen=True, slots=True)
class Research:
    """One search and what it found."""

    words: str
    published_after: str
    creative_commons: bool
    long_only: bool
    videos: tuple[Found, ...]

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Research:
        """Rebuild from :meth:`to_dict`. Raises ``KeyError``/``TypeError``/``ValueError``."""
        return cls(
            str(data["words"]),
            str(data["published_after"]),
            bool(data["creative_commons"]),
            bool(data["long_only"]),
            tuple(Found(**{**v, "tags": tuple(v.get("tags", ()))}) for v in data["videos"]),
        )


def search_ids(payload: Mapping[str, Any]) -> list[str]:
    """Video ids of a ``search.list`` reply."""
    items = payload.get("items")
    found = []
    for item in items if isinstance(items, list) else []:
        ref = item.get("id") if isinstance(item, dict) else None
        video_id = ref.get("videoId") if isinstance(ref, dict) else None
        if isinstance(video_id, str) and video_id not in found:
            found.append(video_id)
    return found


def parse_found(payload: Mapping[str, Any]) -> list[Found]:
    """Videos of a ``videos.list`` reply, most viewed first. Entries without a view count are
    left out."""
    items = payload.get("items")
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        snippet = item.get("snippet") or {}
        numbers = item.get("statistics") or {}
        status = item.get("status") or {}
        try:
            views = int(numbers["viewCount"])
        except (KeyError, TypeError, ValueError):
            continue
        tags = snippet.get("tags")
        found.append(
            Found(
                item["id"],
                html.unescape(str(snippet.get("title", ""))),
                str(snippet.get("channelId", "")),
                html.unescape(str(snippet.get("channelTitle", ""))),
                str(snippet.get("publishedAt", "")),
                max(0, views),
                str(status.get("license", "")),
                tuple(str(t) for t in tags) if isinstance(tags, list) else (),
            )
        )
    return sorted(found, key=lambda v: (-v.views, v.video_id))


def views_per_day(video: Found, now: datetime) -> float:
    """Average views per day since publishing (at least one day)."""
    published = parse_time(video.published_at)
    if published is None:
        return 0.0
    return video.views / max(1.0, (now - published).total_seconds() / 86400)


def creators(videos: Sequence[Found], skip_channel: str = "") -> list[Creator]:
    """Channels among the results, most views first."""
    groups: dict[str, list[Found]] = {}
    for video in videos:
        if video.channel_id != skip_channel:
            groups.setdefault(video.channel_id, []).append(video)
    found = []
    for channel_id, own in groups.items():
        top = max(own, key=lambda v: v.views)
        found.append(
            Creator(
                top.channel,
                channel_id,
                len(own),
                sum(v.views for v in own),
                sum(v.license == CREATIVE_COMMONS for v in own),
                top.title,
                top.video_id,
            )
        )
    return sorted(found, key=lambda c: (-c.views, c.channel))


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) > 2 and not w.isdigit()}


def topics(videos: Sequence[Found], query: str) -> list[Topic]:
    """Words shared by the titles and tags of several results, leaving out the searched words
    and channel names. Ordered by how many videos use them, then by their views."""
    skip = STOPWORDS | _words(query)
    for video in videos:
        skip |= _words(video.channel)
    seen: dict[str, list[int]] = {}
    for video in videos:
        for word in _words(" ".join((video.title, *video.tags))) - skip:
            seen.setdefault(word, []).append(video.views)
    found = [
        Topic(word, len(views), sum(views))
        for word, views in seen.items()
        if len(views) >= MIN_TOPIC_VIDEOS
    ]
    return sorted(found, key=lambda t: (-t.videos, -t.views, t.word))[:MAX_TOPICS]
