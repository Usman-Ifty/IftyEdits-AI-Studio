"""Clip selection evaluation: metric behaviour and the baseline on the labelled examples."""

from __future__ import annotations

from dataclasses import replace

from iftyedits.core import clip_eval as ev
from iftyedits.core.candidates import CandidateConfig, generate_candidates
from iftyedits.core.clip_models import ScoredCandidate
from iftyedits.core.models import TranscriptSegment
from iftyedits.core.scoring import RankingConfig, rank_candidates, score_candidates
from iftyedits.core.signals import build_evidence
from tests.clip_eval_data import examples

TOP = 3


def top_clips(segments: tuple[TranscriptSegment, ...]) -> list[ScoredCandidate]:
    config = CandidateConfig()
    evidence = build_evidence(
        segments,
        duration_s=segments[-1].end_s + 2.0,
        language="en",
        loudness=None,
        scene_cuts=None,
    )
    scored = score_candidates(evidence, generate_candidates(evidence, config), config)
    kept, _ = rank_candidates(scored, RankingConfig(max_count=TOP))
    return kept


def test_mid_thought_and_unfinished_detection() -> None:
    assert ev.starts_mid_thought("And then he left.")
    assert ev.starts_mid_thought("because it was late")
    assert not ev.starts_mid_thought("Let me tell you a story.")
    assert ev.ends_unfinished("we walked into the")
    assert not ev.ends_unfinished("It worked!")


def test_empty_input_is_all_zero_not_an_error() -> None:
    assert ev.evaluate([]) == ev.EvalResult(0, 0.0, 0.0, 0.0)


def test_baseline_on_the_labelled_examples() -> None:
    per = [(label, top_clips(segments)) for label, segments in examples()]
    result = ev.evaluate(per)
    print(result)  # visible with -s: the measured baseline
    assert result.examples == 4
    # Baseline measured on these four examples; a drop means selection got worse.
    assert result.hit_rate >= 0.75
    assert result.clean_start_rate >= 0.9
    assert result.clean_end_rate >= 0.9


def fixed_windows(
    segments: tuple[TranscriptSegment, ...], length: float = 30.0
) -> list[ScoredCandidate]:
    """Control: cut the video every ``length`` seconds with no regard for meaning."""
    real = top_clips(segments)
    template = real[0]
    end = segments[-1].end_s
    clips: list[ScoredCandidate] = []
    start = 0.0
    while start < end and len(clips) < TOP:
        window_end = min(start + length, end)
        words = " ".join(s.text.strip() for s in segments if start <= s.start_s < window_end)
        # cut at arbitrary seconds: text is whatever falls inside, ending wherever it ends
        cut = words[: max(1, int(len(words) * 0.93))]
        clips.append(replace(template, start_s=start, end_s=window_end, excerpt=cut))
        start += length
    return clips


def test_the_metric_tells_engine_selection_from_blind_cutting() -> None:
    engine = ev.evaluate([(label, top_clips(seg)) for label, seg in examples()])
    blind = ev.evaluate([(label, fixed_windows(seg)) for label, seg in examples()])
    print("engine", engine, "blind", blind)
    assert engine.hit_rate > blind.hit_rate
    assert engine.clean_start_rate > blind.clean_start_rate
    # clean_end is not compared: the control cuts text short by construction.
