"""The TikTok caption: one text from the title, description and hashtags."""

from __future__ import annotations

from iftyedits.core import tiktok as tt


def test_title_description_and_hashtags_become_one_caption() -> None:
    text = tt.caption("Big fail", "He drops it.", ["GTA6", "#funny"])
    assert text == "Big fail\n\nHe drops it.\n\n#GTA6 #funny"


def test_the_title_is_not_repeated() -> None:
    assert tt.caption("Big fail", "big fail\n\nClip from: Show") == "big fail\n\nClip from: Show"


def test_youtube_hashtags_and_repeats_are_dropped() -> None:
    text = tt.caption("T #Shorts", "Body #gta6\n\n#youtubeshorts #GTA6", ["Shorts", "gta6", "new"])
    assert text == "T\n\nBody #gta6\n\n#new"


def test_empty_pieces_leave_no_blank_lines() -> None:
    assert tt.caption("", "", []) == ""
    assert tt.caption("Only title", "") == "Only title"


def test_length_counts_the_way_tiktok_does() -> None:
    assert tt.length("ab") == 2 and tt.length("\U0001f602") == 2
