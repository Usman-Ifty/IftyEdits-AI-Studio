"""YouTube upload rules: what an approval covers, limits and error classification.

Pure functions and data only. Nothing here talks to Google or the disk.

Safety rules encoded here (see docs/YOUTUBE.md):

* ``private``, ``unlisted`` or ``public`` can be uploaded, as the owner chose and approved it.
  The studio never makes ``public`` a default and never changes a video already uploaded.
* A private upload can carry a publish time that the owner approved with it. YouTube then makes
  the video public at that time. Nothing is scheduled without that approval.
* An upload is tied to an approval of the exact file (SHA-256), title, description, tags,
  visibility, publish time, audience and destination channel. Changing any of them changes the
  fingerprint and voids the approval.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from urllib.parse import urlparse

from iftyedits.core import schedule as sc

SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
)
"""``upload`` creates videos; ``readonly`` only lets us show which channel will receive them."""

ALLOWED_VISIBILITY = ("private", "unlisted", "public")
DEFAULT_CATEGORY_ID = "22"  # "People & Blogs"
CATEGORIES = {
    "22": "People & Blogs",
    "20": "Gaming",
    "24": "Entertainment",
    "23": "Comedy",
    "27": "Education",
    "17": "Sports",
    "10": "Music",
    "28": "Science & Technology",
}
"""The YouTube categories this studio offers, by their API id."""

TITLE_MAX = 100
DESCRIPTION_MAX_BYTES = 5000
TAGS_MAX_CHARS = 500

DRAFT = "draft"
APPROVED = "approved"
UPLOADING = "uploading"
UPLOADED = "uploaded"
FAILED = "failed"
CANCELLED = "cancelled"
STATUSES = (DRAFT, APPROVED, UPLOADING, UPLOADED, FAILED, CANCELLED)
STATUS_LABELS = {
    DRAFT: "Waiting for your approval",
    APPROVED: "Approved, queued to upload",
    UPLOADING: "Uploading",
    UPLOADED: "Uploaded",
    FAILED: "Failed",
    CANCELLED: "Cancelled",
}

# error kinds stored with a failure
KIND_AUTH = "auth"
KIND_QUOTA = "quota"
KIND_RATE = "rate"
KIND_NO_CHANNEL = "no_channel"
KIND_REJECTED = "rejected"
KIND_NETWORK = "network"
KIND_OTHER = "other"
KIND_CANCELLED = "cancelled"

APPROVAL_TEXT = "I approve this upload"


@dataclass(frozen=True, slots=True)
class UploadDetails:
    """Everything the owner approves. This is exactly what is sent to YouTube."""

    project_id: int
    render_id: int
    file_name: str
    file_size: int
    file_sha256: str
    title: str
    description: str
    tags: tuple[str, ...]
    visibility: str
    made_for_kids: bool
    channel_id: str
    channel_title: str
    category_id: str = DEFAULT_CATEGORY_ID
    thumbnail_name: str = ""
    """A picture of the Short's thumbnail folder to set after the upload, or empty for none."""
    thumbnail_size: int = 0
    thumbnail_sha256: str = ""
    publish_at: str = ""
    """When YouTube makes the private upload public (UTC stamp), or empty for no schedule."""

    def to_dict(self) -> dict[str, object]:
        """Plain dict for storage and display."""
        data = asdict(self)
        data["tags"] = list(self.tags)
        if self.category_id == DEFAULT_CATEGORY_ID:
            del data["category_id"]  # approvals made before categories existed stay valid
        if not self.thumbnail_name:
            for name in ("thumbnail_name", "thumbnail_size", "thumbnail_sha256"):
                del data[name]  # as for approvals made before thumbnails existed
        if not self.publish_at:
            del data["publish_at"]  # and before schedules existed
        return data

    def fingerprint(self) -> str:
        """SHA-256 over every approved field."""
        payload = json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode()).hexdigest()


