"""Run and save the audio and picture review of a finished export."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

from iftyedits.adapters.audio_review import review_audio
from iftyedits.adapters.visual_review import review_picture
from iftyedits.config import Settings
from iftyedits.core import audio_review as ar
from iftyedits.core import visual_review as vr
from iftyedits.core.errors import ExternalToolError
from iftyedits.storage.daily import QualityRepository
from iftyedits.storage.originals import is_within
from iftyedits.storage.shorts import ShortRender

AudioReviewer = Callable[..., ar.AudioReview]
PictureReviewer = Callable[..., vr.VisualReview]


class QualityReviewService:
    """Measures a render once and keeps the results, so approval can rely on them."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        *,
        audio: AudioReviewer = review_audio,
        picture: PictureReviewer = review_picture,
    ) -> None:
        self.settings = settings
        self.repo = QualityRepository(conn)
        self._audio = audio
        self._picture = picture

    def missing(self, render_id: int) -> list[str]:
        """Which of the required checks have no saved result for this export."""
        return self.repo.missing(render_id)

    def load_audio(self, render_id: int) -> ar.AudioReview | None:
        """The saved audio review, or None if it was never run (or is damaged)."""
        data = self.repo.get(render_id, "audio")
        return None if data is None else ar.AudioReview.from_dict(data)

    def load_picture(self, render_id: int) -> vr.VisualReview | None:
        """The saved picture review, or None if it was never run (or is damaged)."""
        data = self.repo.get(render_id, "picture")
        return None if data is None else vr.VisualReview.from_dict(data)

    def _checked_path(self, render: ShortRender) -> tuple[Path | None, str]:
        path = render.output_path
        if render.status != "succeeded" or path is None:
            return None, "The export is not finished, so it cannot be reviewed yet."
        if not Path(path).is_file() or not is_within(Path(path), self.settings.exports_dir):
            return None, "The exported file is missing, so it cannot be reviewed. Export it again."
        return Path(path), ""

    def run_audio(self, render: ShortRender) -> str:
        """Measure and save the audio review. Returns the problem that stopped it, if any."""
        path, problem = self._checked_path(render)
        if path is None:
            return problem
        try:
            audio = self._audio(
                path,
                render.duration_s or 0.0,
                has_audio=bool(render.has_audio),
                binary=self.settings.ffmpeg_path,
            )
        except ExternalToolError as exc:
            return f"Audio check failed: {exc}"
        self.repo.save(render.id, "audio", audio.ok, audio.to_dict())
        return ""

    def run_picture(self, render: ShortRender) -> str:
        """Measure and save the picture review. Returns the problem that stopped it, if any."""
        path, problem = self._checked_path(render)
        if path is None:
            return problem
        try:
            picture = self._picture(
                path, render.duration_s or 0.0, binary=self.settings.ffmpeg_path
            )
        except ExternalToolError as exc:
            return f"Picture check failed: {exc}"
        self.repo.save(render.id, "picture", picture.ok, picture.to_dict())
        return ""

    def run(self, render: ShortRender) -> list[str]:
        """Review a finished render. Returns what stopped a review (empty = both saved).

        Measured quality problems (quiet audio, a soft picture) are not errors: they are saved
        and shown. An error means a check could not run, so nothing is saved for it.
        """
        path, problem = self._checked_path(render)
        if path is None:
            return [problem]
        return [e for e in (self.run_audio(render), self.run_picture(render)) if e]
