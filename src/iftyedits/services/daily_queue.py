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
from iftyedits.services.shorts import ShortService
from iftyedits.storage.analytics import AnalyticsRepository
from iftyedits.storage.clips import ClipRepository
from iftyedits.storage.daily import DailyRepository, QueueItem, SettingsRepository
from iftyedits.storage.publishing import PublishRepository
from iftyedits.storage.shorts import KIND_EXPORT, ShortRepository

logger = logging.getLogger(__name__)

ENABLED_KEY = "daily.enabled"
PER_DAY_KEY = "daily.per_day"
MIN_SCORE_KEY = "daily.min_score"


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
    errors: list[str] = field(default_factory=list)


class DailyQueueService:
    """Plan, follow, approve and reject the day's Shorts."""

    def __init__(self, conn: sqlite3.Connection, shorts: ShortService | None = None) -> None:
        self.conn = conn
        self.shorts = shorts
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
        """Follow renders, then plan more if the queue is on. Errors are reported, not raised."""
        moment = now or datetime.now(UTC)
        report = TickReport()
        self._follow(report)
        if self.config().enabled and self.shorts is not None:
            try:
                self._plan(moment.date(), report)
            except IftyEditsError as exc:
                report.errors.append(str(exc))
                logger.warning("Daily planning stopped: %s", exc)
        return report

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
                self.repo.update(item.id, dq.FAILED, attempts, latest.error or "Render failed")
                report.failed.append(item.id)
                report.errors.append(f"Item {item.id}: {latest.error or 'render failed'}")
            elif attempts != item.attempts:
                self.repo.update(item.id, dq.PROPOSED, attempts, latest.error or "")
                self._request(item, report)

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
            return
        picks = self._picks(report)
        taken = frozenset(i.video_id for i in todays)
        for pick in dq.choose(picks, room, config.min_score, taken):
            project = self.shorts.open_project(pick.video_id, pick.key)
            item = self.repo.add(
                plan_date, pick.video_id, pick.key, pick.title, pick.score, pick.why, project.id
            )
            if item is None:
                continue  # proposed before: never twice
            report.proposed.append(item.id)
            self._request(item, report)

    def boosts(self) -> dict[str, float]:
        """Score nudges per clip category from the views your own Shorts really got."""
        return dq.performance_boost(
            [(v.category, v.views) for v in self.analytics.latest() if v.views is not None]
        )

    def _picks(self, report: TickReport) -> list[dq.Pick]:
        picks: list[dq.Pick] = []
        boost = self.boosts()
        for video_id, analysis in self.clips.current_by_video().items():
            problem = dq.rights_problem(self.publishing.get_rights(video_id))
            if problem:
                report.skipped_rights += 1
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
        problem = dq.rights_problem(self.publishing.get_rights(item.video_id))
        if problem:
            raise IftyEditsError(f"Cannot approve: {problem}")
        self.repo.decide(item.id, dq.APPROVED)
        return self._require(item_id)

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
        return self._require(item_id)

    def _require(self, item_id: int) -> QueueItem:
        item = self.repo.get(item_id)
        if item is None:
            raise IftyEditsError("That queue item no longer exists.")
        return item
