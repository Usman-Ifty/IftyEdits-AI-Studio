"""The Zero Views Doctor only says what the evidence supports."""

from __future__ import annotations

from iftyedits.core import doctor as dr
from iftyedits.core import reach as rc


def _report(uploads: tuple[rc.Upload, ...], detailed: bool = True) -> rc.ChannelReport:
    return rc.ChannelReport(
        "UC1", "Chan", "2026-11-01", "2026-12-01", uploads=uploads, detailed=detailed
    )


def _video(
    privacy: str, views: int | None = 0, sources: tuple[tuple[str, int], ...] = ()
) -> rc.Upload:
    return rc.Upload("v1", "A title", "2026-11-20T10:00:00Z", privacy, views, sources=sources)


def _titles(findings: list[dr.Finding]) -> list[str]:
    return [f.title for f in findings]


def test_all_private_videos_are_a_confirmed_high_finding_and_ranked_first() -> None:
    found = dr.diagnose(_report((_video("private"), _video("private"))))
    assert found[0].title == "Videos are not public"
    assert found[0].confidence == dr.CONFIRMED and found[0].severity == dr.HIGH
    assert found[0].needs_human


def test_zero_views_on_public_videos_does_not_blame_content_alone() -> None:
    found = dr.diagnose(_report((_video("public", 0),)))
    zero = next(f for f in found if f.title.startswith("Every recent public video"))
    assert zero.confidence == dr.CONFIRMED
    assert "not only to weak content" in zero.evidence


def test_no_report_asks_for_data_instead_of_guessing() -> None:
    found = dr.diagnose(None)
    assert found[0].title == "No channel data has been read yet"
    assert "Videos are not public" not in _titles(found)


def test_unavailable_metrics_are_labelled_not_invented() -> None:
    found = dr.diagnose(_report((_video("public", 5),)))
    swipe = next(f for f in found if "swiped away" in f.title)
    assert dr.NOT_AVAILABLE in swipe.evidence and swipe.confidence == dr.UNVERIFIED
    assert any(f.category == dr.RESTRICTIONS for f in found)


def test_nothing_is_called_shadowbanned() -> None:
    text = " ".join(f.title + f.evidence + f.fix for f in dr.diagnose(_report((_video("public"),))))
    assert "shadowban" not in text.lower()


def test_upload_that_differs_from_approval_is_confirmed() -> None:
    records = [
        {
            "video_id": "V9",
            "verification": {"problems": ["You approved private, but YouTube reports public."]},
        }
    ]
    found = dr.diagnose(_report(()), records)
    assert any(f.category == dr.UPLOAD and f.confidence == dr.CONFIRMED for f in found)


def test_unchecked_old_uploads_are_unverified() -> None:
    found = dr.diagnose(_report(()), [{"video_id": "V1", "verification": None}])
    old = next(f for f in found if f.title == "No upload has been read back from YouTube")
    assert old.confidence == dr.UNVERIFIED


def test_missing_detailed_analytics_is_reported() -> None:
    found = dr.diagnose(_report((_video("public", 3),), detailed=False))
    assert "Detailed analytics are not connected" in _titles(found)
