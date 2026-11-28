"""Choose where the 9:16 window sits in a wide frame (pure functions, no I/O).

Two kinds of evidence are used. When a face detector is available, the window follows
where faces are (:func:`face_position`); it only ever knows *where* a face is, never whose
it is. Otherwise the picture is judged by *visual interest per column*: edges and detail,
which is where text, game action and slide content are. Both can be wrong, so the result
is only ever a starting position the user can change, and an unclear picture falls back to
the centre. :func:`follow_subject` turns either kind of reading into a calm window path.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

CENTER = 0.5
MIN_CONTRAST = 1.25
"""The best window must hold this many times the average interest of a window, else the
picture has no clear subject and the centre is kept."""
MIN_SAMPLES = 2


@dataclass(frozen=True, slots=True)
class CropSuggestion:
    """A proposed window position (0 = left edge, 1 = right edge) and how it was chosen."""

    position: float
    method: str
    """``"detail"`` (found a busier area), ``"center"`` (nothing stood out) or ``"none"``."""
    confidence: float
    note: str


def best_window(columns: Sequence[float], window_frac: float) -> tuple[float, float]:
    """``(position, contrast)`` of the busiest window covering ``window_frac`` of the width.

    ``position`` is 0..1 as ``crop_position`` expects. ``contrast`` is the busiest window's
    interest divided by the average window's (1.0 means the frame is evenly busy).
    """
    width = len(columns)
    window = max(1, min(width, round(width * window_frac)))
    if width < 2 or window >= width:
        return CENTER, 1.0
    clean = [c if math.isfinite(c) and c > 0 else 0.0 for c in columns]
    total = sum(clean)
    if total <= 0.0:
        return CENTER, 1.0
    running = sum(clean[:window])
    sums = [running]
    for index in range(window, width):
        running += clean[index] - clean[index - window]
        sums.append(running)
    mean = sum(sums) / len(sums)
    top = max(sums)
    # every window that holds the whole subject ties; take the middle of the tied run nearest
    # the centre so a small subject sits mid-frame, not on the edge of the window
    tied = [i for i, v in enumerate(sums) if v >= top - 1e-9 * max(1.0, abs(top))]
    runs: list[list[int]] = [[tied[0]]]
    for index in tied[1:]:
        if index == runs[-1][-1] + 1:
            runs[-1].append(index)
        else:
            runs.append([index])
    centre = (len(sums) - 1) / 2
    run = min(runs, key=lambda r: abs((r[0] + r[-1]) / 2 - centre))
    best = run[(len(run) - 1) // 2]
    contrast = sums[best] / mean if mean > 0 else 1.0
    return best / (len(sums) - 1), contrast


def suggest_position(
    frames: Sequence[Sequence[float]], window_frac: float, *, min_contrast: float = MIN_CONTRAST
) -> CropSuggestion:
    """Combine the column interest of several frames into one steady crop position."""
    if len(frames) < MIN_SAMPLES:
        return CropSuggestion(CENTER, "none", 0.0, "Too few frames could be read; centred.")
    picks = [best_window(f, window_frac) for f in frames]
    position = statistics.median(p for p, _ in picks)
    contrast = statistics.median(c for _, c in picks)
    spread = max(p for p, _ in picks) - min(p for p, _ in picks)
    if contrast < min_contrast:
        return CropSuggestion(
            CENTER, "center", 0.0, "Nothing in the picture stood out, so it is centred."
        )
    confidence = max(0.0, min(1.0, (contrast - 1.0) / 2.0)) * (1.0 - min(1.0, spread))
    note = (
        "Placed over the busiest part of the picture."
        if spread < 0.35
        else "The busy area moves around, so this is a compromise; check the crop guide."
    )
    return CropSuggestion(round(position, 3), "detail", round(confidence, 2), note)


# ---------------------------------------------------------------------- following a subject

DEAD_ZONE = 0.08
"""Subject drift (as a share of the sideways travel) that is ignored; the window stays put."""
MAX_SPEED = 0.12
"""Fastest window movement, in share of the travel per second (a slow, steady pan)."""
CUT_JUMP = 0.35
"""A jump this large between two samples, with a cut flagged, moves the window instantly."""
MIN_TRAVEL = 0.1
"""If the window would move less than this overall, one steady position is used instead."""
MAX_KEYFRAMES = 24
DWELL_READINGS = 2
"""Consecutive readings on the same side of the dead zone before the window starts to move."""


MIN_FACE_HEIGHT = 0.08
"""Faces shorter than this share of the frame height (a crowd, a poster) are ignored."""
SWITCH_RATIO = 1.3
"""Another face must be this much more prominent before the window leaves the current one."""
GROUP_FIT = 0.9
"""Faces are framed together when they span at most this share of the window."""


@dataclass(frozen=True, slots=True)
class FaceBox:
    """A detected face as fractions (0..1) of the frame: a location, never an identity."""

    x: float
    y: float
    width: float
    height: float
    score: float

    @property
    def center_x(self) -> float:
        """Horizontal centre of the face."""
        return self.x + self.width / 2

    @property
    def prominence(self) -> float:
        """How much the face dominates the picture (size times detector score)."""
        return self.width * self.height * self.score


def face_position(
    faces: Sequence[FaceBox], window_frac: float, previous: float | None = None
) -> tuple[float, float] | None:
    """``(window position, trust)`` that frames the faces, or ``None`` if there are none.

    Faces that fit in one window are framed together. Otherwise the most prominent face
    wins, but the face already in the window (``previous`` position) is kept unless another
    is clearly more prominent, so two people do not make the picture swing back and forth.
    """
    usable = [f for f in faces if f.height >= MIN_FACE_HEIGHT and f.width > 0]
    if not usable or not 0.0 < window_frac < 1.0:
        return None
    left = min(f.x for f in usable)
    right = max(f.x + f.width for f in usable)
    if right - left <= window_frac * GROUP_FIT:
        centre = (left + right) / 2
        trust = max(f.score for f in usable)
    else:
        main = max(usable, key=lambda f: (f.prominence, -f.x))
        if previous is not None:
            start = previous * (1.0 - window_frac)
            inside = [f for f in usable if start <= f.center_x <= start + window_frac]
            if inside:
                current = max(inside, key=lambda f: (f.prominence, -f.x))
                if main.prominence < current.prominence * SWITCH_RATIO:
                    main = current
        centre = main.center_x
        trust = main.score
    position = (centre - window_frac / 2) / (1.0 - window_frac)
    return min(1.0, max(0.0, position)), min(1.0, max(0.0, trust))


FACECAM_MIN_FACE = 0.04
"""Smallest face (share of the frame height) that can belong to a face camera."""
FACECAM_MAX_FACE = 0.28
"""A taller face means the person is the picture, not an inset in it."""
FACECAM_COVERAGE = 0.6
"""Share of the sampled pictures in which the same small face must appear."""
FACECAM_REACH = 0.09
"""How far (share of the frame) that face may move between pictures."""
FACECAM_MIN_READINGS = 4
FACECAM_EDGE_X = 0.3
FACECAM_EDGE_Y = 0.4
FACECAM_SIDE = 0.32
"""A face this far from the middle (share of the width) hugs a side of the picture: a camera
placed there need not sit in a corner."""
FACECAM_OUTRANKED = 2.0
FACECAM_OUTRANKED_SHARE = 0.4
"""A camera whose face is this much smaller than another face seen in this share of the
pictures is not the main one: the main camera moved, so no camera is chosen."""
PERSON_FACE = 0.2
PERSON_SHARE = 0.5
"""A face this tall (share of the frame) in this share of the pictures means a person is
the picture."""
SPEAKER_MARGIN = 1.1
"""A smaller camera must move its mouth this much more than a larger one to be chosen."""
SPEAKER_FLOOR = 0.005
"""Less mouth movement than this is noise, not talking."""


def facecam_faces(readings: Sequence[Sequence[FaceBox]]) -> list[FaceBox]:
    """The typical face of every face camera the clip shows, the largest first.

    A face camera is a small face that stays in the same corner or against the same side of
    the picture in most of the sampled moments. A large face (someone talking to the camera)
    or a face in the middle of the picture does not count. When a much larger face keeps
    showing outside every camera found (the main camera moved), the clip has no usable one.
    Only positions are compared; nobody is identified.
    """
    if len(readings) < FACECAM_MIN_READINGS:
        return []
    bigger = sum(1 for faces in readings if any(f.height > FACECAM_MAX_FACE for f in faces))
    if bigger * 2 >= len(readings):
        return []
    left = [face for faces in readings for face in faces if _placed_like_a_camera(face)]
    found: list[FaceBox] = []
    while left:
        best: list[FaceBox] = []
        for anchor in left:
            group: list[FaceBox] = []
            for faces in readings:
                near = [f for f in faces if f in left and _near(f, anchor)]
                if near:
                    group.append(max(near, key=lambda f: f.score))
            if len(group) > len(best):
                best = group
        if len(best) < FACECAM_COVERAGE * len(readings):
            break
        typical = FaceBox(
            statistics.median(f.x for f in best),
            statistics.median(f.y for f in best),
            statistics.median(f.width for f in best),
            statistics.median(f.height for f in best),
            statistics.median(f.score for f in best),
        )
        found.append(typical)
        left = [f for f in left if f not in best and not _near(f, typical)]
    found.sort(key=lambda f: -f.height)
    return [] if found and _outranked(readings, found) else found


def facecam_face(readings: Sequence[Sequence[FaceBox]]) -> FaceBox | None:
    """The typical face of the largest face camera, or ``None`` if the clip shows none."""
    found = facecam_faces(readings)
    return found[0] if found else None


def _placed_like_a_camera(face: FaceBox) -> bool:
    if not FACECAM_MIN_FACE <= face.height <= FACECAM_MAX_FACE:
        return False
    across = abs(face.center_x - 0.5)
    down = abs(face.y + face.height / 2 - 0.5)
    corner = across >= 0.5 - FACECAM_EDGE_X and down >= 0.5 - FACECAM_EDGE_Y
    return corner or across >= FACECAM_SIDE


def _outranked(readings: Sequence[Sequence[FaceBox]], cameras: Sequence[FaceBox]) -> bool:
    """True when a face far larger than the largest camera keeps showing somewhere else."""
    limit = cameras[0].height * FACECAM_OUTRANKED
    seen = sum(
        1
        for faces in readings
        if any(f.height >= limit and not any(_near(f, c) for c in cameras) for f in faces)
    )
    return seen >= FACECAM_OUTRANKED_SHARE * len(readings)


CAMERA_ABOVE = 0.7
CAMERA_BELOW = 1.0
"""How much of the camera is kept above and below the face, in face heights."""


def camera_window(
    box: tuple[float, float, float, float], face: FaceBox
) -> tuple[float, float, float, float]:
    """``box`` with its top and bottom drawn in around ``face``, so the head stays whole.

    A camera without a clear border gets a tall box; cutting that to the panel would take
    the top of the head off.
    """
    x, y, width, height = box
    top = max(y, face.y - CAMERA_ABOVE * face.height)
    bottom = min(y + height, face.y + (1 + CAMERA_BELOW) * face.height)
    return x, round(top, 3), width, round(min(1.0 - round(top, 3), bottom - top), 3)


def shows_person(readings: Sequence[Sequence[FaceBox]]) -> bool:
    """True when a person is the picture: a large face in at least half of the moments."""
    if not readings:
        return False
    seen = sum(1 for faces in readings if any(f.height >= PERSON_FACE for f in faces))
    return seen >= PERSON_SHARE * len(readings)


def choose_speaker(motions: Sequence[float]) -> int:
    """Which camera's person is talking, given the mouth movement of each.

    The cameras come largest first. A later one wins only by a clear margin, so a close
    call (nobody talking, noise) keeps the main camera.
    """
    chosen = 0
    for index, motion in enumerate(motions):
        if motion >= SPEAKER_FLOOR and motion > motions[chosen] * SPEAKER_MARGIN:
            chosen = index
    return chosen


FACECAM_GROWTH = 1.2
"""A face this much taller than usual, and this much further from the camera's corner, means
the camera was enlarged at that moment."""
FACECAM_GROWN_SHIFT_RATIO = 1.15
FACECAM_GROWN_SHIFT = 0.15
"""Furthest (share of the frame) that face may be from its usual place."""


def grown_faces(readings: Sequence[Sequence[FaceBox]], usual: FaceBox) -> list[tuple[int, FaceBox]]:
    """``(picture index, face)`` for the moments the face camera is shown larger than usual.

    A camera enlarged from its corner makes the face bigger and moves it away from that
    corner. Leaning towards the camera only does the first, so it is not counted.
    """
    corner_x = 1.0 if usual.center_x > 0.5 else 0.0
    corner_y = 1.0 if usual.y + usual.height / 2 > 0.5 else 0.0

    def away(face: FaceBox) -> float:
        return math.hypot(face.center_x - corner_x, face.y + face.height / 2 - corner_y)

    found: list[tuple[int, FaceBox]] = []
    for index, faces in enumerate(readings):
        near = [
            f
            for f in faces
            if f.height >= usual.height * FACECAM_GROWTH
            and f.height <= FACECAM_MAX_FACE * FACECAM_GROWTH
            and away(f) >= away(usual) * FACECAM_GROWN_SHIFT_RATIO
            and abs(f.center_x - usual.center_x) <= FACECAM_GROWN_SHIFT
            and abs(f.y + f.height / 2 - usual.y - usual.height / 2) <= FACECAM_GROWN_SHIFT
        ]
        if near:
            found.append((index, max(near, key=lambda f: f.score)))
    return found


@dataclass(frozen=True, slots=True)
class FaceCamera:
    """A face camera found in a clip. Boxes are ``(x, y, width, height)`` frame fractions."""

    box: tuple[float, float, float, float]
    """Where the camera usually is."""
    reach: tuple[float, float, float, float] | None = None
    """Everything it covers when it is enlarged for a moment, if it ever is."""
    side: tuple[float, float, float, float] | None = None
    """Another person's camera, left out of the game picture when that costs little."""


