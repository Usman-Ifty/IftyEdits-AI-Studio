"""Moments the owner asks for: a time range, or words spoken in the scene.

Pure functions: no I/O. A time range is used exactly as typed. Words are matched against the
transcript, so they find what is said in a scene, not what is only seen in it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from iftyedits.core.errors import ShortConfigError
from iftyedits.core.models import StoredSegment
from iftyedits.core.shorts import MIN_CLIP_S, validate_range

MAX_WANTED = 10
CLUSTER_GAP_S = 30.0
"""Matching lines closer together than this belong to the same scene."""
LINES_LIMIT = 220
_DASH = r"\-\u2013\u2014"
"""Hyphen, en dash and em dash: phones and documents turn one into another."""
_RANGE = re.compile(rf"^\s*([\d:.]+)\s*(?:[{_DASH}]|\bto\b)\s*([\d:.]+)\s*$", re.IGNORECASE)
_TIME_ONLY = re.compile(rf"^[\d\s:.{_DASH}]+$")
_WORD = re.compile(r"\w+")
_FILLER_TEXT = """
    a an and are around at be but by clip clips for from get gets he her him his i in is it its
    make me moment moments my of on one or part please scene scenes she short shorts that the
    their them then there they this to video want was when where which while who with
"""
_FILLER = frozenset(_FILLER_TEXT.split())
"""Words of a request that say nothing about which scene is meant."""
EXAMPLE = "2:47:10 - 2:48:30"


@dataclass(frozen=True, slots=True)
class Wanted:
    """One request, as typed. ``start_s`` and ``end_s`` are set only for a time range."""

    text: str
    start_s: float | None = None
    end_s: float | None = None

    @property
    def span(self) -> tuple[float, float] | None:
        """The requested ``(start, end)``, or None when the request is words."""
        if self.start_s is None or self.end_s is None:
            return None
        return self.start_s, self.end_s


@dataclass(frozen=True, slots=True)
class FoundMoment:
    """A stretch of the transcript that mentions the words asked for."""

    start_s: float
    end_s: float
    matched: tuple[str, ...]
    hits: int
    lines: str


def parse_time(text: str) -> float:
    """Seconds from ``90``, ``1:30`` or ``2:47:10``."""
    fields = text.strip().split(":")
    if not 1 <= len(fields) <= 3:
        raise ShortConfigError(f"“{text}” is not a time. Write it like 18:20 or 2:47:10.")
    total = 0.0
    for index, field in enumerate(fields):
        try:
            value = float(field) if index == len(fields) - 1 else float(int(field))
        except ValueError as exc:
            raise ShortConfigError(
                f"“{text}” is not a time. Write it like 18:20 or 2:47:10."
            ) from exc
        if value < 0 or (index > 0 and value >= 60):
            raise ShortConfigError(f"“{text}” is not a time: minutes and seconds go up to 59.")
        total = total * 60 + value
    return total


def clock(seconds: float) -> str:
    """``18:20`` or ``2:47:10``."""
    whole = max(0, round(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def search_words(text: str) -> tuple[str, ...]:
    """The words worth looking for in a request ("the Mandy and sink scene": mandy, sink)."""
    found = [w for w in _WORD.findall(text.casefold()) if len(w) > 1 and w not in _FILLER]
    return tuple(dict.fromkeys(found))


def parse_wanted(line: str) -> Wanted:
    """One request. Raises :class:`ShortConfigError` with what to type instead."""
    text = line.strip()
    match = _RANGE.match(text)
    if match:
        start, end = validate_range(parse_time(match.group(1)), parse_time(match.group(2)))
        return Wanted(text, start, end)
    if _TIME_ONLY.match(text):
        raise ShortConfigError(f"“{text}” needs a start and an end, for example {EXAMPLE}.")
    if not search_words(text):
        raise ShortConfigError(f"Type words said in the scene, or a time like {EXAMPLE}.")
    return Wanted(text)


def parse_wanted_lines(text: str) -> tuple[Wanted, ...]:
    """One request per non-empty line."""
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) > MAX_WANTED:
        raise ShortConfigError(f"Ask for at most {MAX_WANTED} moments at a time.")
    return tuple(parse_wanted(line) for line in lines)


def find_moments(
    segments: Sequence[StoredSegment],
    query: str,
    *,
    max_length_s: float,
    joins: Sequence[float] = (),
    limit: int = 5,
) -> list[FoundMoment]:
    """Scenes that mention the words of ``query``, the one matching most words first.

    Matching lines near each other form a scene (never across a join between two parts of a
    long video). A scene longer than ``max_length_s`` is narrowed to its richest stretch.
    """
    words = search_words(query)
    hits: list[tuple[StoredSegment, frozenset[str]]] = []
    for segment in sorted(segments, key=lambda s: s.start_s):
        tokens = _WORD.findall(segment.text.casefold())
        matched = frozenset(w for w in words if any(t.startswith(w) for t in tokens))
        if matched:
            hits.append((segment, matched))
    scenes: list[list[tuple[StoredSegment, frozenset[str]]]] = []
    for hit in hits:
        previous = scenes[-1][-1][0] if scenes else None
        if (
            previous is None
            or hit[0].start_s - previous.end_s > CLUSTER_GAP_S
            or any(previous.start_s < join <= hit[0].start_s for join in joins)
        ):
            scenes.append([])
        scenes[-1].append(hit)
    found = []
    for scene in scenes:
        best: list[tuple[StoredSegment, frozenset[str]]] = []
        best_value = (0, 0)
        for first, (segment, _) in enumerate(scene):
            inside = [h for h in scene[first:] if h[0].end_s - segment.start_s <= max_length_s]
            value = (len(frozenset().union(*(m for _, m in inside))), len(inside))
            if value > best_value:
                best, best_value = inside, value
        if not best:
            continue
        start, end = best[0][0].start_s, best[-1][0].end_s
        said = " ".join(s.text.strip() for s in segments if s.end_s > start and s.start_s < end)
        found.append(
            FoundMoment(
                start,
                max(end, start + MIN_CLIP_S),
                tuple(w for w in words if any(w in m for _, m in best)),
                len(best),
                said[:LINES_LIMIT],
            )
        )
    found.sort(key=lambda m: (-len(m.matched), -m.hits, m.start_s))
    return found[:limit]
