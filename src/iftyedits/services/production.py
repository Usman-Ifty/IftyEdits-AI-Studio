"""One-click production: link or video in, several separate vertical Shorts out.

Moments the owner asked for (a time range, or words said in the scene) are made first and are
always made; the automatic picks fill the rest and never repeat them. When only asked-for time
ranges of a link are wanted, just the stretches around them are fetched.

The stages reuse the services that already exist (fetch, prepare, transcribe, analyse,
render), run one after another inside a single job. Every stage skips work that is already
stored, so retrying a failed or cancelled production only does what is still missing.

Clips are rendered one at a time (an FFmpeg encode already uses the machine well) and each
clip is isolated: a failed clip is recorded and the rest continue, and finished exports are
never touched. A cancelled job stops between steps and keeps what is finished.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from iftyedits.core.clip_models import ClipCandidate, ClipDecision
from iftyedits.core.errors import ClipAnalysisError, IftyEditsError, JobCancelledError
from iftyedits.core.highlights import crosses_join
from iftyedits.core.models import StoredSegment
from iftyedits.core.moments import Limits, joined_order, part_around, separate, widen
from iftyedits.core.protocols import CancelToken
from iftyedits.core.shorts import (
    CAPTION_LANGUAGES,
    CAPTION_PRESETS,
    CAPTIONS_ENGLISH,
    LAYOUT_CROP,
    LAYOUT_FULL,
    LAYOUT_SPLIT,
    CaptionStyle,
    ShortConfig,
    apply_layout,
)
from iftyedits.core.wanted import EXAMPLE, Wanted, clock, find_moments, parse_wanted
from iftyedits.services.ai_clips import SceneChooser
from iftyedits.services.shorts import ShortService
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.shorts import KIND_EXPORT, ShortProject

logger = logging.getLogger(__name__)

Progress = Callable[[float, str], None]

STAGE_SHARES: tuple[tuple[str, float], ...] = (
    ("fetch", 0.15),
    ("prepare", 0.15),
    ("transcribe", 0.30),
    ("analyze", 0.05),
    ("render", 0.35),
)
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"
STATUS_SELECTED = "selected"
LAYOUT_AUTO = "auto"
LAYOUT_CHOICES = (LAYOUT_AUTO, LAYOUT_SPLIT, LAYOUT_FULL, LAYOUT_CROP)
HEAT_WEIGHT = 15.0
"""Most points a "most replayed" stretch adds to the studio's own score when no AI ranked."""
HOT = 0.6
"""Replay level from which the AI is told that viewers replayed a moment."""
JOIN_MAX_S = 120.0
"""Longest joined Short made automatically."""
JOIN_MAX_PARTS = 4
AI_UNAVAILABLE = (
    "The AI could not rank the moments (busy or over its limit), so the app picked them with "
    "its own scoring. Paste the link again later for AI picks; nothing is downloaded again."
)