def _near(a: FaceBox, b: FaceBox) -> bool:
    dy = (a.y + a.height / 2) - (b.y + b.height / 2)
    return abs(a.center_x - b.center_x) <= FACECAM_REACH and abs(dy) <= FACECAM_REACH


@dataclass(frozen=True, slots=True)
class FramingObservation:
    """Where the subject was at one sampled moment (seconds from the clip start)."""

    time_s: float
    position: float
    """Window position (0..1) that centres the subject at this moment."""
    weight: float = 1.0
    """Trust in this reading (0 = none). Weak readings are ignored."""
    cut: bool = False
    """True when the picture changed completely since the previous sample (a scene cut)."""


@dataclass(frozen=True, slots=True)
class CropPath:
    """A smooth window path as ``(seconds from clip start, position)`` keyframes."""

    keyframes: tuple[tuple[float, float], ...]
    method: str
    """``"follow"`` (moves), ``"steady"`` (one position), ``"center"`` or ``"none"``."""
    confidence: float
    note: str

    @property
    def moves(self) -> bool:
        """True when the window changes position during the clip."""
        return len({round(p, 3) for _, p in self.keyframes}) > 1


def follow_subject(
    observations: Sequence[FramingObservation],
    duration_s: float,
    *,
    dead_zone: float = DEAD_ZONE,
    max_speed: float = MAX_SPEED,
    min_weight: float = 0.05,
    cut_jump: float = CUT_JUMP,
) -> CropPath:
    """Turn noisy per-moment subject positions into a calm window path.

    Rules: readings are smoothed with a median of three; the window holds still while the
    subject stays inside the dead zone; when it leaves, the window moves toward it at no
    more than ``max_speed`` (so there are no jumps), except across a scene cut where it may
    jump at once; if the path would barely move, one steady position is returned. Fewer than
    two usable readings return the centre. The path is deterministic.
    """
    usable = sorted(
        (
            o
            for o in observations
            if math.isfinite(o.time_s) and math.isfinite(o.position) and o.weight >= min_weight
        ),
        key=lambda o: o.time_s,
    )
    if duration_s <= 0 or len(usable) < MIN_SAMPLES:
        return CropPath(((0.0, CENTER),), "none", 0.0, "Too few readings; centred.")
    raw = [min(1.0, max(0.0, o.position)) for o in usable]
    smooth = list(raw)
    for i in range(len(raw)):
        if usable[i].cut:
            continue
        lo = i - 1 if i > 0 and not usable[i].cut else i
        hi = i + 1 if i + 1 < len(raw) and not usable[i + 1].cut else i
        smooth[i] = statistics.median(raw[lo : hi + 1])
    held = smooth[0]
    keys: list[tuple[float, float]] = [(0.0, round(held, 3))]
    last_t = 0.0
    streak, last_side = 0, 0
    for obs, target in zip(usable, smooth, strict=True):
        t = min(max(obs.time_s, 0.0), duration_s)
        dt = max(0.0, t - last_t)
        if obs.cut and abs(target - held) >= cut_jump:
            if t > last_t:
                keys.append((round(max(last_t, t - 0.001), 3), round(held, 3)))
            held = target
        elif abs(target - held) > dead_zone:
            side = 1 if target > held else -1
            streak = streak + 1 if side == last_side else 1
            last_side = side
            if streak >= DWELL_READINGS:  # a lone or flip-flopping reading never moves it
                step = max_speed * dt
                held = held + max(-step, min(step, target - held))
        else:
            streak, last_side = 0, 0
        if t > last_t or keys[-1][1] != round(held, 3):
            keys.append((round(t, 3), round(held, 3)))
            last_t = max(last_t, t)
    if last_t < duration_s:
        keys.append((round(duration_s, 3), round(held, 3)))
    positions = [p for _, p in keys]
    confidence = round(sum(o.weight for o in usable) / len(usable), 2)
    confidence = max(0.0, min(1.0, confidence))
    if max(positions) - min(positions) < MIN_TRAVEL:
        steady = round(statistics.median(smooth), 3)
        return CropPath(
            ((0.0, steady),),
            "steady",
            confidence,
            "The subject stays put, so the window is steady.",
        )
    return CropPath(
        _thin(keys), "follow", confidence, "The window follows the subject with a slow, smooth pan."
    )


