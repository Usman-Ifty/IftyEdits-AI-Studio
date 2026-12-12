"""Hand-labelled clip examples for the selection evaluation.

The scripts are written text with even word timing, not real recordings. The good spans are the
spans a person picks as complete, worth-it clips: they open on a thought, carry it through and
end on its payoff. Add real transcripts here as they are labelled; the numbers only describe the
examples present.
"""

from __future__ import annotations

from collections.abc import Sequence

from iftyedits.core.clip_eval import Labelled
from iftyedits.core.models import TranscriptSegment
from tests.clip_fakes import PODCAST, podcast, script

STORY = (
    "Let me tell you about the worst day of my entire gaming career.",
    "We had qualified for the finals after two years of grinding every night.",
    "The whole team was nervous and nobody said a word in the lobby.",
    "Then my keyboard died thirty seconds before the first round started.",
    "I had no backup, no spare, nothing, and the clock was running down.",
    "A stranger from the audience walked up and handed me his own keyboard.",
    "I played the best match of my life on a keyboard I had never touched.",
    "We won the finals and that stranger is now our team manager.",
    "Anyway, that is why I always carry two keyboards everywhere I go.",
    "Okay, moving on to something completely different for today.",
    "Sponsors keep asking me about my settings and honestly they are boring.",
    "Because most of it is just personal preference and nothing more.",
)
MOTIVATION = (
    "Nobody tells you how lonely the first year of building something really is.",
    "You wake up, you work, you post, and nothing happens for months.",
    "I almost quit on day two hundred and eleven.",
    "But I made a deal with myself to post one more video.",
    "That one video reached four hundred thousand people overnight.",
    "The lesson is simple, the next attempt might be the one that works.",
    "So never decide to quit on a bad day, decide on a calm one.",
    "And that is the whole story, thanks for listening to me today.",
)


def _spans(segments: Sequence[TranscriptSegment], first: int, last: int) -> tuple[float, float]:
    return segments[first].start_s, segments[last].end_s


def examples() -> list[tuple[Labelled, tuple[TranscriptSegment, ...]]]:
    """Each labelled example with its transcript segments."""
    pod = podcast()
    story = script(STORY, pauses={7: 1.6})
    motivation = script(MOTIVATION, pauses={2: 0.9})
    assert len(pod) == len(PODCAST)
    return [
        (Labelled("podcast-gaming-story", (_spans(pod, 16, 20),)), pod),
        (Labelled("podcast-viral-turn", (_spans(pod, 4, 7),)), pod),
        (Labelled("keyboard-story", (_spans(story, 0, 7),)), story),
        (Labelled("motivation-arc", (_spans(motivation, 0, 5),)), motivation),
    ]
