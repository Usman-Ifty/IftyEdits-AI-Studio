"""Pure-logic tests for track association and subject choice."""

from __future__ import annotations

from itertools import pairwise

from iftyedits.core.transcript import Word
from iftyedits.services.editing.tracking import (
    Observation,
    associate,
    choose_subject,
    smooth_keyframes,
    two_person_centres,
)

A = (100, 0, 100, 100)  # centre x = 150
B = (500, 0, 100, 100)  # centre x = 550


def obs(t: float, *faces: tuple[tuple[int, int, int, int], float]) -> Observation:
    return Observation(t, tuple(f for f, _ in faces), tuple(m for _, m in faces))


def test_fleeting_false_positive_is_not_a_track() -> None:
    observations = [obs(i * 0.25) for i in range(20)]
    observations[7] = obs(1.75, (A, 0.0))
    assert associate(observations, 1000) == []


def test_two_stable_people_become_two_tracks_left_right() -> None:
    observations = [obs(i * 0.25, (B, 0.0), (A, 0.0)) for i in range(12)]
    tracks = associate(observations, 1000)
    assert len(tracks) == 2
    assert two_person_centres(tracks, 12) == (150.0, 550.0)
    assert two_person_centres(tracks[:1], 12) is None


def test_switch_requires_sustained_evidence_and_speech() -> None:
    observations = [
        obs(i * 0.25, (A, 0.05 if i < 8 else 0.0), (B, 0.0 if i < 8 else 0.05)) for i in range(16)
    ]
    tracks = associate(observations, 1000)
    words = [Word("x", 0.0, 4.0)]
    chosen, ratio = choose_subject(tracks, [o.t for o in observations], words, 0.25)
    assert ratio is not None and 0.7 < ratio < 1.0  # samples at the switch are uncertain
    order = [c for _, c in chosen]
    assert order[0] != order[-1]  # followed the speaker change
    assert order.count(order[0]) >= 8  # but only after the hold time, not instantly
    silent, none_ratio = choose_subject(tracks, [o.t for o in observations], [], 0.25)
    assert none_ratio is None and len({c for _, c in silent}) == 1


def test_equal_motion_is_uncertain_and_holds() -> None:
    observations = [obs(i * 0.25, (A, 0.03), (B, 0.03)) for i in range(8)]
    tracks = associate(observations, 1000)
    chosen, ratio = choose_subject(tracks, [o.t for o in observations], [Word("x", 0, 2)], 0.25)
    assert ratio == 0.0 and len({c for _, c in chosen}) == 1


def test_diarization_prior_breaks_ties_after_learning() -> None:
    observations = [obs(i * 0.25, (A, 0.06), (B, 0.0)) for i in range(8)]
    observations += [obs(2 + i * 0.25, (A, 0.03), (B, 0.03)) for i in range(4)]
    tracks = associate(observations, 1000)
    words = [Word("a", 0.0, 3.2, "S1")]
    chosen, _ = choose_subject(tracks, [o.t for o in observations], words, 0.25)
    assert len({c for _, c in chosen}) == 1  # S1 stays on the face it was learnt on


def test_keyframes_are_increasing_and_pan_speed_limited() -> None:
    observations = [obs(i * 0.25, (A, 0.0)) for i in range(4)] + [
        obs(1 + i * 0.25, (B, 0.0)) for i in range(4)
    ]
    tracks = associate(observations, 1000, max_jump=0.5)
    chosen = [(o.t, 0) for o in observations]
    frames = smooth_keyframes(chosen, tracks, 1000, 0.0, 0.25)
    times = [t for t, _ in frames]
    assert times == sorted(set(times))
    steps = [abs(b - a) for (_, a), (_, b) in pairwise(frames)]
    assert max(steps) <= 0.6 * 1000 * 0.25 + 1e-6