def validate(details: UploadDetails) -> list[str]:
    """Reasons this cannot be uploaded (empty when it can)."""
    problems: list[str] = []
    if not details.title.strip():
        problems.append("The title is empty.")
    elif len(details.title) > TITLE_MAX:
        problems.append(f"The title is longer than {TITLE_MAX} characters.")
    if "<" in details.title or ">" in details.title:
        problems.append("The title contains < or >, which YouTube does not accept.")
    if len(details.description.encode()) > DESCRIPTION_MAX_BYTES:
        problems.append(f"The description is longer than {DESCRIPTION_MAX_BYTES} bytes.")
    if "<" in details.description or ">" in details.description:
        problems.append("The description contains < or >, which YouTube does not accept.")
    if sum(len(t) for t in details.tags) + len(details.tags) > TAGS_MAX_CHARS:
        problems.append(f"The search tags are longer than {TAGS_MAX_CHARS} characters in total.")
    if details.category_id not in CATEGORIES:
        problems.append("Choose a category from the list.")
    if details.visibility not in ALLOWED_VISIBILITY:
        problems.append("Choose Private, Unlisted or Public.")
    if details.publish_at:
        if details.visibility != "private":
            problems.append("A scheduled video must be uploaded as private.")
        if sc.parse_utc(details.publish_at) is None:
            problems.append("The publish time is not valid.")
    if details.file_size <= 0 or not details.file_sha256:
        problems.append("There is no finished export file to upload.")
    if not details.file_name.lower().endswith(".mp4"):
        problems.append("Only MP4 exports can be uploaded.")
    if not details.channel_id:
        problems.append("No destination channel is known. Connect your YouTube account first.")
    return problems


def wrong_channel(expected: str, channel_id: str, channel_title: str) -> str:
    """Why the signed-in channel may not receive uploads (empty when it may)."""
    if not expected or channel_id == expected:
        return ""
    return (
        f"YouTube is signed in to “{channel_title or channel_id}” ({channel_id}), not your "
        f"channel {expected}. Open Settings, then YouTube, press Disconnect, press Connect, and "
        "pick the right channel on Google's page."
    )


BAD_UPLOAD_STATES = ("failed", "rejected", "deleted")
"""``status.uploadStatus`` values that mean the video will not appear on the channel."""


@dataclass(frozen=True, slots=True)
class UploadCheck:
    """What YouTube itself reports about a video the studio just uploaded."""

    found: bool
    ok: bool
    visibility: str
    upload_status: str
    processing_status: str
    problems: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """Plain dict for storage."""
        data = asdict(self)
        data["problems"] = list(self.problems)
        return data

    @property
    def summary(self) -> str:
        """One plain sentence for the owner."""
        if not self.found:
            return "YouTube did not return this video, so its state is unknown."
        state = f"YouTube reports it as {self.visibility or 'unknown'}"
        if self.upload_status:
            state += f", upload {self.upload_status}"
        if self.processing_status:
            state += f", processing {self.processing_status}"
        return f"{state}."


