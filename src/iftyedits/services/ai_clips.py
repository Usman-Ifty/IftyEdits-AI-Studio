"""What the AI model does for a production: rank the moments and write English subtitles.

Both are optional. Without a configured model, or when it fails, the studio keeps its own
scores and its local translation. The clip text is sent to the model provider as data (see
:mod:`iftyedits.core.prompts`); replies are validated before they are used.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from iftyedits.config import Settings
from iftyedits.core import metadata as md
from iftyedits.core import prompts
from iftyedits.core import usage as us
from iftyedits.core.clip_models import ClipCandidate
from iftyedits.core.errors import LlmError, LlmFormatError, LlmQuotaError, LlmRateLimitError
from iftyedits.core.models import StoredSegment, TranscriptSegment
from iftyedits.core.protocols import TextModel
from iftyedits.storage.originals import assert_safe_output_path

logger = logging.getLogger(__name__)

AI_DIR = "ai"
MAX_RANKED = 120
RANK_BATCH = 60
"""Moments judged per request, so the reply is never cut off."""
CLIP_TEXT_LIMIT = 1600
FINALISTS = 20
"""The best moments of a long ranking are compared once more, against each other."""
MAX_OUTPUT_TOKENS = 12000
SUBTITLE_BATCH = 80
CONTEXT_BEFORE_S = 30.0
CONTEXT_AFTER_S = 30.0
RATE_WAITS_S = (30.0, 60.0, 120.0)
"""Extra waits for the two calls that decide which Shorts are made, when the AI is busy."""

Wait = Callable[[float], None]


def _patiently(model: TextModel, system: str, prompt: str, wait: Wait | None) -> str:
    """``model.complete``, waiting and asking again while the service is rate limiting.

    Without ``wait`` the first refusal is final, and so is a used-up daily allowance.
    """
    waits = iter(RATE_WAITS_S if wait is not None else ())
    while True:
        try:
            return model.complete(system, prompt, max_tokens=MAX_OUTPUT_TOKENS)
        except LlmQuotaError:
            raise
        except LlmRateLimitError:
            seconds = next(waits, None)
            if seconds is None or wait is None:
                raise
            wait(seconds)


def _excerpt(text: str, limit: int = CLIP_TEXT_LIMIT) -> str:
    """A long transcript with its middle left out: the hook and the payoff both stay."""
    if len(text) <= limit:
        return text
    half = (limit - 5) // 2
    return f"{text[:half]} ... {text[-half:]}"


@dataclass(frozen=True, slots=True)
class Pick:
    """The model's opinion of one suggestion. The score is an estimate, not a promise."""

    score: int
    title: str = ""
    reason: str = ""


def picks_path(settings: Settings, sha256: str) -> Path:
    """Where the model's ranking of a video is kept."""
    return settings.derived_dir / AI_DIR / f"picks_{sha256[:16]}.json"


