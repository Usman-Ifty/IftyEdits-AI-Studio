"""One-screen upload: everything the owner decides on one page, then one approval.

This adds no new way to upload. :meth:`QuickUploadService.plan` shows exactly what would be
sent, and :meth:`QuickUploadService.submit` records the owner's choices through the same
services as the Upload package page, passes the same readiness gate, and approves the same kind
of draft. Nothing is sent unless every required item is done and the details still match what
was on screen. Audience, rights and the review statement are never chosen for the owner.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from iftyedits.core import metadata as md
from iftyedits.core import readiness as rd
from iftyedits.core import rights as rt
from iftyedits.core import safety as sf
from iftyedits.core import youtube as yt
from iftyedits.core.errors import PublishError, UploadNotApprovedError
from iftyedits.core.metadata import Metadata
from iftyedits.core.metadata_draft import Draft, draft_upload_text
from iftyedits.core.rights import Rights
from iftyedits.services.upload_package import description_with_hashtags
from iftyedits.services.youtube_upload import (
    YouTubeUploadService,
    sha256_file,
    thumbnail_fields,
)

STATEMENT = (
    "I watched this whole video and checked its words, title, description, hashtags, search "
    "tags, language and whether any disclosures apply. I found nothing that should stop this "
    "upload."
)
"""The owner ticks this once. It stands for every checklist item in ``readiness.USER_CHECKS``."""

REVIEW_NOTE = "Confirmed on the one-screen upload page: " + STATEMENT


@dataclass(frozen=True, slots=True)
class Choices:
    """What is on screen: the text to send and the owner's own answers."""

    title: str = ""
    description: str = ""
    hashtags: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    rights: Rights | None = None
    """A new rights record, or None to keep the one already confirmed for this video."""
    rights_confirmed: bool = False
    rights_ack: bool = False
    audience: str = ""
    visibility: str = ""
    reviewed: bool = False
    upload_again: bool = False
    category: str = ""
    """A YouTube category id, or empty to keep the saved one."""
    thumbnail: str = ""
    """Name of the thumbnail to set after the upload, or empty for none."""


@dataclass(frozen=True, slots=True)
class Plan:
    """What would be sent, and what is still missing."""

    details: yt.UploadDetails | None
    problems: tuple[str, ...]
    needs_rights_ack: bool = False
    uploaded_before: bool = False

    @property
    def fingerprint(self) -> str:
        """Fingerprint of the details on screen (empty when there are none)."""
        return self.details.fingerprint() if self.details else ""


def rights_confirmed(rights: Rights) -> bool:
    """True when the owner already confirmed this video's rights record."""
    return rights.user_confirmed and bool(rights.reviewed_on)


