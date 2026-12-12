"""Audio review turns FFmpeg's measurements into plain problems and never claims it sounds good."""

from __future__ import annotations

from iftyedits.core import audio_review as ar

CLEAN = "mean_volume: -22.4 dB\nmax_volume: -6.0 dB\n"


def test_clean_levels_report_no_problems() -> None:
    review = ar.judge(CLEAN, 20.0, has_audio=True)
    assert review.ok and review.mean_db == -22.4 and review.peak_db == -6.0


def test_a_file_without_audio_is_a_problem() -> None:
    review = ar.judge("", 20.0, has_audio=False)
    assert not review.ok and "no audio track" in review.problems[0]


def test_very_quiet_audio_is_flagged() -> None:
    review = ar.judge("mean_volume: -48.0 dB\nmax_volume: -30.0 dB\n", 20.0, has_audio=True)
    assert any("Very quiet" in p for p in review.problems)


def test_a_peak_at_full_scale_may_be_distorted() -> None:
    review = ar.judge("mean_volume: -14.0 dB\nmax_volume: 0.0 dB\n", 20.0, has_audio=True)
    assert any("distorted" in p for p in review.problems)


def test_all_silent_audio_is_reported() -> None:
    review = ar.judge("mean_volume: -inf dB\nmax_volume: -inf dB\n", 20.0, has_audio=True)
    assert any("completely silent" in p for p in review.problems)


def test_leading_silence_delays_the_hook() -> None:
    text = CLEAN + "silence_start: 0\nsilence_end: 1.6 | silence_duration: 1.6\n"
    review = ar.judge(text, 20.0, has_audio=True)
    assert review.leading_silence_s == 1.6
    assert any("delays the hook" in p for p in review.problems)


def test_a_mostly_silent_clip_is_flagged() -> None:
    text = CLEAN + "silence_start: 4.0\nsilence_end: 12.0 | silence_duration: 8.0\n"
    review = ar.judge(text, 20.0, has_audio=True)
    assert any("40% of the clip is silence" in p for p in review.problems)