def load_picks(settings: Settings, sha256: str) -> dict[str, Pick]:
    """The stored ranking by candidate key; empty when there is none."""
    try:
        data = json.loads(picks_path(settings, sha256).read_text(encoding="utf-8"))
        return {str(key): Pick(**row) for key, row in data.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def parse_picks(reply: str, keys: Sequence[str]) -> dict[str, Pick]:
    """Validated picks from a model reply. ``keys[n - 1]`` is the candidate numbered ``n``."""
    rows = md.extract_json(reply).get("picks")
    found: dict[str, Pick] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        number, score = row.get("id"), row.get("score")
        if not isinstance(number, int) or not 1 <= number <= len(keys):
            continue
        if isinstance(score, bool) or not isinstance(score, int | float):
            continue
        found[keys[number - 1]] = Pick(
            round(max(0.0, min(100.0, float(score)))),
            md.clean_text(row.get("title"), md.TITLE_MAX),
            md.clean_text(row.get("reason"), 300),
        )
    if not found:
        raise LlmFormatError("The model reply did not rank any clip.")
    return found


class ClipRanker:
    """Asks the model which suggestions would work best as Shorts on this channel."""

    def __init__(self, settings: Settings, model: TextModel, wait: Wait | None = None) -> None:
        self.settings = settings
        self.model = model
        self.wait = wait

    def _final_round(
        self,
        source_title: str,
        asked: Sequence[ClipCandidate],
        found: dict[str, Pick],
        segments: Sequence[StoredSegment],
        replayed: Collection[str],
    ) -> dict[str, Pick]:
        """The leaders judged against each other. No other moment may then score above the
        weakest of them. The first scores stay when this round fails."""
        leaders = sorted(
            (c for c in asked if c.key in found), key=lambda c: (-found[c.key].score, c.rank)
        )[:FINALISTS]
        try:
            again = self._judge(
                source_title, leaders, segments, replayed, system=prompts.FINAL_SYSTEM
            )
        except LlmError as exc:
            logger.warning("AI final comparison skipped: %s", exc)
            return found
        ceiling = min(pick.score for pick in again.values())
        ahead = {c.key for c in leaders}
        merged = {
            key: pick if key in ahead else replace(pick, score=min(pick.score, ceiling))
            for key, pick in found.items()
        }
        return merged | again

    def _judge(
        self,
        source_title: str,
        batch: Sequence[ClipCandidate],
        segments: Sequence[StoredSegment],
        replayed: Collection[str],
        system: str = prompts.PICKS_SYSTEM,
    ) -> dict[str, Pick]:
        clips = []
        for number, c in enumerate(batch, start=1):
            start, end = c.effective_start_s, c.effective_end_s
            text = " ".join(s.text for s in segments if s.end_s > start and s.start_s < end)
            loud = " (loud reaction)" if any("loudness" in m for m in c.methods) else ""
            hot = " (viewers replayed this a lot)" if c.key in replayed else ""
            clips.append((number, end - start, _excerpt(text) + loud + hot))
        prompt = prompts.picks_prompt(
            clips, source_title=source_title, channel=self.settings.channel_profile
        )
        with us.feature_scope("clip-picks"):
            reply = _patiently(self.model, system, prompt, self.wait)
        return parse_picks(reply, [c.key for c in batch])

    def rank(
        self,
        sha256: str,
        source_title: str,
        candidates: Sequence[ClipCandidate],
        segments: Sequence[StoredSegment],
        replayed: Collection[str] = (),
    ) -> dict[str, Pick]:
        """Picks for the best-scoring candidates, stored for the pages. Empty on failure.

        ``replayed`` holds the keys of moments that viewers of the source video replayed a lot;
        they are judged first. Moments are sent in batches, and a failed batch keeps what the
        earlier ones answered.
        """
        asked = sorted(candidates, key=lambda c: (c.key not in replayed, c.rank))[:MAX_RANKED]
        found: dict[str, Pick] = {}
        complete = True
        for first in range(0, len(asked), RANK_BATCH):
            batch = asked[first : first + RANK_BATCH]
            try:
                found |= self._judge(source_title, batch, segments, replayed)
            except LlmError as exc:
                logger.warning("AI clip ranking stopped after %d moment(s): %s", len(found), exc)
                complete = False
                break
        if not found:
            return {}
        if complete and len(found) > FINALISTS:
            found = self._final_round(source_title, asked, found, segments, replayed)
        target = assert_safe_output_path(
            picks_path(self.settings, sha256),
            originals_root=self.settings.originals_dir,
            allowed_roots=[self.settings.derived_dir],
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f".{target.name}.partial")
        data = {key: asdict(pick) for key, pick in found.items()}
        partial.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        partial.replace(target)
        return found


class SceneChooser:
    """Asks the model where each chosen Short should start and end."""

    def __init__(self, model: TextModel, wait: Wait | None = None) -> None:
        self.model = model
        self.wait = wait

    def choose(
        self,
        source_title: str,
        moments: Sequence[tuple[str, float, float, float, float]],
        segments: Sequence[StoredSegment],
    ) -> dict[str, tuple[float, float]]:
        """``(start, end)`` by key for ``(key, start, end, low, high)`` moments.

        ``low`` and ``high`` bound the context shown to the model. Answers that do not keep
        part of the moment are dropped; empty when the model fails.
        """
        asked = []
        lines: dict[int, dict[int, StoredSegment]] = {}
        for number, (_, start, end, low, high) in enumerate(moments, start=1):
            first = max(low, start - CONTEXT_BEFORE_S)
            last = min(high, end + CONTEXT_AFTER_S)
            near = [s for s in segments if s.start_s >= first and s.end_s <= last]
            lines[number] = dict(enumerate(near, start=1))
            shown = [
                (n, s.start_s - start, s.text, s.end_s > start and s.start_s < end)
                for n, s in lines[number].items()
            ]
            asked.append((number, shown))
        if not asked:
            return {}
        prompt = prompts.scenes_prompt(asked, source_title=source_title)
        try:
            with us.feature_scope("clip-scenes"):
                reply = _patiently(self.model, prompts.SCENES_SYSTEM, prompt, self.wait)
            rows = md.extract_json(reply).get("scenes")
        except LlmError as exc:
            logger.warning("AI clip boundaries skipped: %s", exc)
            return {}
        found: dict[str, tuple[float, float]] = {}
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            asked_id = _line(row.get("id"))
            if asked_id not in lines:
                continue
            first_line = lines[asked_id].get(_line(row.get("first")))
            last_line = lines[asked_id].get(_line(row.get("last")))
            key, start, end, _, _ = moments[asked_id - 1]
            if first_line is None or last_line is None:
                continue
            low_s, high_s = first_line.start_s, last_line.end_s
            if low_s < high_s and low_s < end and high_s > start:
                found[key] = (low_s, high_s)
        return found


def _line(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


class SubtitleWriter:
    """English subtitle lines written by the model from the transcript, keeping its timing."""

    def __init__(self, model: TextModel) -> None:
        self.model = model

    def write(
        self,
        segments: Sequence[StoredSegment],
        language: str,
        source_title: str,
        start_s: float,
    ) -> list[TranscriptSegment]:
        """One English segment per spoken segment, timed from ``start_s``.

        Raises an :class:`~iftyedits.core.errors.LlmError` when the model cannot give a line
        for every segment.
        """
        english: list[str] = []
        for first in range(0, len(segments), SUBTITLE_BATCH):
            batch = segments[first : first + SUBTITLE_BATCH]
            prompt = prompts.subtitle_prompt(
                [(n, s.text) for n, s in enumerate(batch, start=1)],
                language=language,
                source_title=source_title,
            )
            with us.feature_scope("subtitles"):
                reply = self.model.complete(
                    prompts.SUBTITLE_SYSTEM, prompt, max_tokens=MAX_OUTPUT_TOKENS
                )
            english.extend(parse_lines(reply, len(batch)))
        if segments and not any(english):
            raise LlmFormatError("The model gave no subtitle text.")
        return [
            TranscriptSegment(max(0.0, s.start_s - start_s), max(0.0, s.end_s - start_s), line)
            for s, line in zip(segments, english, strict=True)
            if line
        ]


def parse_lines(reply: str, count: int) -> list[str]:
    """``count`` subtitle lines, in order. An empty line means nothing was said."""
    rows = md.extract_json(reply).get("lines")
    found: dict[int, str] = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and isinstance(row.get("id"), int):
            found[row["id"]] = md.clean_text(row.get("english"), 500)
    missing = [n for n in range(1, count + 1) if n not in found]
    if missing:
        raise LlmFormatError(f"The model left out {len(missing)} subtitle line(s).")
    return [found[n] for n in range(1, count + 1)]