@dataclass(frozen=True, slots=True)
class ProductionOptions:
    """Choices for one production. Defaults suit a first run."""

    max_clips: int = 5
    min_score: float = 40.0
    caption_preset: str = "highlight"
    model: str | None = None
    language: str | None = None
    force: bool = False
    min_duration_s: float = 10.0
    max_duration_s: float = 90.0
    min_gap_s: float = 5.0
    """Selected Shorts must be at least this far apart (no near-identical moments)."""
    review_only: bool = False
    """Choose the clips and stop before rendering, so they can be reviewed first."""
    layout: str = LAYOUT_AUTO
    """``"auto"``: a video with a face camera shows that camera on top and the game below, any
    other video is cropped to fill the screen. The other values force one layout."""
    caption_language: str = CAPTIONS_ENGLISH
    """Captions translated into English (speech that is already English is left as it is), or
    ``"spoken"`` for the words as said."""
    wanted: tuple[str, ...] = ()
    """Moments that must become Shorts: a time range ("2:47:10 - 2:48:30") or words said."""
    only_wanted: bool = False
    """Make just those moments, with no automatic picks."""
    min_ai_score: float = 55.0
    """When the AI ranked and some moments reach this score, weaker ones are not made."""
    join_best: bool = False
    """Also make one longer Short that plays the best moments one after another."""

    def validate(self) -> ProductionOptions:
        """Raise ``ValueError`` for settings that cannot work."""
        if not 1 <= self.max_clips <= 50:
            raise ValueError("Choose between 1 and 50 clips")
        if not 0 <= self.min_score <= 100 or not 0 <= self.min_ai_score <= 100:
            raise ValueError("The minimum score must be between 0 and 100")
        if not 0 < self.min_duration_s <= self.max_duration_s <= 180:
            raise ValueError("Clip length limits must satisfy 0 < min <= max <= 180 seconds")
        if self.min_gap_s < 0:
            raise ValueError("The gap between Shorts cannot be negative")
        if self.caption_preset not in CAPTION_PRESETS:
            raise ValueError(f"Unknown caption preset {self.caption_preset!r}")
        if self.layout not in LAYOUT_CHOICES:
            raise ValueError(f"Unknown layout {self.layout!r}")
        if self.caption_language not in CAPTION_LANGUAGES:
            raise ValueError(f"Unknown caption language {self.caption_language!r}")
        if self.only_wanted and not self.wanted:
            raise ValueError("Say which moments to make")
        for line in self.wanted:
            parse_wanted(line)
        return self

    def as_payload(self) -> dict[str, Any]:
        """JSON stored with the job."""
        return {
            "max_clips": self.max_clips,
            "min_score": self.min_score,
            "caption_preset": self.caption_preset,
            "model": self.model,
            "language": self.language,
            "force": self.force,
            "min_duration_s": self.min_duration_s,
            "max_duration_s": self.max_duration_s,
            "min_gap_s": self.min_gap_s,
            "review_only": self.review_only,
            "layout": self.layout,
            "caption_language": self.caption_language,
            "wanted": list(self.wanted),
            "only_wanted": self.only_wanted,
            "min_ai_score": self.min_ai_score,
            "join_best": self.join_best,
        }

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> ProductionOptions:
        """Rebuild options from a job payload, ignoring unknown keys."""
        known = {k: data[k] for k in cls.__dataclass_fields__ if k in data}
        if "wanted" in known:
            known["wanted"] = tuple(str(line) for line in known["wanted"] or ())
        return cls(**known).validate()


@dataclass(frozen=True, slots=True)
class Stages:
    """The work that comes before rendering. The worker supplies real implementations."""

    fetch: Callable[[str, Progress, CancelToken | None], int]
    prepare: Callable[[int, ProductionOptions, Progress, CancelToken | None], None]
    transcribe: Callable[[int, ProductionOptions, Progress, CancelToken | None], None]
    analyze: Callable[[int, ProductionOptions, Progress, CancelToken | None], None]


class MomentSource(Protocol):
    """Getting hold of moments of a linked video."""

    def fetch(
        self,
        url: str,
        include: Sequence[tuple[float, float]],
        progress: Progress,
        cancel: CancelToken | None,
    ) -> int:
        """Like :attr:`Stages.fetch`, also asking for these stretches of a long video."""

    def locate(self, url: str, start_s: float, end_s: float) -> tuple[int, float, float] | None:
        """``(video id, start, end)`` when this moment of the source video is stored."""

    def section(
        self,
        url: str,
        start_s: float,
        end_s: float,
        progress: Progress,
        cancel: CancelToken | None,
    ) -> None:
        """Fetch and store the stretch around one moment."""


@dataclass(frozen=True, slots=True)
class ManualClip:
    """A moment the owner chose, with what rendering needs to know about it."""

    video_id: int
    key: str
    title: str
    effective_start_s: float
    effective_end_s: float
    rank: int = 0
    score: float = 0.0
    adjusted_start_s: float | None = None
    adjusted_end_s: float | None = None


Clip = ClipCandidate | ManualClip


