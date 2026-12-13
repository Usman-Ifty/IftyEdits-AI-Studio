"""Make, keep and list the thumbnails of a Short.

The owner can add a picture of their own, or use one of two makers: a free one (a frame of the
Short, a headline and a look, drawn on this computer; a text model may choose the words) and a
paid Gemini image model. Files live under the derived folder, one folder per Short. Which one
goes with an upload is saved with the upload choices.
"""

from __future__ import annotations

import io
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from iftyedits.adapters.gemini_image import GeminiImageModel
from iftyedits.adapters.short_render import framed_still
from iftyedits.adapters.thumbnail_render import render_design
from iftyedits.config import Settings
from iftyedits.core import thumbnails as th
from iftyedits.core import usage as us
from iftyedits.core.errors import IftyEditsError, LlmError, ThumbnailError
from iftyedits.core.framing import position_at
from iftyedits.core.shorts import LAYOUT_CROP, compute_crop, view_at
from iftyedits.services.publishing import PublishingService
from iftyedits.services.shorts import ShortService
from iftyedits.storage.originals import assert_safe_output_path
from iftyedits.storage.thumbnails import thumbnail_folder, thumbnail_path

KEEP = 8
"""Newest thumbnails kept per Short, besides the chosen one."""
REPLY_TOKENS = 2048


@dataclass(frozen=True, slots=True)
class Made:
    """A thumbnail that was just made."""

    name: str
    path: Path
    note: str = ""


