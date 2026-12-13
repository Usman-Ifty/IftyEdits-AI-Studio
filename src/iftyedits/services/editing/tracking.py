"""Dynamic face tracking and active-speaker-aware camera planning.

Active speaker heuristic (no extra models): a face is "speaking" when the mouth region of its
box (lower part) changes more between frames than the other faces' while the transcript says
someone is talking. When the evidence is weak the camera holds its current subject; optional
diarization labels are used as a prior once confident samples have linked speakers to faces.
This is a heuristic, not a trained audio-visual sync model: it can be wrong on static shots,
heavy head motion or off-screen speakers.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

import cv2

from iftyedits.adapters.faces import Box, FaceDetector, sample_frame_pairs
from iftyedits.core.transcript import Word


@dataclass(frozen=True, slots=True)
class Observation:
    """Faces seen at one sampled time, with mouth-region motion per face."""

    t: float
    boxes: tuple[Box, ...]
    motions: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Point:
    """One track sample: time, face centre x (source pixels) and mouth motion."""

    t: float
    cx: float
    motion: float


@dataclass(frozen=True, slots=True)
class CameraPlan:
    """How to frame a clip: a panning single shot or a stacked two-person layout."""

    layout: str  # "single" | "stack"
    keyframes: list[tuple[float, float]] = field(default_factory=list)  # (source time, centre x)
    stack_centres: tuple[float, float] | None = None
    frames_sampled: int = 0
    frames_with_faces: int = 0
    confident_ratio: float | None = None  # share of multi-face speech samples decided with evidence

    @property
    def has_faces(self) -> bool:
        """Whether any face evidence exists."""
        return self.frames_with_faces > 0


def mouth_motion(first: Any, later: Any, box: Box) -> float:
    """Mean absolute grey-level change (0..1) in the lower part of a face box."""
    x, y, w, h = box
    top = y + int(h * 0.55)
    a = first[max(top, 0) : max(y + h, 0), max(x, 0) : max(x + w, 0)]
    b = later[max(top, 0) : max(y + h, 0), max(x, 0) : max(x + w, 0)]
    if a.size == 0 or a.shape != b.shape:
        return 0.0
    diff = cv2.absdiff(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), cv2.cvtColor(b, cv2.COLOR_BGR2GRAY))
    return float(diff.mean()) / 255.0


def observe(
    source: Path, start: float, end: float, detector: FaceDetector, step: float = 0.25
) -> list[Observation]:
    """Sample the clip range and detect faces plus their mouth motion."""
    out: list[Observation] = []
    for t, first, later in sample_frame_pairs(source, start, end, step):
        boxes = tuple(detector.detect(first))
        out.append(Observation(t, boxes, tuple(mouth_motion(first, later, b) for b in boxes)))
    return out


def associate(
    observations: Sequence[Observation],
    frame_width: int,
    max_jump: float = 0.15,
    min_share: float = 0.2,
) -> list[list[Point]]:
    """Group per-frame boxes into per-person tracks by nearest centre; drop fleeting tracks."""
    tracks: list[list[Point]] = []
    for obs in observations:
        used: set[int] = set()
        for (x, _y, w, _h), motion in zip(obs.boxes, obs.motions, strict=True):
            cx = x + w / 2
            best: tuple[float, int] | None = None
            for index, track in enumerate(tracks):
                gap = abs(track[-1].cx - cx)
                if (
                    index not in used
                    and gap <= max_jump * frame_width
                    and (best is None or gap < best[0])
                ):
                    best = (gap, index)
            if best is None:
                tracks.append([])
                index = len(tracks) - 1
            else:
                index = best[1]
            used.add(index)
            tracks[index].append(Point(obs.t, cx, motion))
    return [t for t in tracks if len(t) >= max(2, min_share * len(observations))]


def _smoothed(track: Sequence[Point], t: float, window: float) -> float | None:
    near = [p.motion for p in track if abs(p.t - t) <= window]
    return sum(near) / len(near) if near else None


def _point_at(track: Sequence[Point], t: float, tolerance: float) -> Point | None:
    close = min(track, key=lambda p: abs(p.t - t))
    return close if abs(close.t - t) <= tolerance else None


def _speaking(words: Sequence[Word], t: float) -> Word | None:
    return next((w for w in words if w.start - 0.1 <= t <= w.end + 0.2), None)


def choose_subject(
    tracks: Sequence[Sequence[Point]],
    times: Sequence[float],
    words: Sequence[Word],
    step: float,
    margin: float = 1.4,
    min_motion: float = 0.008,
    hold_seconds: float = 1.2,
) -> tuple[list[tuple[float, int | None]], float | None]:
    """Pick the followed track per sample time; also return the share of confident decisions.

    Weak evidence keeps the current subject (hysteresis); switching needs ``hold_seconds`` of
    consistent evidence. Returns [(time, track index or None)] and the confident ratio.
    """
    confident = decided = 0
    votes: dict[str, Counter[int]] = {}
    raw: list[tuple[float, int | None, bool]] = []
    for t in times:
        present = {
            i: (_smoothed(tr, t, 0.75), _point_at(tr, t, step)) for i, tr in enumerate(tracks)
        }
        present = {i: (m, p) for i, (m, p) in present.items() if p is not None and m is not None}
        if not present:
            raw.append((t, None, False))
            continue
        if len(present) == 1:
            raw.append((t, next(iter(present)), True))
            continue
        word = _speaking(words, t)
        if word is None:
            raw.append((t, None, False))
            continue
        decided += 1
        ranked = sorted(present, key=lambda i: present[i][0] or 0.0, reverse=True)
        best, second = (present[ranked[0]][0] or 0.0), (present[ranked[1]][0] or 0.0)
        if best >= min_motion and best >= margin * second:
            confident += 1
            raw.append((t, ranked[0], True))
            if word.speaker:
                votes.setdefault(word.speaker, Counter())[ranked[0]] += 1
        else:
            prior = votes.get(word.speaker or "")
            guess = prior.most_common(1)[0] if prior else None
            usable = guess is not None and guess[1] >= 3 and guess[0] in present
            raw.append((t, guess[0] if usable and guess else None, False))
    current: int | None = None
    pending: tuple[int, float] | None = None
    result: list[tuple[float, int | None]] = []
    for t, choice, _sure in raw:
        if choice is not None and current is None:
            current = choice
        elif choice is not None and choice != current:
            if pending is None or pending[0] != choice:
                pending = (choice, t)
            if t - pending[1] >= hold_seconds:
                current, pending = choice, None
        else:
            pending = None
        result.append((t, current))
    first = next((c for _, c in result if c is not None), None)
    if first is None and tracks:
        first = max(range(len(tracks)), key=lambda i: len(tracks[i]))
    result = [(t, c if c is not None else first) for t, c in result]
    return result, (confident / decided if decided else None)


def smooth_keyframes(
    chosen: Sequence[tuple[float, int | None]],
    tracks: Sequence[Sequence[Point]],
    frame_width: int,
    start: float,
    step: float,
    max_speed: float = 0.6,
    dead_zone: float = 0.02,
) -> list[tuple[float, float]]:
    """Centre-x keyframes: follow the subject, ignore jitter, limit pan speed."""
    keyframes: list[tuple[float, float]] = []
    x: float | None = None
    for t, index in chosen:
        if index is None:
            continue
        point = _point_at(tracks[index], t, 2 * step)
        if point is None:
            continue
        if x is None:
            x = point.cx
            keyframes.append((start, x))
        gap = point.cx - x
        if abs(gap) > dead_zone * frame_width:
            limit = max_speed * frame_width * step
            x += max(-limit, min(limit, gap))
        if t > keyframes[-1][0] + 1e-6:
            keyframes.append((t, x))
    return keyframes


def two_person_centres(
    tracks: Sequence[Sequence[Point]], total_samples: int, min_presence: float = 0.5
) -> tuple[float, float] | None:
    """Left/right face centres when two people are on screen for most of the clip."""
    steady = [t for t in tracks if len(t) >= min_presence * total_samples]
    if len(steady) < 2 or total_samples == 0:
        return None
    centres = sorted(median(p.cx for p in t) for t in steady)
    return centres[0], centres[-1]


def plan_camera(
    source: Path,
    start: float,
    end: float,
    words: Sequence[Word],
    detector: FaceDetector,
    source_width: int,
    source_height: int,
    want_stack: bool = False,
    step: float = 0.25,
) -> CameraPlan:
    """Observe the clip and decide on a dynamic single shot or a two-person stack."""
    observations = observe(source, start, end, detector, step)
    tracks = associate(observations, source_width)
    with_faces = len({p.t for track in tracks for p in track})  # persistent faces only
    if not tracks:
        return CameraPlan("single", [], None, len(observations), 0)
    if want_stack and source_width >= source_height * 9 / 8:
        centres = two_person_centres(tracks, len(observations))
        if centres is not None:
            return CameraPlan("stack", [], centres, len(observations), with_faces)
    chosen, ratio = choose_subject(tracks, [o.t for o in observations], words, step)
    keyframes = smooth_keyframes(chosen, tracks, source_width, start, step)
    return CameraPlan("single", keyframes, None, len(observations), with_faces, ratio)