@dataclass(frozen=True, slots=True)
class ClipOutcome:
    """What happened to one chosen suggestion."""

    rank: int
    key: str
    title: str
    score: float
    start_s: float
    end_s: float
    status: str
    output: str | None = None
    width: int | None = None
    height: int | None = None
    duration_s: float | None = None
    has_audio: bool | None = None
    reused: bool = False
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Stored in the job result."""
        return {
            "rank": self.rank,
            "key": self.key,
            "title": self.title,
            "score": round(self.score, 1),
            "start_s": round(self.start_s, 2),
            "end_s": round(self.end_s, 2),
            "status": self.status,
            "output": self.output,
            "width": self.width,
            "height": self.height,
            "duration_s": self.duration_s,
            "has_audio": self.has_audio,
            "reused": self.reused,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class ProductionReport:
    """The final summary of a production."""

    video_id: int
    clips: tuple[ClipOutcome, ...]
    candidates_found: int
    note: str = ""
    stage_notes: dict[str, str] = field(default_factory=dict)

    @property
    def succeeded(self) -> int:
        """Clips with a verified export."""
        return sum(1 for c in self.clips if c.status == STATUS_SUCCEEDED)

    @property
    def failed(self) -> int:
        """Clips that could not be rendered."""
        return sum(1 for c in self.clips if c.status == STATUS_FAILED)

    def as_result(self) -> dict[str, Any]:
        """Stored on the job so the Jobs and Exports pages can show the summary."""
        return {
            "video_id": self.video_id,
            "candidates_found": self.candidates_found,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "clips": [c.as_dict() for c in self.clips],
            "note": self.note,
            "stages": self.stage_notes,
        }

    def failure_message(self) -> str | None:
        """Why the whole production failed, or None when at least one Short was made.

        A run that tried to render clips and exported none must not look like a success.
        """
        rendered = [c for c in self.clips if c.status in (STATUS_SUCCEEDED, STATUS_FAILED)]
        if not rendered or self.succeeded:
            return None
        reasons = "; ".join(
            dict.fromkeys(f"{c.error or 'unknown error'}" for c in rendered if c.error)
        )
        return f"No Shorts could be exported ({self.failed} failed). {reasons}".strip()

    def summary(self) -> str:
        """One line for the jobs list."""
        if not self.clips:
            return self.note or "No clip suggestions met the settings"
        if self.clips and all(c.status == STATUS_SELECTED for c in self.clips):
            return f"{len(self.clips)} Short(s) selected for review"
        text = f"{self.succeeded} of {len(self.clips)} Shorts exported"
        return f"{text}, {self.failed} failed" if self.failed else text


def select_candidates(
    candidates: list[ClipCandidate],
    options: ProductionOptions,
    ai_scores: Mapping[str, int] | None = None,
    heat: Mapping[str, float] | None = None,
    taken: Sequence[tuple[float, float]] = (),
) -> list[ClipCandidate]:
    """The suggestions to render: best first, never rejected ones, favourites before the rest.

    Policy: skip rejected suggestions, scores below ``min_score`` and lengths outside the
    duration limits; take favourites first, then by rank; skip a suggestion that overlaps an
    already chosen one or starts within ``min_gap_s`` of it, so two Shorts never show the same
    moment. Fewer than ``max_clips`` is normal: weak clips are never added to fill the count.

    With ``ai_scores`` (candidate key to 0-100) the model's score replaces the studio's score
    for the clips it judged, and those come before unjudged ones. Clips the model did not judge
    are ordered by score plus a bonus for ``heat`` (how replayed they are, 0-1). ``taken``
    ranges are already being made into Shorts and are not repeated.
    """
    scores = ai_scores or {}
    replayed = heat or {}
    usable = [
        c
        for c in candidates
        if c.decision is not ClipDecision.REJECTED
        and scores.get(c.key, c.score) >= options.min_score
        and options.min_duration_s
        <= c.effective_end_s - c.effective_start_s
        <= options.max_duration_s
    ]
    if any(scores.get(c.key, -1) >= options.min_ai_score for c in usable):
        usable = [
            c
            for c in usable
            if c.decision is ClipDecision.FAVORITE or scores.get(c.key, -1) >= options.min_ai_score
        ]
    usable.sort(
        key=lambda c: (
            c.decision is not ClipDecision.FAVORITE,
            c.key not in scores,
            -scores.get(c.key, 0),
            -(c.score + HEAT_WEIGHT * replayed.get(c.key, 0.0)) if replayed else 0.0,
            c.rank,
        )
    )
    chosen: list[ClipCandidate] = []
    for candidate in usable:
        if len(chosen) >= options.max_clips:
            break
        lo, hi = candidate.effective_start_s, candidate.effective_end_s
        used = [*taken, *((c.effective_start_s, c.effective_end_s) for c in chosen)]
        if any(
            lo < end + options.min_gap_s and start < hi + options.min_gap_s for start, end in used
        ):
            continue
        chosen.append(candidate)
    return chosen


def _untouched_range(project: ShortProject, candidate: ClipCandidate) -> bool:
    """True when nobody has moved this Short's start or end."""
    if candidate.adjusted_start_s is not None or candidate.adjusted_end_s is not None:
        return False
    return (
        abs(project.config.start_s - project.original_start_s) < 0.01
        and abs(project.config.end_s - project.original_end_s) < 0.01
    )


