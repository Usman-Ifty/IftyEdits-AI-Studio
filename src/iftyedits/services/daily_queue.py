"""The daily production queue: prepare one or two Shorts a day, never publish them.

``tick`` is safe to call as often as the worker likes. It (1) follows the renders of items
already proposed, retrying a failed render a few times before reporting it, and (2) when the
queue is switched on, proposes new Shorts up to the day's target from cleared sources only.
Nothing here uploads, schedules or publishes. Approving an item marks it as worth sending to the
Upload page, where the upload still needs the quality ticks and the owner's confirmation.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from iftyedits.core import daily as dq
from iftyedits.core.clip_models import ClipDecision
from iftyedits.core.errors import IftyEditsError
from iftyedits.services.quality_review import QualityReviewService
from iftyedits.services.shorts import ShortService
from iftyedits.storage.analytics import AnalyticsRepository
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.daily import (
    DailyRepository,
    EventRepository,
    QualityRepository,
    QueueItem,
    SettingsRepository,
)
from iftyedits.storage.publishing import PublishRepository
from iftyedits.storage.shorts import KIND_EXPORT, ShortRepository

logger = logging.getLogger(__name__)

ENABLED_KEY = "daily.enabled"
PER_DAY_KEY = "daily.per_day"
MIN_SCORE_KEY = "daily.min_score"
LAST_TICK_KEY = "worker.last_tick"
LAST_SUCCESS_KEY = "worker.last_success"
LAST_ERROR_KEY = "worker.last_error"
EVENT_SOURCE = "daily-queue"


@dataclass(frozen=True, slots=True)
class DailyConfig:
    """Owner's choices for the queue. Off until the owner switches it on."""

    enabled: bool = False
    per_day: int = dq.DEFAULT_PER_DAY
    min_score: float = dq.DEFAULT_MIN_SCORE


@dataclass(slots=True)
class TickReport:
    """What one tick did, for logs and the page."""

    proposed: list[int] = field(default_factory=list)
    ready: list[int] = field(default_factory=list)
    failed: list[int] = field(default_factory=list)
    skipped_rights: int = 0
    reviewed: list[int] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)
    """``(video id, reason)`` of every analysed source that was not used."""
    notes: list[str] = field(default_factory=list)
    """Plain reasons why nothing (more) was proposed."""
    errors: list[str] = field(default_factory=list)


