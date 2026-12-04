"""The caption of a Short posted to TikTok by hand. Pure functions: no I/O.

TikTok has one caption instead of a title and a description. The studio does not post there
itself (decision D65): it prepares the text, and the owner uploads the file on TikTok.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from iftyedits.core import metadata as md

UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload"
CAPTION_MAX = 2200
"""TikTok's limit, counted in UTF-16 units (most emoji count as two)."""
_YOUTUBE_ONLY = frozenset({"#shorts", "#short", "#youtubeshorts", "#youtube", "#ytshorts"})
_TAG = re.compile(r"#\w+")


def length(text: str) -> int:
    """Length the way TikTok counts it."""
    return len(text.encode("utf-16-le", errors="replace")) // 2


def caption(title: str, description: str, hashtags: Iterable[str] = ()) -> str:
    """Title, description and hashtags as one caption.

    YouTube-only hashtags are dropped, no hashtag appears twice and a description that already
    opens with the title does not repeat it. Nothing is cut: see :data:`CAPTION_MAX`.
    """
    title, body = title.strip(), description.strip()
    if title and not body.casefold().startswith(title.casefold()):
        body = f"{title}\n\n{body}".strip()
    seen: set[str] = set()

    def once(match: re.Match[str]) -> str:
        key = match.group(0).casefold()
        if key in _YOUTUBE_ONLY or key in seen:
            return ""
        seen.add(key)
        return match.group(0)

    body = _TAG.sub(once, body)
    lines = (re.sub(r"[ \t]{2,}", " ", line).strip() for line in body.split("\n"))
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    extra = [
        tag
        for tag in md.clean_hashtags(hashtags)
        if tag.casefold() not in seen and tag.casefold() not in _YOUTUBE_ONLY
    ]
    return "\n\n".join(part for part in (body, " ".join(extra)) if part)
