"""Zero Views Doctor: why Shorts may not be getting views, ranked by what the evidence shows.

Pure functions over numbers YouTube already reported (a stored channel report) and over what the
studio recorded when it uploaded. Nothing here talks to Google. A finding is only marked
``confirmed`` when YouTube's own data shows it; everything else is ``likely`` or ``unverified``,
and anything the integration cannot read says so instead of guessing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from iftyedits.core import reach as rc

CONFIRMED = "confirmed"
LIKELY = "likely"
UNVERIFIED = "unverified"
CONFIDENCE_ORDER = (CONFIRMED, LIKELY, UNVERIFIED)

HIGH = "high"
MEDIUM = "medium"
LOW = "low"
SEVERITY_ORDER = (HIGH, MEDIUM, LOW)

UPLOAD = "Upload configuration"
VISIBILITY = "Visibility"
PROCESSING = "Processing"
RESTRICTIONS = "Copyright and restrictions"
FEED = "Feed distribution"
VIEWERS = "Viewer response"
METADATA = "Metadata"
QUALITY = "Content quality"
ANALYTICS = "Analytics integration"

NOT_AVAILABLE = "Not available through this integration."
RECENT_VIDEOS = 10
"""How many of the newest videos the visibility and view checks look at."""


@dataclass(frozen=True, slots=True)
class Finding:
    """One diagnosis with the evidence behind it."""

    category: str
    title: str
    evidence: str
    confidence: str
    severity: str
    fix: str
    needs_human: bool = False


def _rank(finding: Finding) -> tuple[int, int]:
    return SEVERITY_ORDER.index(finding.severity), CONFIDENCE_ORDER.index(finding.confidence)


def _visibility(uploads: Sequence[rc.Upload]) -> list[Finding]:
    recent = uploads[:RECENT_VIDEOS]
    hidden = [u for u in recent if u.privacy in ("private", "unlisted")]
    if not hidden:
        return []
    names = ", ".join(f"“{u.title[:40]}” ({u.privacy})" for u in hidden[:5])
    everything = len(hidden) == len(recent)
    return [
        Finding(
            VISIBILITY,
            "Videos are not public" if everything else "Some videos are not public",
            f"YouTube reports {len(hidden)} of your newest {len(recent)} videos as private or "
            f"unlisted: {names}. Only public videos can reach the Shorts feed.",
            CONFIRMED,
            HIGH,
            "Open each in YouTube Studio and set the visibility you intended. A private video "
            "with a publish time becomes public by itself at that time.",
            needs_human=True,
        )
    ]


def _views(report: rc.ChannelReport) -> list[Finding]:
    found: list[Finding] = []
    public = [u for u in report.uploads[:RECENT_VIDEOS] if u.privacy == "public"]
    silent = [u for u in public if u.views == 0]
    if public and len(silent) == len(public):
        found.append(
            Finding(
                FEED,
                "Every recent public video has 0 views",
                f"YouTube reports 0 views on all {len(public)} newest public videos. Zero "
                "(not even your own plays) points to videos YouTube is not showing or has not "
                "finished publishing, not only to weak content.",
                CONFIRMED,
                HIGH,
                "Check each video in YouTube Studio for a restriction, a copyright notice or "
                "a processing banner, and open one signed out to see it plays.",
                needs_human=True,
            )
        )
    if report.detailed and report.days:
        verdict = rc.reach(report)
        if verdict.level == "low":
            found.append(
                Finding(
                    FEED,
                    "YouTube is barely showing the videos",
                    " ".join(verdict.facts) or verdict.headline,
                    LIKELY,
                    HIGH,
                    "Test a stronger first two seconds and a clip that starts at the beginning "
                    "of a thought. Compare the Shorts-feed share before and after.",
                )
            )
    enough = [
        u
        for u in report.uploads[: rc.MAX_DEEP_UPLOADS]
        if sum(v for _, v in u.sources) >= rc.MIN_VIEWS
    ]
    barely = [u for u in enough if rc.video_reach(u).startswith("Barely")]
    if barely:
        found.append(
            Finding(
                VIEWERS,
                "Videos with views that YouTube did not push",
                f"{len(barely)} of {len(enough)} videos with enough views got most of them "
                "from outside the Shorts feed and suggestions.",
                LIKELY,
                MEDIUM,
                "Those views came from links or search, not from the feed. Judge the hook "
                "on videos the feed did show.",
            )
        )
    return found


def _uploads(records: Sequence[Mapping[str, Any]]) -> list[Finding]:
    """Findings from what YouTube said right after each upload the studio made."""
    found: list[Finding] = []
    unchecked = 0
    for record in records:
        check = record.get("verification")
        if not isinstance(check, dict):
            unchecked += 1
            continue
        video = str(record.get("video_id") or "")
        problems = [str(p) for p in check.get("problems", [])]
        if problems:
            found.append(
                Finding(
                    UPLOAD,
                    f"Upload {video} does not match the approval".replace("  ", " "),
                    " ".join(problems),
                    CONFIRMED,
                    HIGH,
                    "Open the video in YouTube Studio and correct the setting named above.",
                    needs_human=True,
                )
            )
        elif str(check.get("processing_status", "")) in ("processing", "uploading"):
            found.append(
                Finding(
                    PROCESSING,
                    "A video was still processing when it was checked",
                    f"YouTube reported processing “{check.get('processing_status')}” for "
                    f"{video} right after upload.",
                    LIKELY,
                    LOW,
                    "Re-open it later in YouTube Studio to confirm processing finished.",
                    needs_human=True,
                )
            )
    if records and unchecked == len(records):
        found.append(
            Finding(
                UPLOAD,
                "No upload has been read back from YouTube",
                f"{unchecked} upload(s) were made before the studio began checking YouTube's own "
                "record, so their saved state is only what was sent.",
                UNVERIFIED,
                MEDIUM,
                "Refresh analytics to read visibility from YouTube, or upload the next Short and "
                "check its result.",
            )
        )
    return found


def _fixed_limits(report: rc.ChannelReport | None) -> list[Finding]:
    """What this integration cannot see, so it is not mistaken for 'fine'."""
    found = [
        Finding(
            RESTRICTIONS,
            "Copyright claims and restrictions cannot be read here",
            f"Claims, 'limited ads' and content restrictions: {NOT_AVAILABLE} "
            "YouTube Studio shows them under Content, in the Restrictions column.",
            UNVERIFIED,
            MEDIUM,
            "Open YouTube Studio, Content, Shorts, and read the Restrictions column.",
            needs_human=True,
        ),
        Finding(
            VIEWERS,
            "Viewed versus swiped away is not available",
            f"The 'viewed vs swiped away' figure: {NOT_AVAILABLE} It is only in YouTube Studio "
            "under Analytics, Reach.",
            UNVERIFIED,
            MEDIUM,
            "Read that number in YouTube Studio for each Short and note it in the experiment "
            "tracker.",
            needs_human=True,
        ),
        Finding(
            QUALITY,
            "Hook, clip start, captions and framing need a person",
            "No program can judge these from YouTube's numbers. Open the newest Short and "
            "watch the first two seconds with sound.",
            UNVERIFIED,
            MEDIUM,
            "Use the quality checklist before each upload.",
            needs_human=True,
        ),
        Finding(
            METADATA,
            "Title, description and audience setting",
            "The studio checks title length and the made-for-kids answer when uploading. It "
            "cannot tell whether the wording interests viewers.",
            UNVERIFIED,
            LOW,
            "Compare your title to the topic of the first spoken line.",
            needs_human=True,
        ),
    ]
    if report is not None and not report.detailed:
        found.append(
            Finding(
                ANALYTICS,
                "Detailed analytics are not connected",
                "Without the analytics permission the doctor cannot see traffic sources, so "
                "it cannot say whether YouTube showed the videos.",
                CONFIRMED,
                HIGH,
                "Open Analytics, then Videos, and press Allow detailed analytics.",
                needs_human=True,
            )
        )
    return found


def diagnose(
    report: rc.ChannelReport | None, upload_records: Sequence[Mapping[str, Any]] = ()
) -> list[Finding]:
    """All findings, the most severe and best-supported first."""
    found: list[Finding] = []
    if report is None:
        found.append(
            Finding(
                ANALYTICS,
                "No channel data has been read yet",
                "Nothing from YouTube is stored, so no visibility or view finding is possible.",
                CONFIRMED,
                HIGH,
                "Connect YouTube in Settings and press Refresh from YouTube on the Reach tab.",
                needs_human=True,
            )
        )
    else:
        found.extend(_visibility(report.uploads))
        found.extend(_views(report))
    found.extend(_uploads(upload_records))
    found.extend(_fixed_limits(report))
    return sorted(found, key=_rank)
