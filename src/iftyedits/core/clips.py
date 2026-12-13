"""Clip candidate models and configurable, explainable scoring weights."""

from __future__ import annotations

from dataclasses import dataclass, field

DIMENSIONS = (
    "hook",
    "emotion",
    "story",
    "entertainment",
    "context",
    "standalone",
    "pacing",
    "ending",
)


@dataclass(frozen=True, slots=True)
class ScoreWeights:
    """Relative importance of each scoring dimension; normalised on use."""

    hook: float = 2.0
    emotion: float = 1.0
    story: float = 1.0
    entertainment: float = 1.0
    context: float = 1.0
    standalone: float = 1.5
    pacing: float = 1.0
    ending: float = 1.5

    def __post_init__(self) -> None:
        values = [getattr(self, name) for name in DIMENSIONS]
        if any(v < 0 for v in values) or sum(values) <= 0:
            raise ValueError("Weights must be non-negative with a positive sum")

    def normalised(self) -> dict[str, float]:
        """Weights scaled to sum to 1."""
        total = sum(getattr(self, name) for name in DIMENSIONS)
        return {name: getattr(self, name) / total for name in DIMENSIONS}


@dataclass(frozen=True, slots=True)
class ClipScore:
    """Per-dimension scores in [0, 1] plus the reasons behind them.

    The total is an estimated editorial quality, not a prediction of views.
    """

    dimensions: dict[str, float]
    reasons: dict[str, str]
    total: float


@dataclass(frozen=True, slots=True)
class ClipCandidate:
    """A proposed clip: a time range of the source and its explained score."""

    start: float
    end: float
    text: str
    score: ClipScore
    notes: list[str] = field(default_factory=list)

    @property
    def duration(self) -> float:
        """Length in seconds."""
        return self.end - self.start
