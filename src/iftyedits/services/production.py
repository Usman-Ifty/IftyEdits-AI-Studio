"""One-click production: link or video in, several separate vertical Shorts out.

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
from typing import Any

from iftyedits.core.clip_models import ClipCandidate, ClipDecision
from iftyedits.core.errors import ClipAnalysisError, IftyEditsError, JobCancelledError
from iftyedits.core.highlights import crosses_join
from iftyedits.core.models import StoredSegment
from iftyedits.core.moments import Limits, part_around, separate, widen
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

    def validate(self) -> ProductionOptions:
        """Raise ``ValueError`` for settings that cannot work."""
        if not 1 <= self.max_clips <= 50:
            raise ValueError("Choose between 1 and 50 clips")
        if not 0 <= self.min_score <= 100:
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
        }

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> ProductionOptions:
        """Rebuild options from a job payload, ignoring unknown keys."""
        known = {k: data[k] for k in cls.__dataclass_fields__ if k in data}
        return cls(**known).validate()


@dataclass(frozen=True, slots=True)
class Stages:
    """The work that comes before rendering. The worker supplies real implementations."""

    fetch: Callable[[str, Progress, CancelToken | None], int]
    prepare: Callable[[int, ProductionOptions, Progress, CancelToken | None], None]
    transcribe: Callable[[int, ProductionOptions, Progress, CancelToken | None], None]
    analyze: Callable[[int, ProductionOptions, Progress, CancelToken | None], None]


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
) -> list[ClipCandidate]:
    """The suggestions to render: best first, never rejected ones, favourites before the rest.

    Policy: skip rejected suggestions, scores below ``min_score`` and lengths outside the
    duration limits; take favourites first, then by rank; skip a suggestion that overlaps an
    already chosen one or starts within ``min_gap_s`` of it, so two Shorts never show the same
    moment. Fewer than ``max_clips`` is normal: weak clips are never added to fill the count.

    With ``ai_scores`` (candidate key to 0-100) the model's score replaces the studio's score
    for the clips it judged, and those come before unjudged ones.
    """
    scores = ai_scores or {}
    usable = [
        c
        for c in candidates
        if c.decision is not ClipDecision.REJECTED
        and scores.get(c.key, c.score) >= options.min_score
        and options.min_duration_s
        <= c.effective_end_s - c.effective_start_s
        <= options.max_duration_s
    ]
    usable.sort(
        key=lambda c: (
            c.decision is not ClipDecision.FAVORITE,
            c.key not in scores,
            -scores.get(c.key, 0),
            c.rank,
        )
    )
    chosen: list[ClipCandidate] = []
    for candidate in usable:
        if len(chosen) >= options.max_clips:
            break
        lo, hi = candidate.effective_start_s, candidate.effective_end_s
        if any(
            lo < c.effective_end_s + options.min_gap_s
            and c.effective_start_s < hi + options.min_gap_s
            for c in chosen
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

        if url is not None:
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

        analysis = self.clips.current(video_id)
        if analysis is None:
            raise ClipAnalysisError("Analysis finished without stored suggestions")
        found = self.clips.candidates(analysis.id)
        edges = self.joins(video_id) if self.joins else ()
        whole = [
            c for c in found if not crosses_join(edges, c.effective_start_s, c.effective_end_s)
        ]
        scores: Mapping[str, int] = {}
        if self.rank and whole:
            progress(min(0.999, offset), "Choosing the best moments")
            scores = self.rank(video_id, whole)
        chosen = select_candidates(whole, options, scores)
        ranges: Mapping[str, tuple[float, float]] = {}
        names = self.titles(video_id) if self.titles else {}
        if chosen and self.bounds and not options.review_only:
            progress(min(0.999, offset), "Finding where each Short should start and end")
            ranges = self.bounds(video_id, chosen, options.max_duration_s)
        if not chosen:
            note = (
                "The analysis found no suggestions" if not found
                else f"No suggestion reached the minimum score of {options.min_score:g}. "
                "Lower the minimum score or review the suggestions on the Clips page."
            )  # fmt: skip
            return ProductionReport(video_id, (), len(found), note)
        if options.review_only:
            picked = tuple(
                ClipOutcome(
                    c.rank, c.key, c.title, c.score, c.effective_start_s, c.effective_end_s,
                    STATUS_SELECTED,
                )
                for c in chosen
            )  # fmt: skip
            return ProductionReport(
                video_id, picked, len(found),
                "Review only: nothing was rendered. Open the Clips page, then run again "
                "without review.",
            )  # fmt: skip
        render = stage("render")
        outcomes: list[ClipOutcome] = []
        for index, candidate in enumerate(chosen):
            check()
            title = names.get(candidate.key) or candidate.title
            label = f"Clip {index + 1} of {len(chosen)}: {title}"

            def clip_progress(
                fraction: float, message: str, i: int = index, text: str = label
            ) -> None:
                render((i + fraction) / len(chosen), f"{text} ({message})" if message else text)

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
            render((index + 1) / len(chosen), label)
        return ProductionReport(video_id, tuple(outcomes), len(found))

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
        touched = config.crop_position != 0.5 or bool(config.crop_path)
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
        candidate: ClipCandidate,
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
            if timing is not None and _untouched_range(project, candidate):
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