class QuickUploadService:
    """The one-screen upload, on top of the publishing and upload services."""

    def __init__(self, youtube: YouTubeUploadService) -> None:
        self.youtube = youtube
        self.publishing = youtube.publishing

    def defaults(self, project_id: int) -> Draft:
        """Saved text where there is some, otherwise a plain draft from the video's names."""
        stored = self.publishing.metadata(project_id)
        context = self.publishing.context(project_id)
        draft = draft_upload_text(context.topic_hint, context.source_title)
        if stored is None:
            return draft
        meta = stored.metadata
        return Draft(
            title=meta.selected_title or draft.title,
            description=meta.description or draft.description,
            hashtags=meta.hashtags,
            tags=meta.tags,
        )

    # ------------------------------------------------------------------ plan (reads only)

    def _edits(self, project_id: int, choices: Choices) -> dict[str, object]:
        return self.publishing.clean_edits(
            project_id,
            {
                "selected_title": choices.title,
                "description": choices.description,
                "hashtags": list(choices.hashtags),
                "tags": list(choices.tags),
            },
        )

    def _rights(self, video_id: int, choices: Choices) -> tuple[Rights, list[str]]:
        problems: list[str] = []
        if choices.rights is None:
            rights = self.publishing.rights(video_id)
            if not rights_confirmed(rights):
                problems.append("Choose the rights status for this source video and confirm it.")
        else:
            rights = self.publishing.clean_rights(
                choices.rights, confirmed=choices.rights_confirmed
            )
            problems.extend(rt.validate_rights(rights))
            if not choices.rights_confirmed:
                problems.append("Confirm that the rights details are accurate.")
        if rights.status == rt.RESTRICTED:
            problems.append("The source is marked restricted or not cleared.")
        if not rights.source_identified:
            problems.append("Name the source: its link, or its title and creator.")
        if rights.needs_evidence and not rights.evidence_recorded:
            problems.append("Write the evidence that shows you may use this video.")
        if rights.attribution_required == "yes" and not rights.attribution_text.strip():
            problems.append("Credit is required: write the credit line on the Upload package page.")
        return rights, problems

    def _review_problems(self, project_id: int) -> list[str]:
        # An out-of-date review counts too: this page must not silently replace open flags.
        review = self.publishing.repo.latest_review(project_id)
        if review is None:
            return []
        resolved = self.publishing.repo.resolutions(project_id)
        open_flags = [f for f in review.flags if f.key not in resolved]
        if not open_flags:
            return []
        return [
            f"The content review has {len(open_flags)} open flag(s). Resolve them on the "
            "Upload package page."
        ]

    def plan(self, project_id: int, choices: Choices, channel: tuple[str, str] | None) -> Plan:
        """Exactly what ``submit`` would send for these choices. Saves and sends nothing."""
        project = self.publishing.project(project_id)
        render = self.publishing.latest_export(project_id)
        _, file_ok, current = self.publishing.export_checks(project, render)
        if render is None or render.output_path is None or not file_ok:
            return Plan(None, ("Export this Short first (Clip Editor, Edit Short).",))
        problems: list[str] = []
        if not current:
            problems.append("The clip changed after the last export. Export it again.")
        if channel is None:
            problems.append("The destination YouTube channel is not known yet.")
        edits = self._edits(project_id, choices)
        stored = self.publishing.metadata(project_id)
        meta = replace(stored.metadata if stored else Metadata(), **edits)  # type: ignore[arg-type]
        rights, rights_problems = self._rights(project.video_id, choices)
        attribution = rights.attribution_text or rt.generate_attribution(rights)
        path = render.output_path
        saved = self.publishing.choices(project_id)[0].get("category", yt.DEFAULT_CATEGORY_ID)
        thumbnail = thumbnail_fields(self.youtube.settings, project_id, choices.thumbnail)
        if choices.thumbnail and not thumbnail[0]:
            problems.append("The chosen thumbnail is gone. Choose another one.")
        details = yt.UploadDetails(
            thumbnail_name=thumbnail[0],
            thumbnail_size=thumbnail[1],
            thumbnail_sha256=thumbnail[2],
            category_id=choices.category or saved,
            project_id=project_id,
            render_id=render.id,
            file_name=path.name,
            file_size=path.stat().st_size,
            file_sha256=sha256_file(path),
            title=meta.selected_title,
            description=description_with_hashtags(meta, attribution, rights.source_url),
            tags=meta.tags,
            visibility=choices.visibility,
            made_for_kids=choices.audience == "for_kids",
            channel_id=channel[0] if channel else "",
            channel_title=channel[1] if channel else "",
        )
        problems.extend(md.title_issues(meta.selected_title)[0])
        problems.extend(md.description_issues(meta.description, meta.hashtags)[0])
        problems.extend(
            p for p in yt.validate(details) if channel is not None or "channel" not in p
        )
        problems.extend(rights_problems)
        needs_ack = rights.status in rt.UNVERIFIED
        if needs_ack and not choices.rights_ack:
            problems.append("Accept that the rights are not verified, or change the status.")
        if choices.audience not in ("not_for_kids", "for_kids"):
            problems.append("Choose whether the video is made for kids.")
        problems.extend(self._review_problems(project_id))
        if not choices.reviewed:
            problems.append("Watch the video and tick the review statement.")
        before = self.youtube.already_uploaded(project_id, details.file_sha256)
        if before and not choices.upload_again:
            problems.append("This exact video was already uploaded. Tick “upload again”.")
        if any(r.status in (yt.APPROVED, yt.UPLOADING) for r in self.youtube.records(project_id)):
            problems.append("An upload of this Short is already queued or running.")
        limit = self.youtube.limit_problem()
        if limit:
            problems.append(limit)
        return Plan(details, tuple(dict.fromkeys(problems)), needs_ack, before)

    # ------------------------------------------------------------------ submit

    def submit(
        self, project_id: int, choices: Choices, channel: tuple[str, str] | None, shown: str
    ) -> int:
        """The owner pressed Approve. Returns the background job id.

        ``shown`` is the fingerprint of the details that were on screen at that moment.
        """
        plan = self.plan(project_id, choices, channel)
        if plan.problems:
            raise PublishError("Not ready: " + " ".join(plan.problems))
        if plan.details is None or plan.fingerprint != shown:
            raise UploadNotApprovedError(
                "Something changed while you were approving. Check the details below and press "
                "Approve again."
            )
        self._record(project_id, choices)
        draft = self.youtube.prepare(project_id)
        if draft.record is None:
            raise PublishError("Cannot upload yet: " + " ".join(draft.problems))
        if draft.record.fingerprint != shown:
            self.youtube.cancel(draft.record.id)
            raise UploadNotApprovedError(
                "The saved details differ from what you saw (for example the connected channel "
                "changed), so nothing was approved. Reload the page and check again."
            )
        return self.youtube.approve_shown(
            draft.record.id, shown, allow_duplicate=choices.upload_again
        )

    def _record(self, project_id: int, choices: Choices) -> None:
        """Save the owner's answers and confirm the checklist."""
        publishing = self.publishing
        video_id = publishing.project(project_id).video_id
        if choices.rights is not None:
            publishing.save_rights(video_id, choices.rights, confirmed=choices.rights_confirmed)
        stored = publishing.metadata(project_id)
        current = stored.metadata if stored else Metadata()
        changed = {
            name: value
            for name, value in self._edits(project_id, choices).items()
            if stored is None or getattr(current, name) != value
        }
        if changed:
            publishing.edit_metadata(project_id, **changed)
        if not publishing.metadata_is_current(project_id):
            publishing.accept_metadata_for_current_clip(project_id)
        review = publishing.repo.latest_review(project_id)
        if (
            review is None
            or review.status not in (sf.STATUS_OK, sf.STATUS_MANUAL)
            or not publishing.review_is_current(project_id, review)
        ):
            publishing.record_manual_review(project_id, REVIEW_NOTE)
        publishing.set_setting(project_id, "audience", choices.audience)
        publishing.set_setting(project_id, "visibility", choices.visibility)
        if choices.category:
            publishing.set_setting(project_id, "category", choices.category)
        publishing.set_thumbnail(project_id, choices.thumbnail)
        publishing.set_rights_ack(project_id, choices.rights_ack)
        for key in rd.USER_CHECKS:
            publishing.set_check(project_id, key, True)
        if publishing.readiness(project_id).status != rd.READY:
            publishing.confirm_ready(project_id)