def scene_ranges(
    chosen: Sequence[ClipCandidate],
    segments: Sequence[StoredSegment],
    limits: Limits,
    chooser: SceneChooser | None,
    source_title: str,
) -> dict[str, tuple[float, float]]:
    """Where each chosen Short starts and ends.

    The model, when there is one, picks the lines that hold the build-up and the payoff. Every
    range then gets a little time before and after it, or more when the model gave none, and two
    Shorts never run into each other's moment.
    """
    cores = {c.key: (c.effective_start_s, c.effective_end_s) for c in chosen}
    picked: Mapping[str, tuple[float, float]] = {}
    if chooser is not None:
        moments = [
            (key, start, end, *part_around(start, end, limits))
            for key, (start, end) in cores.items()
        ]
        picked = chooser.choose(source_title, moments, segments)
    ranges = []
    for key, (start, end) in cores.items():
        answer = picked.get(key)
        if answer is not None and 8.0 <= answer[1] - answer[0] <= limits.max_length_s:
            ranges.append((key, *widen(*answer, segments, limits, lead_s=1.5, tail_s=2.0)))
        else:
            ranges.append((key, *widen(start, end, segments, limits)))
    # a model answer may drop part of the chosen moment, so neighbours meet on what was kept
    kept = {key: (max(cores[key][0], start), min(cores[key][1], end)) for key, start, end in ranges}
    return separate(ranges, kept)


