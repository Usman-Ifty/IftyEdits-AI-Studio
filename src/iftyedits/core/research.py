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


ENGLISH = "English / global"
URDU_HINDI = "Urdu / Hindi (Pakistan-India)"
_NATIVE_SCRIPT = re.compile(r"[؀-ۿݐ-ݿऀ-ॿ]")
_ROMAN_MARKERS = frozenset(  # country names are left out: English titles use them too
    [
        "hai",
        "hain",
        "nahi",
        "nahin",
        "kya",
        "kyun",
        "kaise",
        "bhai",
        "yaar",
        "acha",
        "accha",
        "bohat",
        "bahut",
        "mera",
        "meri",
        "tum",
        "aap",
        "ka",
        "ki",
        "ke",
        "ko",
        "se",
        "mein",
        "ne",
        "pe",
        "par",
        "aur",
        "toh",
        "tha",
        "thi",
        "karo",
        "kar",
        "raha",
        "rahi",
        "gaya",
        "liye",
        "wala",
        "wali",
        "hindi",
        "urdu",
        "desi",
    ]
)
_ROMAN_NEEDED = 2
"""Roman-script titles need this many marker words, so one stray word does not decide it."""


def audience(video: Found) -> str:
    """Which audience a result is written for, read from its own title and tags.

    Native Urdu, Arabic-script or Devanagari text counts as Urdu / Hindi. Roman-script titles
    count only with at least two common Roman Urdu or Hindi words. It is a reading of the
    wording, not of who watches, so the page labels it as such.
    """
    text = " ".join((video.title, *video.tags))
    if _NATIVE_SCRIPT.search(text):
        return URDU_HINDI
    markers = sum(1 for w in _WORD.findall(text.lower()) if w in _ROMAN_MARKERS)
    return URDU_HINDI if markers >= _ROMAN_NEEDED else ENGLISH


def rights_label(video: Found) -> str:
    """What the licence field allows. Never a guarantee that reuse is safe."""
    if video.license == CREATIVE_COMMONS:
        return "Creative Commons: confirm the uploader owns it and credit them"
    return "Standard licence: needs the creator's permission"


def age_days(video: Found, now: datetime) -> float | None:
    """Days since publishing, or None when the date is missing."""
    published = parse_time(video.published_at)
    return None if published is None else max(0.0, (now - published).total_seconds() / 86400)


def momentum(videos: Sequence[Found], now: datetime) -> dict[str, float]:
    """Each video's views per day divided by the median of this search (measured, relative).

    1.0 means as fast as a typical result. It compares only the videos in this one search.
    """
    rates = {v.video_id: views_per_day(v, now) for v in videos}
    ordered = sorted(rates.values())
    if not ordered:
        return {}
    mid = len(ordered) // 2
    median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    if median <= 0:
        return {}
    return {vid: rate / median for vid, rate in rates.items()}


def split_by_audience(videos: Sequence[Found]) -> dict[str, list[Found]]:
    """Results grouped by audience; both groups are always present."""
    groups: dict[str, list[Found]] = {ENGLISH: [], URDU_HINDI: []}
    for video in videos:
        groups[audience(video)].append(video)
    return groups


@dataclass(frozen=True, slots=True)
class Gap:
    """A shared word that few channels cover, with how fast its videos grow."""

    word: str
    videos: int
    channels: int
    median_momentum: float


def gaps(videos: Sequence[Found], query: str, now: datetime, max_channels: int = 2) -> list[Gap]:
    """Topics from these results that at most ``max_channels`` channels cover and whose videos
    rise faster than the typical result. An estimate from this one search, not a market size."""
    rel = momentum(videos, now)
    found = []
    for topic in topics(videos, query):
        carrying = [v for v in videos if topic.word in _words(" ".join((v.title, *v.tags)))]
        channels = {v.channel_id for v in carrying}
        speeds = sorted(rel.get(v.video_id, 0.0) for v in carrying)
        if len(channels) <= max_channels and speeds:
            mid = len(speeds) // 2
            median = speeds[mid] if len(speeds) % 2 else (speeds[mid - 1] + speeds[mid]) / 2
            if median > 1.0:
                found.append(Gap(topic.word, len(carrying), len(channels), round(median, 2)))
    return sorted(found, key=lambda g: (-g.median_momentum, g.word))
