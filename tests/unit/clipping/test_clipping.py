"""Tests for transcript splitting, scoring, boundaries and selection."""

from __future__ import annotations

import pytest

from iftyedits.core.clips import ScoreWeights
from iftyedits.core.transcript import Word, split_sentences
from iftyedits.services.clipping.boundaries import (
    DurationTarget,
    generate_candidates,
    snap_to_speech,
)
from iftyedits.services.clipping.scoring import score_sentences
from iftyedits.services.clipping.selection import select_top


def make_words(text: str, start: float = 0.0, step: float = 0.4) -> list[Word]:
    return [Word(t, start + i * step, start + i * step + 0.3) for i, t in enumerate(text.split())]


def test_word_rejects_reversed_times() -> None:
    with pytest.raises(ValueError):
        Word("x", 2.0, 1.0)


def test_split_on_punctuation_and_pause() -> None:
    words = [*make_words("Hello there. How are you"), Word("fine", 20.0, 20.3)]
    sentences = split_sentences(words)
    assert [s.text for s in sentences] == ["Hello there.", "How are you", "fine"]


def test_weights_validation_and_normalisation() -> None:
    with pytest.raises(ValueError):
        ScoreWeights(hook=-1)
    assert sum(ScoreWeights().normalised().values()) == pytest.approx(1.0)


def test_hook_question_beats_dangling_start() -> None:
    good = split_sentences(make_words("Why do most people fail at this? Because they quit early."))
    bad = split_sentences(make_words("And then he said it. Whatever happened next was fine and"))
    w = ScoreWeights()
    g, b = score_sentences(good, w), score_sentences(bad, w)
    assert g.total > b.total
    assert g.dimensions["hook"] > b.dimensions["hook"]
    assert b.dimensions["ending"] < g.dimensions["ending"]
    assert set(g.reasons) == set(g.dimensions)


def test_score_empty_raises() -> None:
    with pytest.raises(ValueError):
        score_sentences([], ScoreWeights())


def test_snap_never_enters_neighbouring_words() -> None:
    words = [Word("a", 0.0, 1.0), Word("b", 1.2, 2.0), Word("c", 2.1, 3.0)]
    start, end = snap_to_speech(1.2, 2.0, words, pad=0.5)
    assert start >= 1.1 - 1e-9
    assert end <= 2.05 + 1e-9


def test_snap_uses_scene_cut_in_silence() -> None:
    words = [Word("a", 0.0, 1.0), Word("b", 2.0, 3.0)]
    start, _ = snap_to_speech(2.0, 3.0, words, scene_cuts=[1.8], pad=0.1)
    assert start == 1.8


def test_candidates_respect_duration_target() -> None:
    words = make_words(" ".join(f"w{i}." if i % 5 == 4 else f"w{i}" for i in range(100)))
    sentences = split_sentences(words)
    target = DurationTarget(min_seconds=8, max_seconds=12)
    cands = generate_candidates(sentences, target, ScoreWeights(), words)
    assert cands
    assert all(7.0 <= c.duration <= 13.0 for c in cands)


def test_duration_target_validation() -> None:
    with pytest.raises(ValueError):
        DurationTarget(30, 10)


def test_select_top_removes_overlap_and_duplicates() -> None:
    words = make_words(" ".join(f"w{i}." if i % 5 == 4 else f"w{i}" for i in range(100)))
    cands = generate_candidates(
        split_sentences(words), DurationTarget(8, 12), ScoreWeights(), words
    )
    picked = select_top(cands, limit=5, max_overlap=0.0)
    assert 1 <= len(picked) <= 5
    for i, a in enumerate(picked):
        for b in picked[i + 1 :]:
            assert a.end <= b.start or b.end <= a.start