class ProductionService:
    """Runs the whole pipeline for a link or an already stored video."""

    def __init__(
        self,
        stages: Stages,
        shorts: ShortService,
        clips: ClipRepository,
        *,
        rank: Callable[[int, list[ClipCandidate]], Mapping[str, int]] | None = None,
        joins: Callable[[int], Sequence[float]] | None = None,
        describe: Callable[[int], None] | None = None,
        bounds: Callable[[int, list[ClipCandidate], float], Mapping[str, tuple[float, float]]]
        | None = None,
        titles: Callable[[int], Mapping[str, str]] | None = None,
        heat: Callable[[int, list[ClipCandidate]], Mapping[str, float]] | None = None,
        moments: MomentSource | None = None,
    ) -> None:
        self.stages = stages
        self.shorts = shorts
        self.clips = clips
        self.rank = rank
        """The AI model's score per candidate key, when a model is configured."""
        self.joins = joins
        """Where separate parts of a long video were joined; no Short may run across one."""
        self.describe = describe
        """Writes the upload text of a finished Short, when a model is configured."""
        self.bounds = bounds
        """``(start, end)`` per candidate key: the moment with build-up and payoff."""
        self.titles = titles
        """A better title per candidate key, from the AI model's ranking."""
        self.heat = heat
        """How replayed each candidate is (0-1), when the source reports it."""
        self.moments = moments
        """Fetches asked-for stretches of a linked video."""

    def run(
        self,
        *,
        url: str | None,
        video_id: int | None,
        options: ProductionOptions,
        progress: Progress,
        cancel: CancelToken | None = None,
    ) -> ProductionReport:
        """Produce Shorts. Raises only for failures that stop the whole job."""
        options.validate()
        if (url is None) == (video_id is None):
            raise ValueError("Give either a link or a stored video")
        offset = 0.0
        shares = dict(STAGE_SHARES)

        def stage(name: str) -> Progress:
            base = offset

            def report(fraction: float, message: str) -> None:
                progress(min(0.999, base + shares[name] * max(0.0, min(1.0, fraction))), message)

            return report

        def advance(name: str) -> None:
            nonlocal offset
            offset += shares[name]
            progress(min(0.999, offset), "")

        def check() -> None:
            if cancel is not None and cancel.is_set():
                raise JobCancelledError("Production cancelled; finished Shorts were kept")

        asked = [parse_wanted(line) for line in options.wanted]
        spans = [w.span for w in asked if w.span is not None]
        # only times of a link: just those stretches are needed, not the whole video
        sections_only = (
            options.only_wanted
            and url is not None
            and self.moments is not None
            and len(spans) == len(asked)
        )
        if not sections_only:
            if url is not None and spans and self.moments is not None:
                video_id = self.moments.fetch(url, spans, stage("fetch"), cancel)
            elif url is not None:
                video_id = self.stages.fetch(url, stage("fetch"), cancel)
            advance("fetch")
            if video_id is None:  # pragma: no cover - guarded above
                raise IftyEditsError("No video to process")
            check()
            self.stages.prepare(video_id, options, stage("prepare"), cancel)
            advance("prepare")
            check()
            self.stages.transcribe(video_id, options, stage("transcribe"), cancel)
            advance("transcribe")
            check()
            self.stages.analyze(video_id, options, stage("analyze"), cancel)
            advance("analyze")
            check()

        manual: list[ManualClip] = []
        failed: list[ClipOutcome] = []
        ready = {video_id}
        if sections_only:
            offset = shares["fetch"]

        def waiting(_fraction: float, message: str) -> None:
            # work on single moments only changes the message, so the bar never runs back
            progress(min(0.999, offset), message)

        for wanted in asked:
            check()
            try:
                clip = self._asked(wanted, url, video_id, options, waiting, cancel, ready)
                manual.append(clip)
            except JobCancelledError:
                raise
            except IftyEditsError as exc:
                logger.warning("Asked-for moment not made: %s", exc)
                failed.append(
                    ClipOutcome(0, "", wanted.text, 0.0, 0.0, 0.0, STATUS_FAILED, error=str(exc))
                )

        found: list[ClipCandidate] = []
        chosen: list[ClipCandidate] = []
        scores: Mapping[str, int] = {}
        ranges: Mapping[str, tuple[float, float]] = {}
        names: Mapping[str, str] = {}
        note = ""
        if not options.only_wanted:
            if video_id is None:  # pragma: no cover - only sections_only leaves it unset
                raise IftyEditsError("No video to process")
            analysis = self.clips.current(video_id)
            if analysis is None:
                raise ClipAnalysisError("Analysis finished without stored suggestions")
            found = self.clips.candidates(analysis.id)
            edges = self.joins(video_id) if self.joins else ()
            whole = [
                c for c in found if not crosses_join(edges, c.effective_start_s, c.effective_end_s)
            ]
            if self.rank and whole:
                progress(min(0.999, offset), "Choosing the best moments")
                scores = self.rank(video_id, whole)
                if not scores:
                    note = AI_UNAVAILABLE
            chosen = select_candidates(
                whole,
                options,
                scores,
                self.heat(video_id, whole) if self.heat else None,
                [(m.effective_start_s, m.effective_end_s) for m in manual
                 if m.video_id == video_id],
            )  # fmt: skip
            names = self.titles(video_id) if self.titles else {}
            if scores and chosen and len(chosen) < options.max_clips:
                note = (
                    f"Only {len(chosen)} moment(s) were strong enough; weaker ones were left out."
                )
            if (
                scores
                and chosen
                and max(scores.get(c.key, 0) for c in chosen) < (options.min_ai_score)
            ):
                note = "The AI found no strong moment in this video. These are the best of it."
            if chosen and self.bounds and not options.review_only:
                progress(min(0.999, offset), "Finding where each Short should start and end")
                ranges = self.bounds(video_id, chosen, options.max_duration_s)
            if not chosen and not manual and not failed:
                none = (
                    "The analysis found no suggestions" if not found
                    else f"No suggestion reached the minimum score of {options.min_score:g}. "
                    "Lower the minimum score or review the suggestions on the Clips page."
                )  # fmt: skip
                return ProductionReport(video_id, (), len(found), none)
        clips: list[Clip] = [*manual, *chosen]
        if failed:
            reasons = "; ".join(f"“{f.title}”: {f.error}" for f in failed)
            note = f"Not made: {reasons} {note}".strip()
        final_id = video_id or (manual[0].video_id if manual else 0)
        if options.review_only:
            picked = tuple(
                ClipOutcome(
                    c.rank, c.key, c.title, c.score, c.effective_start_s, c.effective_end_s,
                    STATUS_SELECTED,
                )
                for c in clips
            )  # fmt: skip
            return ProductionReport(
                final_id, picked, len(found),
                "Review only: nothing was rendered. Open the Clips page, then run again "
                "without review.",
            )  # fmt: skip
        if sections_only:
            offset = 1.0 - shares["render"]
        render = stage("render")
        outcomes: list[ClipOutcome] = list(failed)
        for index, candidate in enumerate(clips):
            check()
            title = names.get(candidate.key) or candidate.title
            label = f"Clip {index + 1} of {len(clips)}: {title}"

            def clip_progress(
                fraction: float, message: str, i: int = index, text: str = label
            ) -> None:
                render((i + fraction) / len(clips), f"{text} ({message})" if message else text)

            outcomes.append(
                self._render_one(
                    candidate,
                    options,
                    clip_progress,
                    cancel,
                    ranges.get(candidate.key),
                    names.get(candidate.key, ""),
                )
            )
            render((index + 1) / len(clips), label)
        if options.join_best:
            check()
            render(1.0, "Joining the best moments")
            made = [
                (clip, float(scores.get(clip.key, clip.score)), outcome)
                for clip, outcome in zip(clips, outcomes[len(failed) :], strict=True)
            ]
            joined = self._join_best(final_id, made, render, cancel)
            if isinstance(joined, str):
                note = f"{note} {joined}".strip()
            else:
                outcomes.append(joined)
        return ProductionReport(final_id, tuple(outcomes), len(found), note)

    def _join_best(
        self,
        video_id: int,
        made: Sequence[tuple[Clip, float, ClipOutcome]],
        progress: Progress,
        cancel: CancelToken | None,
    ) -> ClipOutcome | str:
        """One Short out of the best finished ones, or why there is none."""
        try:
            parts = []
            for clip, score, outcome in made:
                if outcome.status != STATUS_SUCCEEDED or clip.video_id != video_id:
                    continue
                project = self.shorts.open_project(video_id, clip.key)
                config = project.config
                parts.append((project.id, score, config.start_s, config.end_s))
            ids = joined_order(parts, JOIN_MAX_S, JOIN_MAX_PARTS)
            if not ids:
                return (
                    f"No joined Short: two finished moments must fit in {JOIN_MAX_S:.0f} seconds."
                )
            joined = self.shorts.join(ids)
            config = joined.config
            outcome = ClipOutcome(
                0, joined.candidate_key, joined.title, 0.0, config.start_s,
                config.start_s + config.total_s, STATUS_FAILED,
            )  # fmt: skip
            request = self.shorts.request_render(joined.id, KIND_EXPORT, queue_job=False)
            if not request.created and request.render.active:
                return "The joined Short is already being made."
            report = self.shorts.run_render(
                request.render.id,
                progress=lambda _fraction, message: progress(1.0, f"Joining: {message}"),
                cancel=cancel,
            )
        except JobCancelledError:
            raise
        except IftyEditsError as exc:
            logger.warning("Joined Short failed: %s", exc)
            return f"The joined Short could not be made: {exc}"
        if self.describe is not None:
            try:
                self.describe(joined.id)
            except Exception as exc:  # upload text is optional; the export is finished
                logger.warning("Upload text for the joined Short skipped: %s", exc)
        out = report.verified
        return replace(
            outcome,
            status=STATUS_SUCCEEDED,
            output=str(report.output_path),
            width=out.width,
            height=out.height,
            duration_s=out.duration_s,
            has_audio=out.has_audio,
        )

    def _asked(
        self,
        wanted: Wanted,
        url: str | None,
        video_id: int | None,
        options: ProductionOptions,
        report: Progress,
        cancel: CancelToken | None,
        ready: set[int | None],
    ) -> ManualClip:
        """The Short for one requested moment, fetching its stretch of the video if needed."""
        span = wanted.span
        if span is None:
            if video_id is None:  # pragma: no cover - words always process the video
                raise IftyEditsError("No video to search")
            return self._by_words(wanted, video_id, options)
        if url is not None and self.moments is not None:
            place = self.moments.locate(url, *span)
            if place is None:
                self.moments.section(url, *span, report, cancel)
                place = self.moments.locate(url, *span)
            if place is None:
                raise IftyEditsError("That moment could not be fetched.")
            target, start, end = place
        elif video_id is not None:
            target, (start, end) = video_id, span
        else:  # pragma: no cover - a link always has a moment source
            raise IftyEditsError("No video to cut from")
        if target not in ready:
            self.stages.prepare(target, options, report, cancel)
            self.stages.transcribe(target, options, report, cancel)
            self.stages.analyze(target, options, report, cancel)
            ready.add(target)
        info = self.shorts.source_info(target)
        if start >= info.duration_s:
            raise IftyEditsError(
                f"That time is past the end of the video ({clock(info.duration_s)} long)."
            )
        said = " ".join(s.text.strip() for s in self.shorts.segments(target, start, end))
        title = " ".join(said.split()[:9]) or f"Moment at {wanted.text}"
        project = self.shorts.create_manual(target, start, end, title)
        return ManualClip(
            target,
            project.candidate_key,
            project.title,
            project.config.start_s,
            project.config.end_s,
        )

    def _by_words(self, wanted: Wanted, video_id: int, options: ProductionOptions) -> ManualClip:
        info = self.shorts.source_info(video_id)
        segments = self.shorts.segments(video_id, 0.0, info.duration_s)
        edges = tuple(self.joins(video_id)) if self.joins else ()
        scenes = find_moments(
            segments, wanted.text, max_length_s=options.max_duration_s, joins=edges, limit=1
        )
        if not scenes:
            raise IftyEditsError(
                "Nobody says those words in the downloaded video. Type the time of the scene "
                f"instead, for example {EXAMPLE}."
            )
        start, end = widen(
            scenes[0].start_s,
            scenes[0].end_s,
            segments,
            Limits(info.duration_s, options.max_duration_s, edges),
        )
        said = " ".join(scenes[0].lines.split()[:9])
        project = self.shorts.create_manual(video_id, start, end, said or wanted.text)
        return ManualClip(
            video_id,
            project.candidate_key,
            project.title,
            project.config.start_s,
            project.config.end_s,
        )

    def _frame(self, project_id: int, config: ShortConfig, layout: str) -> None:
        """Choose the layout, and automatic framing for a Short that was never framed.

        With ``"auto"`` a Short whose framing the user (or an earlier run) already set is left
        alone: a crop other than the default centre, a stored moving path or another layout.
        An untouched Short of a video with a face camera is split: the talking person's camera
        on top, the game below. Without a camera, a clip where a person is the picture is
        cropped to follow them (a moving window, then a steady one from the detail heuristic,
        then the centre) and any other clip shows the whole picture. A failure never stops
        the export.
        """
        touched = config.crop_position != 0.5 or bool(config.crop_path) or bool(config.view_changes)
        if layout == LAYOUT_AUTO and (config.layout != LAYOUT_CROP or touched):
            return
        if layout == LAYOUT_SPLIT and config.layout == LAYOUT_SPLIT:
            return  # keep the box and position the user may have corrected
        if layout == LAYOUT_FULL:
            if config.layout != LAYOUT_FULL:
                self.shorts.save_config(project_id, apply_layout(config, LAYOUT_FULL))
            return
        if layout == LAYOUT_CROP and config.layout != LAYOUT_CROP:
            config = apply_layout(config, LAYOUT_CROP)
            self.shorts.save_config(project_id, config)
        if layout != LAYOUT_CROP:
            camera = None
            try:
                camera = self.shorts.find_facecam(project_id)
            except Exception as exc:
                logger.info("Face camera search skipped: %s", exc)
            if camera is not None:
                split = apply_layout(config, LAYOUT_SPLIT, camera.box, camera.reach, camera.side)
                self.shorts.save_config(project_id, split)
                return
            if config.layout != LAYOUT_CROP:
                config = apply_layout(config, LAYOUT_CROP)
                self.shorts.save_config(project_id, config)
        if touched:
            return
        if layout != LAYOUT_CROP and self._is_screen(project_id):
            self.shorts.save_config(project_id, apply_layout(config, LAYOUT_FULL))
            return
        try:
            path = self.shorts.suggest_path(project_id)
            if path.method == "follow":
                self.shorts.save_config(
                    project_id,
                    replace(config, crop_position=path.keyframes[0][1], crop_path=path.keyframes),
                )
                return
            if path.method == "steady":
                self.shorts.save_config(
                    project_id, replace(config, crop_position=path.keyframes[0][1])
                )
                return
        except Exception as exc:
            logger.info("Moving framing skipped: %s", exc)
        try:
            suggestion = self.shorts.suggest_crop(project_id)
            if suggestion.method == "detail":
                self.shorts.save_config(
                    project_id, replace(config, crop_position=suggestion.position)
                )
        except Exception as exc:
            logger.info("Auto framing skipped: %s", exc)

    def _is_screen(self, project_id: int) -> bool:
        """True when it is known that no person fills the picture, so none of it may be cut."""
        try:
            return self.shorts.shows_person(project_id) is False
        except Exception as exc:
            logger.info("Could not tell what the clip shows: %s", exc)
            return False

    def _render_one(
        self,
        candidate: Clip,
        options: ProductionOptions,
        progress: Progress,
        cancel: CancelToken | None,
        timing: tuple[float, float] | None = None,
        title: str = "",
    ) -> ClipOutcome:
        base = ClipOutcome(
            candidate.rank,
            candidate.key,
            title or candidate.title,
            candidate.score,
            candidate.effective_start_s,
            candidate.effective_end_s,
            STATUS_FAILED,
        )
        try:
            project = self.shorts.open_project(candidate.video_id, candidate.key)
            config = project.config
            wanted = replace(config, caption_language=options.caption_language)
            if config.captions.preset != options.caption_preset and (
                config.captions == CaptionStyle()
            ):
                wanted = replace(wanted, captions=CaptionStyle.from_preset(options.caption_preset))
            if (
                timing is not None
                and isinstance(candidate, ClipCandidate)
                and _untouched_range(project, candidate)
            ):
                wanted = replace(wanted, start_s=timing[0], end_s=timing[1])
            if wanted != config:
                config = wanted
                self.shorts.save_config(project.id, config)
            if title and project.title == candidate.title:
                self.shorts.rename(project.id, title)
            if timing is not None:
                base = replace(base, start_s=config.start_s, end_s=config.end_s)
            # saving the framing must keep the chosen captions
            self._frame(project.id, config, options.layout)
            request = self.shorts.request_render(project.id, KIND_EXPORT, queue_job=False)
            render = request.render
            if not request.created and render.active:
                return replace(
                    base,
                    status=STATUS_SKIPPED,
                    error="This Short is already being rendered from the editor; not started again",
                )
            report = self.shorts.run_render(render.id, progress=progress, cancel=cancel)
        except JobCancelledError:
            raise
        except IftyEditsError as exc:
            logger.warning("Clip %s failed: %s", candidate.key[:8], exc)
            return replace(base, error=str(exc))
        except Exception as exc:
            logger.exception("Clip %s crashed", candidate.key[:8])
            return replace(base, error=f"Unexpected error: {type(exc).__name__}: {exc}")
        if self.describe is not None:
            try:
                self.describe(project.id)
            except Exception as exc:  # upload text is optional; the export is finished
                logger.warning("Upload text not written for %s: %s", candidate.key[:8], exc)
        v = report.verified
        return replace(
            base,
            status=STATUS_SUCCEEDED,
            output=str(report.output_path),
            width=v.width,
            height=v.height,
            duration_s=round(v.duration_s, 2),
            has_audio=v.has_audio,
            reused=not request.created,
        )