class DailyQueueService:
    """Plan, follow, approve and reject the day's Shorts."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        shorts: ShortService | None = None,
        *,
        tz: str = "UTC",
        reviewer: QualityReviewService | None = None,
    ) -> None:
        self.conn = conn
        self.shorts = shorts
        self.tz = tz
        self.reviewer = reviewer
        self.quality = QualityRepository(conn)
        self.events = EventRepository(conn)
        self.repo = DailyRepository(conn)
        self.options = SettingsRepository(conn)
        self.clips = ClipRepository(conn)
        self.publishing = PublishRepository(conn)
        self.renders = ShortRepository(conn)
        self.analytics = AnalyticsRepository(conn)

    # ---------------------------------------------------------------- settings

    def config(self) -> DailyConfig:
        """The saved choices, with safe defaults for missing or damaged values."""
        try:
            per_day = int(self.options.get(PER_DAY_KEY, str(dq.DEFAULT_PER_DAY)))
        except ValueError:
            per_day = dq.DEFAULT_PER_DAY
        try:
            min_score = float(self.options.get(MIN_SCORE_KEY, str(dq.DEFAULT_MIN_SCORE)))
        except ValueError:
            min_score = dq.DEFAULT_MIN_SCORE
        return DailyConfig(
            self.options.get(ENABLED_KEY, "0") == "1",
            dq.clamp_per_day(per_day),
            min(100.0, max(0.0, min_score)),
        )

    def save_config(self, config: DailyConfig) -> DailyConfig:
        """Validate and save. Returns what was stored."""
        clean = DailyConfig(
            config.enabled,
            dq.clamp_per_day(config.per_day),
            min(100.0, max(0.0, config.min_score)),
        )
        self.options.set(ENABLED_KEY, "1" if clean.enabled else "0")
        self.options.set(PER_DAY_KEY, str(clean.per_day))
        self.options.set(MIN_SCORE_KEY, f"{clean.min_score:g}")
        return clean

    # -------------------------------------------------------------------- tick

    def tick(self, now: datetime | None = None) -> TickReport:
        """Follow renders, review finished ones, then plan more if the queue is on.

        Errors are reported (and kept in the persistent event log), not raised. The time of the
        last run and of the last clean run is saved, so the pages can show whether the worker is
        really doing its job.
        """
        moment = now or datetime.now(UTC)
        report = TickReport()
        self.options.set(LAST_TICK_KEY, moment.isoformat(timespec="seconds"))
        try:
            self._follow(report)
            self._review_ready(report)
            if not self.config().enabled:
                report.notes.append(
                    "The queue is switched off, so nothing was planned. "
                    "Switch it on and press Save first."
                )
            elif self.shorts is None:
                report.notes.append("The studio could not start its renderer; nothing was planned.")
            else:
                self._plan(dq.local_today(moment, self.tz), report)
        except IftyEditsError as exc:
            report.errors.append(str(exc))
            logger.warning("Daily queue stopped: %s", exc)
        for error in report.errors:
            self.events.add(EVENT_SOURCE, "error", error)
        if report.errors:
            stamp = moment.isoformat(timespec="seconds")
            self.options.set(LAST_ERROR_KEY, f"{stamp} {report.errors[0]}")
        else:
            self.options.set(LAST_SUCCESS_KEY, moment.isoformat(timespec="seconds"))
        return report

    def health(self) -> dict[str, str]:
        """When the queue last ran, last ran cleanly, and what went wrong last (empty = never)."""
        return {
            "last_tick": self.options.get(LAST_TICK_KEY),
            "last_success": self.options.get(LAST_SUCCESS_KEY),
            "last_error": self.options.get(LAST_ERROR_KEY),
        }

    def _review_ready(self, report: TickReport) -> None:
        """Run the audio and picture checks of finished Shorts that have none saved yet."""
        if self.reviewer is None:
            return
        for item in self.repo.with_status(dq.READY):
            if item.render_id is None or not self.quality.missing(item.render_id):
                continue
            render = self.renders.get_render(item.render_id)
            if render is None:
                continue
            errors = self.reviewer.run(render)
            if errors:
                report.errors.extend(f"Item {item.id}: {e}" for e in errors)
            else:
                report.reviewed.append(item.id)

    def _follow(self, report: TickReport) -> None:
        for item in self.repo.with_status(dq.PROPOSED):
            if item.project_id is None:
                continue
            if self.shorts is not None:
                self.shorts.sync_renders(item.project_id)
            exports = self.renders.list_renders(item.project_id, KIND_EXPORT)
            latest = exports[0] if exports else None
            if latest is None:
                self._request(item, report)
                continue
            if latest.id != item.render_id:
                self.repo.attach_render(item.id, latest.id)
            status, attempts = dq.next_status(item.attempts, latest.status)
            if status == dq.READY:
                self.repo.update(item.id, dq.READY, attempts)
                report.ready.append(item.id)
            elif status == dq.FAILED:
                note = self._failure_note(latest.status, latest.error)
                self.repo.update(item.id, dq.FAILED, attempts, note)
                report.failed.append(item.id)
                report.errors.append(f"Item {item.id}: {note}")
            elif attempts != item.attempts:
                self.repo.update(item.id, dq.PROPOSED, attempts, latest.error or "")
                self._request(item, report)

    @staticmethod
    def _failure_note(render_status: str, error: str | None) -> str:
        if render_status == "cancelled":
            return dq.CANCELLED_NOTE
        if render_status == "failed":
            return error or "The render failed."
        return f"The render ended in an unexpected state ({render_status}). Press Retry."

    def _request(self, item: QueueItem, report: TickReport) -> None:
        if self.shorts is None or item.project_id is None:
            return
        try:
            request = self.shorts.request_render(item.project_id, KIND_EXPORT)
        except IftyEditsError as exc:
            self.repo.update(item.id, dq.FAILED, item.attempts + 1, str(exc))
            report.failed.append(item.id)
            report.errors.append(f"Item {item.id}: {exc}")
            return
        self.repo.attach_render(item.id, request.render.id)

    def _plan(self, today: date, report: TickReport) -> None:
        config = self.config()
        plan_date = today.isoformat()
        todays = [i for i in self.repo.on_date(plan_date) if i.status in (*dq.OPEN, dq.APPROVED)]
        room = dq.room_left(len(todays), config.per_day)
        if room == 0 or self.shorts is None:
            report.notes.append(
                f"Today's target of {config.per_day} is already met, so nothing more was planned."
            )
            return
        picks = self._picks(report, today)
        taken = frozenset(i.video_id for i in todays)
        chosen = dq.choose(picks, room, config.min_score, taken)
        if not chosen:
            report.notes.append(self._why_nothing(picks, config.min_score, report))
        for pick in chosen:
            project = self.shorts.open_project(pick.video_id, pick.key)
            item = self.repo.add(
                plan_date, pick.video_id, pick.key, pick.title, pick.score, pick.why, project.id
            )
            if item is None:
                continue  # proposed before: never twice
            report.proposed.append(item.id)
            self._request(item, report)

    @staticmethod
    def _why_nothing(picks: list[dq.Pick], min_score: float, report: TickReport) -> str:
        if picks:
            best = max(p.score for p in picks)
            return (
                f"No suggestion reached the minimum score of {min_score:.0f} (best was {best:.0f})."
            )
        if report.skipped:
            return f"No source could be used. {report.skipped[0][1]}"
        return "No analysed videos with unused suggestions exist yet. Analyse a video first."

    def boosts(self) -> dict[str, float]:
        """Score nudges per clip category from the views your own Shorts really got."""
        now = datetime.now(UTC)
        rates: list[tuple[str, float]] = []
        for v in self.analytics.latest():
            if v.views is None:
                continue
            rate = dq.views_per_day(v.views, v.published_at, now)
            if rate is not None:
                rates.append((v.category, rate))
        return dq.performance_boost(rates)

    def _picks(self, report: TickReport, today: date) -> list[dq.Pick]:
        picks: list[dq.Pick] = []
        boost = self.boosts()
        for video_id, analysis in self.clips.current_by_video().items():
            problem = dq.rights_problem(self.publishing.get_rights(video_id), today)
            if problem:
                report.skipped_rights += 1
                report.skipped.append((video_id, problem))
                continue
            for cand in self.clips.candidates(analysis.id):
                if cand.decision == ClipDecision.REJECTED or self.repo.known(video_id, cand.key):
                    continue
                picks.append(
                    dq.Pick(
                        video_id,
                        cand.key,
                        cand.title,
                        min(100.0, max(0.0, cand.score + boost.get(cand.category, 0.0))),
                        cand.confidence,
                        cand.explanation
                        + (
                            f" Adjusted by {boost[cand.category]:+.1f} from how your "
                            f"{cand.category} Shorts performed."
                            if cand.category in boost
                            else ""
                        ),
                    )
                )
        return picks

    # ---------------------------------------------------------------- decisions

    def approve(self, item_id: int) -> QueueItem:
        """Mark a finished item as approved for the Upload page. Rights are checked again."""
        item = self._require(item_id)
        if item.status != dq.READY:
            raise IftyEditsError("Only a finished Short can be approved.")
        problem = dq.rights_problem(
            self.publishing.get_rights(item.video_id), dq.local_today(datetime.now(UTC), self.tz)
        )
        if problem:
            raise IftyEditsError(f"Cannot approve: {problem}")
        missing = self.quality_missing(item)
        if missing:
            raise IftyEditsError(
                "Run the audio and picture checks first (missing: " + ", ".join(missing) + ")."
            )
        self.repo.decide(item.id, dq.APPROVED)
        return self._require(item_id)

    def quality_missing(self, item: QueueItem) -> list[str]:
        """Which required checks have no saved result for this item's render."""
        if item.render_id is None:
            return list(("audio", "picture"))
        return self.quality.missing(item.render_id)

    def run_quality(self, item_id: int) -> list[str]:
        """Run and save the audio and picture checks now. Returns the error messages, if any."""
        item = self._require(item_id)
        if self.reviewer is None or item.render_id is None:
            return ["The quality checks are not available for this item."]
        render = self.renders.get_render(item.render_id)
        if render is None:
            return ["The finished export could not be found."]
        return self.reviewer.run(render)

    def reject(self, item_id: int) -> QueueItem:
        """Turn an item down. The suggestion is also marked rejected so it teaches the ranking."""
        item = self._require(item_id)
        if item.status in (dq.APPROVED, dq.REJECTED):
            raise IftyEditsError("This item was already decided.")
        self.repo.decide(item.id, dq.REJECTED)
        candidate = self.clips.candidate_by_key(item.video_id, item.candidate_key)
        if candidate is not None:
            self.clips.decide(candidate.id, ClipDecision.REJECTED)
        return self._require(item_id)

    def retry(self, item_id: int) -> QueueItem:
        """Give a failed item another round of render attempts."""
        item = self._require(item_id)
        if item.status != dq.FAILED:
            raise IftyEditsError("Only a failed item can be retried.")
        self.repo.update(item.id, dq.PROPOSED, 0)
        # A cancelled or failed export stays the newest render until a new one exists, so ask for
        # a fresh one now; otherwise the next pass would only see the old result again.
        report = TickReport()
        self._request(self._require(item_id), report)
        if report.errors:
            raise IftyEditsError(report.errors[0])
        return self._require(item_id)

    def _require(self, item_id: int) -> QueueItem:
        item = self.repo.get(item_id)
        if item is None:
            raise IftyEditsError("That queue item no longer exists.")
        return item