class ThumbnailService:
    """Use cases of the Thumbnail box on the Upload page."""

    def __init__(
        self,
        settings: Settings,
        publishing: PublishingService,
        shorts: ShortService,
        image_model: GeminiImageModel | None,
    ) -> None:
        self.settings = settings
        self.publishing = publishing
        self.shorts = shorts
        self.image_model = image_model

    # ------------------------------------------------------------------ reading

    def listed(self, project_id: int) -> list[str]:
        """Names of the stored thumbnails, newest first."""
        folder = thumbnail_folder(self.settings, project_id)
        found = [
            p for p in folder.glob("*.jpg") if thumbnail_path(self.settings, project_id, p.name)
        ]
        return [p.name for p in sorted(found, key=lambda p: (-p.stat().st_mtime_ns, p.name))]

    def frame(self, project_id: int, at_s: float) -> Image.Image:
        """The Short's picture ``at_s`` seconds in, framed as it is shown, without captions."""
        project = self.shorts.project(project_id)
        config = project.config
        at = min(max(0.0, at_s), max(0.0, config.duration_s - 0.1))
        still = self.shorts.still(project.video_id, config.start_s + at)
        changed = view_at(config, at)
        if changed is not None and changed.layout == LAYOUT_CROP:
            position = changed.position
        elif config.crop_path:
            position = position_at(config.crop_path, at)
        else:
            position = config.crop_position
        with Image.open(still) as source:
            source.load()
            return framed_still(
                source,
                compute_crop(source.width, source.height, position),
                None,
                config.captions,
                out_height=th.THUMBNAIL_SIZE[1],
                layout=changed.layout if changed else config.layout,
                facecam=config.facecam,
                reach=config.facecam_reach,
                side=config.side_cam,
            )

    def _title(self, project_id: int) -> str:
        stored = self.publishing.metadata(project_id)
        chosen = stored.metadata.selected_title if stored else ""
        return chosen or self.shorts.project(project_id).title

    # ------------------------------------------------------------------ AI words

    def _ask(self, system: str, prompt: str) -> str:
        model = self.publishing.model
        if model is None:
            raise ThumbnailError("No AI model is connected.")
        with us.feature_scope("thumbnail"):
            return model.complete(system, prompt, max_tokens=REPLY_TOKENS)

    def ideas(self, project_id: int) -> tuple[str, ...]:
        """Prompt suggestions that fit this Short, written by the text model."""
        context = self.publishing.context(project_id)
        reply = self._ask(
            th.DESIGN_SYSTEM, th.ideas_prompt(self._title(project_id), context.transcript)
        )
        return th.parse_ideas(reply)

    # ------------------------------------------------------------------ making

    def design(
        self,
        project_id: int,
        *,
        at_s: float,
        prompt: str = "",
        headline: str = "",
        look: str = "",
    ) -> Made:
        """The free thumbnail. A typed headline and a chosen look win over the model's."""
        wish = th.clean_prompt(prompt)
        title = self._title(project_id)
        note = ""
        design: th.Design | None = None
        if self.publishing.model is not None and (wish or not headline.strip() or not look):
            context = self.publishing.context(project_id)
            try:
                design = th.parse_design(
                    self._ask(
                        th.DESIGN_SYSTEM,
                        th.design_prompt(
                            wish, title, context.transcript, self.settings.metadata_language
                        ),
                    )
                )
            except LlmError as exc:
                note = f"The AI could not help ({exc}) so the title was used."
        elif wish:
            note = "Your prompt needs an AI model, so it was not used."
        if design is None:
            design = th.Design(th.short_headline(title))
        typed = " ".join(headline.split())
        design = th.Design(
            typed or design.headline,
            "" if typed else design.accent,
            look or design.look,
            design.position,
        ).validate()
        picture = render_design(self.frame(project_id, at_s), design)
        return self._save(project_id, "design", picture, note)

    def draw(self, project_id: int, *, at_s: float, prompt: str = "", headline: str = "") -> Made:
        """A picture from the paid image model, built on a frame of the Short."""
        if self.image_model is None:
            raise ThumbnailError("Add an image key to use Gemini pictures.")
        words = " ".join(headline.split())
        if len(words) > th.HEADLINE_MAX:
            raise ThumbnailError(f"Keep the headline within {th.HEADLINE_MAX} characters.")
        wish = th.clean_prompt(prompt)
        buffer = io.BytesIO()
        self.frame(project_id, at_s).save(buffer, "JPEG", quality=90)
        raw = self.image_model.generate(
            th.image_prompt(wish, words, self._title(project_id)), buffer.getvalue()
        )
        try:
            with Image.open(io.BytesIO(raw)) as received:
                received.load()
                picture = ImageOps.fit(
                    received.convert("RGB"), th.THUMBNAIL_SIZE, Image.Resampling.LANCZOS
                )
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise ThumbnailError("The picture from the model could not be read.") from exc
        return self._save(project_id, "gemini", picture, "Check the spelling in the picture.")

    # ------------------------------------------------------------------ the owner's own

    def add_own(self, project_id: int, data: bytes) -> Made:
        """Keep a copy of the owner's picture, as a JPEG that YouTube accepts.

        The shape is kept; a very large picture is scaled down. The owner's file is only read.
        """
        self.shorts.project(project_id)
        if len(data) > th.OWN_MAX_MB * 1024 * 1024:
            raise ThumbnailError(f"Choose a picture smaller than {th.OWN_MAX_MB} MB.")
        try:
            with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as received:
                if received.width * received.height > th.OWN_MAX_PIXELS:
                    raise ThumbnailError("That picture has too many pixels. Make it smaller.")
                upright = ImageOps.exif_transpose(received).convert("RGBA")
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
            raise ThumbnailError("Use a JPG, PNG or WEBP picture that opens correctly.") from exc
        picture = Image.new("RGB", upright.size, "black")
        picture.paste(upright, mask=upright.getchannel("A"))  # transparency becomes black
        picture.thumbnail((th.OWN_LONG_SIDE, th.OWN_LONG_SIDE), Image.Resampling.LANCZOS)
        return self._save(project_id, "own", picture, "")

    # ------------------------------------------------------------------ keeping

    def _save(self, project_id: int, kind: str, picture: Image.Image, note: str) -> Made:
        data = _jpeg(picture)
        folder = thumbnail_folder(self.settings, project_id)
        name = f"{kind}-{uuid.uuid4().hex[:12]}.jpg"
        target = assert_safe_output_path(
            folder / name,
            originals_root=self.settings.originals_dir,
            allowed_roots=self.settings.output_roots,
        )
        partial = folder / f".{name}.partial"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            partial.write_bytes(data)
            partial.replace(target)
        except OSError as exc:
            partial.unlink(missing_ok=True)
            raise ThumbnailError(f"The thumbnail could not be saved: {exc.strerror}") from exc
        self._trim(project_id, name)
        return Made(name, target, note)

    def _trim(self, project_id: int, newest: str) -> None:
        """Remove the oldest pictures beyond :data:`KEEP`, never the chosen one."""
        chosen = self.publishing.choices(project_id)[0].get("thumbnail", "")
        spare = [n for n in self.listed(project_id) if n not in (chosen, newest)]
        for name in spare[KEEP - 1 :]:
            path = thumbnail_path(self.settings, project_id, name)
            if path is not None:
                path.unlink(missing_ok=True)


def _jpeg(picture: Image.Image) -> bytes:
    """The picture as a JPEG within YouTube's size limit, at the best quality that fits."""
    for quality in (92, 85, 75, 65, 50):
        buffer = io.BytesIO()
        picture.save(buffer, "JPEG", quality=quality)
        if buffer.tell() <= th.MAX_BYTES:
            return buffer.getvalue()
    raise ThumbnailError("The picture is still larger than 2 MB. Use a smaller one.")


def build_thumbnail_service(settings: Settings, conn: sqlite3.Connection) -> ThumbnailService:
    """A service wired to the configured models. Gemini pictures need their own key."""
    from iftyedits.services.publishing import build_publishing_service
    from iftyedits.services.shorts import build_short_service

    key = settings.image_api_key.get_secret_value()
    image: GeminiImageModel | None = None
    if key and settings.image_model.strip():
        try:
            image = GeminiImageModel(
                settings.image_base_url,
                settings.image_model.strip(),
                key,
                settings.image_timeout_s,
            )
        except IftyEditsError:
            image = None
    return ThumbnailService(
        settings,
        build_publishing_service(settings, conn),
        build_short_service(settings, conn),
        image,
    )
