"""Plain starting text for a Short's upload details, built only from names already known.

No model is used and nothing is invented: the title is the Short's own title, the description
names the source video, and the tags are words from those two names. The owner reads and edits
all of it before anything is saved or uploaded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from iftyedits.core import metadata as md
from iftyedits.core.signals import STOPWORDS

FALLBACK_TITLE = "Short clip"
_EXTENSION = re.compile(r"\.(mp4|mov|mkv|webm|m4v|avi)$", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+")
_MAX_WORDS = 8


@dataclass(frozen=True, slots=True)
class Draft:
    """Starting values for the upload screen."""

    title: str
    description: str
    hashtags: tuple[str, ...]
    tags: tuple[str, ...]


def _name(value: str) -> str:
    """A title or file name as readable words, without characters YouTube refuses."""
    text = _EXTENSION.sub("", value.strip()).replace("<", " ").replace(">", " ")
    if " " not in text:
        text = text.replace("_", " ").replace("-", " ")
    return md.clean_text(text, 300)


def _shorten(text: str, limit: int) -> str:
    if len(text) > limit:
        text = text[: limit + 1].rsplit(" ", 1)[0][:limit]
    return text.rstrip(" ,;:-|")


def draft_upload_text(clip_title: str, source_title: str) -> Draft:
    """Starting title, description, hashtags and search tags."""
    source = _name(source_title)
    title = _shorten(_name(clip_title) or source, md.TITLE_LONG) or FALLBACK_TITLE
    words = md.dedupe(
        word
        for word in _WORD.findall(f"{source} {title}")
        if len(word) > 2 and not word.isdigit() and word.casefold() not in STOPWORDS
    )[:_MAX_WORDS]
    description = f"{title}\n\nClip from: {source}" if source and source != title else title
    return Draft(
        title=title,
        description=description,
        hashtags=md.clean_hashtags(["Shorts", *words[:2]]),
        tags=md.clean_tags([_shorten(source, md.TAG_MAX), *words, "shorts"]),
    )
