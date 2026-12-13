"""Transcript domain models: timed words and sentences."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

_TERMINALS = (".", "?", "!", "…")


@dataclass(frozen=True, slots=True)
class Word:
    """One spoken word with timestamps in seconds."""

    text: str
    start: float
    end: float
    speaker: str | None = None

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError(f"Word {self.text!r} ends before it starts")


@dataclass(frozen=True, slots=True)
class Sentence:
    """A run of consecutive words forming one sentence."""

    words: tuple[Word, ...]

    @property
    def start(self) -> float:
        """Start time of the first word."""
        return self.words[0].start

    @property
    def end(self) -> float:
        """End time of the last word."""
        return self.words[-1].end

    @property
    def text(self) -> str:
        """Plain text of the sentence."""
        return " ".join(w.text for w in self.words)


def split_sentences(words: Sequence[Word], max_gap: float = 0.9) -> list[Sentence]:
    """Group words into sentences on terminal punctuation or a long pause."""
    sentences: list[Sentence] = []
    current: list[Word] = []
    for index, word in enumerate(words):
        current.append(word)
        next_word = words[index + 1] if index + 1 < len(words) else None
        ends = word.text.endswith(_TERMINALS)
        paused = next_word is not None and next_word.start - word.end >= max_gap
        if ends or paused or next_word is None:
            sentences.append(Sentence(tuple(current)))
            current = []
    return sentences
