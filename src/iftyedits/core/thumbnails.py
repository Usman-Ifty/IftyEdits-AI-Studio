"""Thumbnail looks, prompt suggestions and the words asked of the AI models.

Pure functions: no I/O. The free thumbnail is a frame of the Short with a headline drawn on it;
a text model may choose the words and the look. A paid image model may draw the picture instead.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from iftyedits.core.errors import LlmFormatError, ThumbnailError

THUMBNAIL_SIZE = (1080, 1920)
HEADLINE_MAX = 40
PROMPT_MAX = 600
IDEAS = 3
MAX_BYTES = 2 * 1024 * 1024
"""The largest thumbnail YouTube accepts; every stored picture stays within it."""
OWN_TYPES = ("jpg", "jpeg", "png", "webp")
OWN_MAX_MB = 20
OWN_MAX_PIXELS = 50_000_000
OWN_LONG_SIDE = 1920
POSITIONS = ("top", "middle", "bottom")


@dataclass(frozen=True, slots=True)
class Look:
    """Colours of a drawn thumbnail."""

    label: str
    text: str
    accent: str
    outline: str
    shade: str


LOOKS: dict[str, Look] = {
    "bold": Look("Bold yellow", "#FFFFFF", "#FFE100", "#000000", "#000000"),
    "alert": Look("Red alert", "#FFFFFF", "#FF2D2D", "#000000", "#2A0000"),
    "neon": Look("Neon", "#FFFFFF", "#00F0FF", "#12002E", "#12002E"),
    "money": Look("Money green", "#FFFFFF", "#39FF6A", "#002A0C", "#00200A"),
    "clean": Look("Clean white", "#FFFFFF", "#FFFFFF", "#101010", "#000000"),
}

SUGGESTIONS: dict[str, str] = {
    "Shocked": "Shocked reaction. Short headline that sounds surprised. Red and urgent.",
    "Mystery": "Make people curious with a question. Do not give away what happens. Neon colours.",
    "Funny": "Playful and funny. A headline that teases the funniest moment. Bright yellow.",
    "Big moment": "Make it feel like the biggest moment of the stream. Large bold headline.",
    "Clean": "Simple and clean. Calm headline of two or three words, white text.",
}
"""Ready prompts the owner can start from."""


@dataclass(frozen=True, slots=True)
class Design:
    """What a drawn thumbnail says and how it looks."""

    headline: str
    accent: str = ""
    """The word of the headline drawn in the accent colour."""
    look: str = "bold"
    position: str = "bottom"

    def validate(self) -> Design:
        """Return a tidy copy; raise :class:`ThumbnailError` with a clear reason."""
        headline = " ".join(self.headline.split())
        if not headline:
            raise ThumbnailError("Type a headline for the thumbnail.")
        if len(headline) > HEADLINE_MAX:
            raise ThumbnailError(f"Keep the headline within {HEADLINE_MAX} characters.")
        if self.look not in LOOKS:
            raise ThumbnailError(f"Unknown look {self.look!r}")
        if self.position not in POSITIONS:
            raise ThumbnailError(f"Unknown headline position {self.position!r}")
        return Design(headline, self.accent.strip(), self.look, self.position)


def clean_prompt(text: str) -> str:
    """The owner's prompt, single spaced and bounded."""
    cleaned = " ".join(text.replace("\x00", " ").split())
    if len(cleaned) > PROMPT_MAX:
        raise ThumbnailError(f"Keep the prompt within {PROMPT_MAX} characters.")
    return cleaned


def short_headline(title: str) -> str:
    """A headline made from the title when no model writes one."""
    words: list[str] = []
    for word in re.sub(r"#\S+", "", title).split():
        if len(" ".join([*words, word])) > HEADLINE_MAX or len(words) == 5:
            break
        words.append(word)
    return " ".join(words).strip(" -:,.|") or "Watch this"


DESIGN_SYSTEM = (
    "You design thumbnails for YouTube Shorts. Answer with one JSON object only. Never promise "
    "something that does not happen in the clip, never use hateful or sexual wording, and do not "
    "swear."
)


def design_prompt(owner: str, title: str, transcript: str, language: str) -> str:
    """Ask a text model for the headline and look of a drawn thumbnail."""
    looks = ", ".join(f"{name} ({look.label})" for name, look in LOOKS.items())
    return (
        f"Title of the Short: {title}\n"
        f"What is said in it:\n{transcript or '(no speech)'}\n\n"
        f"The owner's wish: {owner or '(none)'}\n\n"
        f"Write the headline in {language}: 2 to 5 words, at most {HEADLINE_MAX} characters, "
        "exciting but true to the clip.\n"
        'Answer as {"headline": "...", "accent": "one word of the headline to colour", '
        f'"look": "one of {looks}", "position": "top, middle or bottom"}}'
    )


def ideas_prompt(title: str, transcript: str) -> str:
    """Ask a text model for prompt ideas that fit this Short."""
    return (
        f"Title of the Short: {title}\n"
        f"What is said in it:\n{transcript or '(no speech)'}\n\n"
        f"Suggest {IDEAS} different thumbnail ideas for this clip. Each is one sentence of at "
        "most 25 words saying the mood, what the headline should tease and the colours.\n"
        'Answer as {"ideas": ["...", "...", "..."]}'
    )


def _object(reply: str) -> dict[str, object]:
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end <= start:
        raise LlmFormatError("The AI reply was not in the expected form.")
    try:
        data = json.loads(reply[start : end + 1])
    except ValueError as exc:
        raise LlmFormatError("The AI reply was not in the expected form.") from exc
    if not isinstance(data, dict):
        raise LlmFormatError("The AI reply was not in the expected form.")
    return data


def parse_design(reply: str) -> Design:
    """The design in a model reply; unknown looks and places fall back to the defaults."""
    data = _object(reply)
    headline = " ".join(str(data.get("headline") or "").split())
    if not headline:
        raise LlmFormatError("The AI reply had no headline.")
    if len(headline) > HEADLINE_MAX:
        headline = short_headline(headline)
    look = str(data.get("look") or "").strip().lower().split(" ")[0]
    position = str(data.get("position") or "").strip().lower()
    return Design(
        headline,
        str(data.get("accent") or "").strip(),
        look if look in LOOKS else "bold",
        position if position in POSITIONS else "bottom",
    ).validate()


def parse_ideas(reply: str) -> tuple[str, ...]:
    """The prompt ideas in a model reply."""
    found = _object(reply).get("ideas")
    if not isinstance(found, list):
        raise LlmFormatError("The AI reply had no ideas.")
    ideas = [" ".join(str(i).split())[:PROMPT_MAX] for i in found if str(i).strip()]
    if not ideas:
        raise LlmFormatError("The AI reply had no ideas.")
    return tuple(ideas[:IDEAS])


def image_prompt(owner: str, headline: str, title: str) -> str:
    """The instruction for an image model, with a frame of the Short attached."""
    words = (
        f"Add the headline “{headline}” in huge bold readable letters, spelled exactly."
        if headline
        else "Add a headline of 2 to 4 words in huge bold readable letters that fits the title."
    )
    return (
        "Create a vertical 9:16 YouTube Shorts thumbnail from the attached frame. Keep the "
        "people and the scene recognisable, make it vivid and high contrast with a clear focal "
        f"point. {words} Keep the lowest fifth free of text. Do not add logos, watermarks, "
        f"platform buttons or people who are not in the frame.\nTitle of the Short: {title}\n"
        f"The owner's wish: {owner or '(none)'}"
    )