def _thin(keys: list[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    """Drop repeated times and cap the keyframe count (keeps the first and last).

    Over the cap, the keyframe whose removal changes the path least goes first, so the
    instant jumps at scene cuts survive.
    """
    clean: list[tuple[float, float]] = []
    for t, p in keys:
        if clean and t <= clean[-1][0]:
            clean[-1] = (clean[-1][0], p) if t == clean[-1][0] else clean[-1]
            continue
        if len(clean) >= 2 and clean[-1][1] == p == clean[-2][1]:
            clean[-1] = (t, p)
            continue
        clean.append((t, p))
    while len(clean) > MAX_KEYFRAMES:
        del clean[min(range(1, len(clean) - 1), key=lambda i: _removal_error(clean, i))]
    return tuple(clean)


def _removal_error(keys: Sequence[tuple[float, float]], index: int) -> float:
    """How far the path moves at ``index`` if that keyframe is removed."""
    (t0, p0), (t, p), (t1, p1) = keys[index - 1], keys[index], keys[index + 1]
    return abs(p - (p0 + (p1 - p0) * (t - t0) / (t1 - t0)))


def position_at(path: Sequence[tuple[float, float]], t: float) -> float:
    """Window position at ``t`` seconds by linear interpolation between keyframes."""
    if not path:
        return CENTER
    if t <= path[0][0]:
        return path[0][1]
    for (t0, p0), (t1, p1) in pairwise(path):
        if t <= t1:
            return p0 if t1 <= t0 else p0 + (p1 - p0) * (t - t0) / (t1 - t0)
    return path[-1][1]
