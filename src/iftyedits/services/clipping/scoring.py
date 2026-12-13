"""Deterministic, explainable heuristic scoring of a candidate's transcript.

These are transparent text heuristics. They estimate editorial quality only.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from iftyedits.core.clips import DIMENSIONS, ClipScore, ScoreWeights
from iftyedits.core.transcript import Sentence

_EMOTION = frozenset(
    [
        "love",
        "hate",
        "crazy",
        "insane",
        "amazing",
        "terrifying",
        "shocking",
        "incredible",
        "afraid",
        "angry",
        "cried",
        "laughed",
        "wow",
        "never",
        "always",
        "worst",
        "best",
        "secret",
        "mistake",
        "truth",
    ]
)
_STORY = frozenset(
    ["then", "suddenly", "finally", "because", "so", "but", "when", "after", "before", "happened"]
)
_DANGLING_START = frozenset(
    [
        "and",
        "but",
        "so",
        "because",
        "also",
        "then",
        "which",
        "that",
        "he",
        "she",
        "they",
        "it",
        "this",
        "those",
        "these",
    ]
)
_REFERENTS = frozenset(["he", "she", "they", "it", "this", "that", "those", "these"])
_FILLERS = frozenset(["um", "uh", "er", "hmm", "like", "basically", "literally"])
_HOOK_PHRASES = (
    "what if", "here's", "the truth", "nobody", "the secret", "you won't", "stop ", "never ",
    "biggest", "mistake", "why ",
)  # fmt: skip


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z']+", text.lower())


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def score_sentences(sentences: Sequence[Sentence], weights: ScoreWeights) -> ClipScore:
    """Score the sentences of one candidate clip with per-dimension reasons."""
    if not sentences:
        raise ValueError("Cannot score an empty candidate")
    first, last = sentences[0], sentences[-1]
    text = " ".join(s.text for s in sentences)
    tokens = _tokens(text)
    first_tokens = _tokens(first.text)
    duration = max(last.end - first.start, 1e-6)
    dims: dict[str, float] = {}
    why: dict[str, str] = {}

    lowered = first.text.lower()
    phrase_hit = next((p.strip() for p in _HOOK_PHRASES if p in lowered), None)
    is_question = first.text.rstrip().endswith("?")
    dims["hook"] = _clamp(
        0.3 + 0.35 * bool(phrase_hit) + 0.25 * is_question + 0.1 * (len(first_tokens) <= 14)
    )
    why["hook"] = (
        f"opens with hook phrase '{phrase_hit}'"
        if phrase_hit
        else "opens with a question"
        if is_question
        else "no strong opening hook detected"
    )

    emo = sum(t in _EMOTION for t in tokens) + text.count("!")
    dims["emotion"] = _clamp(emo / 4)
    why["emotion"] = f"{emo} emotive word/exclamation cues"

    story = sum(t in _STORY for t in tokens)
    dims["story"] = _clamp(story / 4)
    why["story"] = f"{story} narrative connectives"

    questions = text.count("?")
    speakers = {w.speaker for s in sentences for w in s.words if w.speaker}
    ent = 0.25 * min(questions, 2) + 0.25 * min(len(speakers) - 1, 1 if speakers else 0) + emo * 0.1
    dims["entertainment"] = _clamp(ent)
    why["entertainment"] = f"{questions} questions, {len(speakers)} speakers"

    refs = sum(t in _REFERENTS for t in first_tokens[:3])
    dims["context"] = _clamp(
        1.0 - 0.4 * refs - (0.3 if first_tokens[:1] and first_tokens[0] in _DANGLING_START else 0)
    )
    why["context"] = (
        "starts with an unresolved reference"
        if dims["context"] < 0.7
        else "opening is self-explanatory"
    )

    complete = last.text.rstrip().endswith((".", "?", "!"))
    dims["standalone"] = _clamp(0.4 * complete + 0.3 * dims["context"] + 0.3 * (len(tokens) >= 25))
    why["standalone"] = (
        "complete thoughts" if dims["standalone"] >= 0.7 else "may need outside context"
    )

    wps = len(tokens) / duration
    filler = sum(t in _FILLERS for t in tokens) / max(len(tokens), 1)
    dims["pacing"] = _clamp(1.0 - abs(wps - 2.7) / 2.7 - filler * 2)
    why["pacing"] = f"{wps:.1f} words/s, {filler:.0%} filler"

    ends_well = last.text.rstrip().endswith((".", "!", "?"))
    last_tokens = _tokens(last.text)
    weak = bool(last_tokens) and last_tokens[-1] in {
        "and",
        "but",
        "so",
        "because",
        "the",
        "a",
        "to",
    }
    dims["ending"] = _clamp(0.5 + 0.4 * ends_well - 0.5 * weak + 0.1 * (len(last_tokens) >= 5))
    why["ending"] = (
        "ends on a complete sentence" if ends_well and not weak else "ending looks abrupt"
    )

    norm = weights.normalised()
    total = sum(dims[name] * norm[name] for name in DIMENSIONS)
    return ClipScore(dimensions=dims, reasons=why, total=round(total, 4))