def check_uploaded_video(item: dict[str, object] | None, approved: UploadDetails) -> UploadCheck:
    """Compare YouTube's own record of a video with what the owner approved.

    ``item`` is one ``videos.list`` entry (``snippet``, ``status``, ``processingDetails``), or
    ``None`` when YouTube returned nothing. A mismatch is reported, never corrected.
    """
    if not item:
        return UploadCheck(
            False, False, "", "", "", ("YouTube returned no record for this video.",)
        )
    snippet = item.get("snippet")
    status = item.get("status")
    processing = item.get("processingDetails")
    snippet = snippet if isinstance(snippet, dict) else {}
    status = status if isinstance(status, dict) else {}
    processing = processing if isinstance(processing, dict) else {}
    visibility = str(status.get("privacyStatus", ""))
    upload_status = str(status.get("uploadStatus", ""))
    processing_status = str(processing.get("processingStatus", ""))
    problems: list[str] = []
    if visibility != approved.visibility:
        problems.append(
            f"You approved {approved.visibility}, but YouTube reports "
            f"{visibility or 'no visibility'}."
        )
    channel = str(snippet.get("channelId", ""))
    if approved.channel_id and channel and channel != approved.channel_id:
        problems.append(
            f"The video is on channel {channel}, not the approved {approved.channel_id}."
        )
    if upload_status in BAD_UPLOAD_STATES:
        reason = str(status.get("rejectionReason") or status.get("failureReason") or "")
        problems.append(
            f"YouTube marks the upload as {upload_status}" + (f" ({reason})." if reason else ".")
        )
    if processing_status in ("failed", "terminated"):
        problems.append(f"YouTube processing {processing_status}.")
    if "madeForKids" in status and bool(status["madeForKids"]) != approved.made_for_kids:
        problems.append("YouTube's made-for-kids setting differs from the approved answer.")
    return UploadCheck(
        True, not problems, visibility, upload_status, processing_status, tuple(problems)
    )


def category_id_for(name: str) -> str:
    """The id of a category written as words ("gaming"), else an empty string."""
    wanted = name.strip().casefold()
    return next(
        (key for key, label in CATEGORIES.items() if wanted and wanted in label.casefold()), ""
    )


def video_resource(details: UploadDetails) -> dict[str, object]:
    """The ``videos.insert`` request body for an approved upload."""
    status: dict[str, object] = {
        "privacyStatus": details.visibility,
        "selfDeclaredMadeForKids": details.made_for_kids,
    }
    if details.publish_at:
        status["publishAt"] = details.publish_at
    return {
        "snippet": {
            "title": details.title,
            "description": details.description,
            "tags": list(details.tags),
            "categoryId": details.category_id,
        },
        "status": status,
    }


def classify_api_error(status: int, body: bytes) -> tuple[str, str]:
    """Map a YouTube API error response to ``(kind, plain message)``."""
    reason, text = "", ""
    try:
        data = json.loads(body)
        err = data.get("error", {})
        text = " ".join(str(err.get("message", "")).split())[:200]
        errors = err.get("errors") or []
        reason = str(errors[0].get("reason", "")) if errors else ""
    except (ValueError, AttributeError, IndexError, TypeError):
        pass
    if reason in ("quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded"):
        return KIND_QUOTA, (
            "YouTube says the daily quota or upload limit is used up. Nothing is wrong with "
            "the video; try again after the quota resets (midnight Pacific Time)."
        )
    if reason in ("rateLimitExceeded", "userRateLimitExceeded") or status == 429:
        return KIND_RATE, "YouTube is rate limiting requests. Wait a few minutes and retry."
    if status == 401 or reason in ("authError", "invalidCredentials"):
        return KIND_AUTH, "Google rejected the saved sign-in. Reconnect your YouTube account."
    if reason in ("youtubeSignupRequired", "channelNotFound"):
        return KIND_NO_CHANNEL, "This Google account has no YouTube channel to upload to."
    if status == 403:
        return KIND_REJECTED, f"YouTube refused this request (403). {text}".strip()
    if status == 400:
        return KIND_REJECTED, f"YouTube rejected the video details (400). {text}".strip()
    if status >= 500:
        return KIND_NETWORK, f"YouTube had a server problem (HTTP {status}). Retry later."
    return KIND_OTHER, f"YouTube answered HTTP {status}. {text}".strip()


_GOOGLE_SUFFIXES = (".googleapis.com", ".google.com")
_LOOPBACK = ("127.0.0.1", "localhost", "::1")


def trusted_endpoint(url: str) -> bool:
    """Whether credentials may be sent to this address.

    Only HTTPS addresses on Google domains, or plain HTTP on this computer (for local test
    stubs). Anything else could leak a token, so it is refused.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https":
        return host == "google.com" or host.endswith(_GOOGLE_SUFFIXES)
    return parsed.scheme == "http" and host in _LOOPBACK
