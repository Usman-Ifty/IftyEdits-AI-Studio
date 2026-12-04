# ruff: noqa: F811
"""Thumbnails: the words, the drawing, the paid image model and sending one with an upload.

The image service and YouTube are local stubs; nothing here shows real Google behaviour.
"""

from __future__ import annotations

import base64
import io
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image, ImageChops
from pydantic import SecretStr

from iftyedits.adapters.gemini_image import API_REVISION, GeminiImageModel
from iftyedits.adapters.thumbnail_render import render_design
from iftyedits.config import Settings
from iftyedits.core import thumbnails as th
from iftyedits.core import youtube as yt
from iftyedits.core.errors import (
    LlmError,
    LlmFormatError,
    LlmQuotaError,
    LlmRateLimitError,
    LlmUnavailableError,
    PublishError,
    ThumbnailError,
    UploadNotApprovedError,
)
from iftyedits.services.publishing import PublishingService
from iftyedits.services.quick_upload import QuickUploadService
from iftyedits.services.shorts import ShortService, build_short_service
from iftyedits.services.thumbnails import KEEP, ThumbnailService, build_thumbnail_service
from iftyedits.services.youtube_upload import (
    THUMBNAIL_EARLY,
    THUMBNAIL_SET,
    YouTubeUploadService,
)
from iftyedits.storage.shorts import ShortProject
from iftyedits.storage.thumbnails import thumbnail_folder, thumbnail_path
from tests.unit.test_ai_providers import Reply, Stub, serve  # noqa: F401
from tests.unit.test_caption_hindi import needs_hindi
from tests.unit.test_phase69_validation import export, project, video  # noqa: F401
from tests.unit.test_quick_upload import (  # noqa: F401
    CHANNEL,
    answers,
    exported,
    named,
    submit,
)
from tests.unit.test_youtube import Google, google, make_client  # noqa: F401

KEY = "image-key-not-real"


def _jpeg(size: tuple[int, int] = (540, 960), colour: str = "#336699") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, "JPEG")
    return buffer.getvalue()


def _drawn(data: bytes) -> bytes:
    block = {"type": "image", "data": base64.b64encode(data).decode()}
    return json.dumps({"steps": [{"type": "model_output", "content": [block]}]}).encode()


# ------------------------------------------------------------------ words


def test_a_design_reply_is_read_and_tidied() -> None:
    reply = (
        'Sure: {"headline": " The  sink  scene ", "accent": "sink", "look": "NEON", '
        '"position": "Top"}'
    )
    assert th.parse_design(reply) == th.Design("The sink scene", "sink", "neon", "top")


def test_unknown_looks_fall_back_and_long_headlines_are_cut() -> None:
    reply = json.dumps({"headline": "word " * 20, "look": "plaid", "position": "side"})
    design = th.parse_design(reply)
    assert design.look == "bold" and design.position == "bottom"
    assert len(design.headline) <= th.HEADLINE_MAX


@pytest.mark.parametrize("reply", ["no json", "{broken", "[]", '{"headline": ""}'])
def test_unusable_design_replies_are_refused(reply: str) -> None:
    with pytest.raises(LlmFormatError):
        th.parse_design(reply)


def test_ideas_are_read_and_bounded() -> None:
    assert th.parse_ideas('{"ideas": ["a", " ", "b", "c", "d"]}') == ("a", "b", "c")
    for reply in ('{"ideas": []}', '{"ideas": "a"}', "x"):
        with pytest.raises(LlmFormatError):
            th.parse_ideas(reply)


def test_a_headline_can_be_made_from_the_title() -> None:
    assert th.short_headline("He found the club at last tonight #shorts") == "He found the club at"
    assert th.short_headline("#only #tags") == "Watch this"


@pytest.mark.parametrize(
    ("design", "message"),
    [
        (th.Design("  "), "Type a headline"),
        (th.Design("x" * 41), "within 40"),
        (th.Design("ok", look="plaid"), "Unknown look"),
        (th.Design("ok", position="side"), "position"),
    ],
)
def test_bad_designs_are_refused(design: th.Design, message: str) -> None:
    with pytest.raises(ThumbnailError, match=message):
        design.validate()


def test_a_long_prompt_is_refused_and_prompts_carry_the_wish() -> None:
    with pytest.raises(ThumbnailError, match="600"):
        th.clean_prompt("x" * 601)
    assert "red colours" in th.design_prompt("red colours", "T", "said", "English")
    drawn = th.image_prompt("red colours", "THE SINK", "T")
    assert "THE SINK" in drawn and "red colours" in drawn and "9:16" in drawn
    assert "2 to 4 words" in th.image_prompt("", "", "T")
    assert len(th.SUGGESTIONS) >= 3


# ------------------------------------------------------------------ drawing


@pytest.mark.parametrize("look", list(th.LOOKS))
@pytest.mark.parametrize("position", th.POSITIONS)
def test_every_look_draws_a_full_size_picture(look: str, position: str) -> None:
    frame = Image.new("RGB", (540, 960), "#405060")
    picture = render_design(frame, th.Design("The sink scene", "sink", look, position))
    assert picture.size == th.THUMBNAIL_SIZE
    plain = render_design(frame, th.Design("Other words here", "", look, position))
    assert ImageChops.difference(picture, plain).getbbox() is not None


@pytest.mark.parametrize(
    "headline",
    ["Supercalifragilisticexpialidocious", pytest.param("क्या हुआ", marks=needs_hindi)],
)
def test_long_words_and_hindi_can_be_drawn(headline: str) -> None:
    picture = render_design(Image.new("RGB", (1920, 1080)), th.Design(headline))
    assert picture.size == th.THUMBNAIL_SIZE


# ------------------------------------------------------------------ the image model


def test_the_image_request_matches_the_documented_shape(
    serve: Callable[[list[Reply]], Stub],
) -> None:
    stub = serve([(200, _drawn(b"picture"), {})])
    model = GeminiImageModel(stub.url, "image-model", KEY, 5)
    assert model.generate("draw", b"frame") == b"picture"
    headers, body = stub.seen[0]
    assert headers["x-goog-api-key"] == KEY and headers["api-revision"] == API_REVISION
    assert body["model"] == "image-model"
    assert body["response_format"] == {"type": "image", "aspect_ratio": "9:16"}
    assert body["input"] == [
        {"type": "text", "text": "draw"},
        {"type": "image", "mime_type": "image/jpeg", "data": base64.b64encode(b"frame").decode()},
    ]


@pytest.mark.parametrize(
    ("status", "body", "error", "message"),
    [
        (429, b"Quota exceeded, limit: 0, model", LlmQuotaError, "billing"),
        (429, b"{}", LlmRateLimitError, "busy"),
        (401, b"{}", LlmUnavailableError, "refused the key"),
        (500, b"{}", LlmError, "HTTP 500"),
        (200, b"{}", LlmFormatError, "unexpected"),
        (200, b'{"steps": []}', LlmFormatError, "without a picture"),
    ],
)
def test_image_failures_are_plain_never_retried_and_hide_the_key(
    serve: Callable[[list[Reply]], Stub],
    status: int,
    body: bytes,
    error: type[LlmError],
    message: str,
) -> None:
    stub = serve([(status, body, {}), (200, _drawn(b"again"), {})])
    with pytest.raises(error, match=message) as caught:
        GeminiImageModel(stub.url, "m", KEY, 5).generate("draw")
    assert len(stub.seen) == 1 and KEY not in str(caught.value)


def test_the_key_is_never_sent_without_https() -> None:
    with pytest.raises(LlmUnavailableError, match="https"):
        GeminiImageModel("http://example.com/v1", "m", KEY, 5)


# ------------------------------------------------------------------ service


class Words:
    name = "words"

    def __init__(self, *replies: str | LlmError) -> None:
        self.replies = list(replies)
        self.asked: list[str] = []

    def complete(self, system: str, user: str, *, max_tokens: int = 2048) -> str:
        self.asked.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, LlmError):
            raise reply
        return reply


@pytest.fixture
def stills(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Stands in for FFmpeg: every still is the same generated picture."""
    asked: list[float] = []
    picture = settings.derived_dir / "still.png"
    picture.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1280, 720), "#224466").save(picture)

    def still(self: ShortService, video_id: int, at_s: float) -> Path:
        asked.append(at_s)
        return picture

    monkeypatch.setattr(ShortService, "still", still)
    return asked


def _maker(
    settings: Settings,
    conn: sqlite3.Connection,
    words: Words | None = None,
    image: GeminiImageModel | None = None,
) -> ThumbnailService:
    publishing = PublishingService(settings, conn, words)
    return ThumbnailService(settings, publishing, build_short_service(settings, conn), image)


def test_the_free_thumbnail_uses_the_prompt_and_a_frame_of_the_short(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject, stills: list[float]
) -> None:
    words = Words('{"headline": "The sink", "look": "alert"}')
    maker = _maker(settings, db_conn, words)
    made = maker.design(project.id, at_s=2.0, prompt="make it red")
    assert "make it red" in words.asked[0] and made.note == ""
    assert stills == [pytest.approx(project.config.start_s + 2.0)]
    with Image.open(made.path) as picture:
        assert picture.size == th.THUMBNAIL_SIZE
    assert maker.listed(project.id) == [made.name]
    assert made.path.is_relative_to(settings.derived_dir)


def test_a_typed_headline_and_look_need_no_ai(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject, stills: list[float]
) -> None:
    words = Words()
    made = _maker(settings, db_conn, words).design(
        project.id, at_s=0, headline="My words", look="neon"
    )
    assert words.asked == [] and made.path.is_file()


@pytest.mark.parametrize(
    ("words", "note"),
    [(Words(LlmRateLimitError("busy")), "title was used"), (None, "needs an AI model")],
)
def test_without_ai_help_the_title_is_used_and_it_says_so(
    settings: Settings,
    db_conn: sqlite3.Connection,
    project: ShortProject,
    stills: list[float],
    words: Words | None,
    note: str,
) -> None:
    made = _maker(settings, db_conn, words).design(project.id, at_s=0, prompt="red")
    assert note in made.note and made.path.is_file()


def test_ideas_need_a_model(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject
) -> None:
    assert _maker(settings, db_conn, Words('{"ideas": ["one"]}')).ideas(project.id) == ("one",)
    with pytest.raises(ThumbnailError, match="No AI model"):
        _maker(settings, db_conn).ideas(project.id)


def test_gemini_pictures_are_off_without_their_own_key(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject
) -> None:
    text_only = settings.model_copy(update={"llm_api_key": SecretStr("text-key")})
    maker = build_thumbnail_service(text_only, db_conn)
    assert maker.image_model is None
    with pytest.raises(ThumbnailError, match="image key"):
        maker.draw(project.id, at_s=0)
    keyed = settings.model_copy(update={"image_api_key": SecretStr(KEY)})
    model = build_thumbnail_service(keyed, db_conn).image_model
    assert model is not None and model.name == "gemini-nano-banana-2.1"


def test_a_gemini_picture_is_fitted_and_saved(
    settings: Settings,
    db_conn: sqlite3.Connection,
    project: ShortProject,
    stills: list[float],
    serve: Callable[[list[Reply]], Stub],
) -> None:
    stub = serve([(200, _drawn(_jpeg((768, 1376))), {}), (200, _drawn(b"not a picture"), {})])
    maker = _maker(settings, db_conn, image=GeminiImageModel(stub.url, "m", KEY, 5))
    made = maker.draw(project.id, at_s=1, prompt="red", headline="Sink")
    assert made.name.startswith("gemini-")
    with Image.open(made.path) as picture:
        assert picture.size == th.THUMBNAIL_SIZE
    with pytest.raises(ThumbnailError, match="could not be read"):
        maker.draw(project.id, at_s=1)
    assert maker.listed(project.id) == [made.name]


def test_old_pictures_are_trimmed_but_never_the_chosen_one(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject, stills: list[float]
) -> None:
    maker = _maker(settings, db_conn)
    first = maker.design(project.id, at_s=0, headline="First")
    maker.publishing.set_thumbnail(project.id, first.name)
    for number in range(KEEP + 2):
        maker.design(project.id, at_s=0, headline=f"Number {number}")
    names = maker.listed(project.id)
    assert first.name in names and len(names) == KEEP + 1


@pytest.mark.parametrize("name", ["../../originals/x.jpg", "design-123.jpg", "other.jpg"])
def test_only_the_studios_own_names_are_accepted(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject, name: str
) -> None:
    assert thumbnail_path(settings, project.id, name) is None
    with pytest.raises(PublishError, match="not available"):
        PublishingService(settings, db_conn, None).set_thumbnail(project.id, name)


# ------------------------------------------------------------------ the owner's own picture


def _bytes(picture: Image.Image, kind: str, **options: object) -> bytes:
    buffer = io.BytesIO()
    picture.save(buffer, kind, **options)
    return buffer.getvalue()


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
def test_an_own_picture_is_kept_as_a_jpeg_of_the_same_shape(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject, kind: str
) -> None:
    maker = _maker(settings, db_conn)
    made = maker.add_own(project.id, _bytes(Image.new("RGB", (640, 360), "#aa3300"), kind))
    assert made.name.startswith("own-") and maker.listed(project.id) == [made.name]
    assert made.path.is_relative_to(settings.derived_dir)
    assert thumbnail_path(settings, project.id, made.name) == made.path
    with Image.open(made.path) as picture:
        assert picture.format == "JPEG" and picture.size == (640, 360)
    maker.publishing.set_thumbnail(project.id, made.name)


def test_a_large_detailed_picture_fits_youtubes_limit(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject
) -> None:
    noise = Image.effect_noise((3000, 2400), 100).convert("RGB")
    made = _maker(settings, db_conn).add_own(project.id, _bytes(noise, "PNG"))
    assert made.path.stat().st_size <= th.MAX_BYTES
    with Image.open(made.path) as picture:
        assert picture.size == (1920, 1536)


def test_transparency_turns_black_and_phone_rotation_is_applied(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject
) -> None:
    maker = _maker(settings, db_conn)
    clear = maker.add_own(project.id, _bytes(Image.new("RGBA", (20, 20), (255, 0, 0, 0)), "PNG"))
    with Image.open(clear.path) as picture:
        assert picture.getpixel((10, 10)) == (0, 0, 0)
    exif = Image.Exif()
    exif[0x0112] = 6  # the camera was held sideways
    turned = maker.add_own(
        project.id, _bytes(Image.new("RGB", (40, 20), "white"), "JPEG", exif=exif)
    )
    with Image.open(turned.path) as picture:
        assert picture.size == (20, 40)


@pytest.mark.parametrize(
    "data",
    [b"", b"not a picture", _jpeg()[:100], _bytes(Image.new("RGB", (8, 8)), "GIF")],
    ids=["empty", "text", "cut off", "gif"],
)
def test_anything_but_a_whole_picture_is_refused(
    settings: Settings, db_conn: sqlite3.Connection, project: ShortProject, data: bytes
) -> None:
    maker = _maker(settings, db_conn)
    with pytest.raises(ThumbnailError, match="opens correctly"):
        maker.add_own(project.id, data)
    assert maker.listed(project.id) == []


@pytest.mark.parametrize(
    ("limit", "value", "message"),
    [("OWN_MAX_MB", 0, "smaller than"), ("OWN_MAX_PIXELS", 100, "too many pixels")],
)
def test_an_oversized_picture_is_refused(
    settings: Settings,
    db_conn: sqlite3.Connection,
    project: ShortProject,
    monkeypatch: pytest.MonkeyPatch,
    limit: str,
    value: int,
    message: str,
) -> None:
    monkeypatch.setattr(th, limit, value)
    maker = _maker(settings, db_conn)
    with pytest.raises(ThumbnailError, match=message):
        maker.add_own(project.id, _jpeg())
    assert maker.listed(project.id) == []


# ------------------------------------------------------------------ with the upload


@pytest.fixture
def waits() -> list[float]:
    return []


@pytest.fixture
def quick(
    settings: Settings,
    db_conn: sqlite3.Connection,
    google: Google,
    tmp_path: Path,
    waits: list[float],
) -> QuickUploadService:
    client = make_client(google, tmp_path)
    publishing = PublishingService(settings, db_conn, None)
    return QuickUploadService(
        YouTubeUploadService(settings, db_conn, publishing, lambda: client, sleep=waits.append)
    )


def _picture(settings: Settings, project_id: int) -> str:
    folder = thumbnail_folder(settings, project_id)
    folder.mkdir(parents=True, exist_ok=True)
    name = "design-0123456789ab.jpg"
    (folder / name).write_bytes(_jpeg())
    return name


def _run(quick: QuickUploadService) -> object:
    row = quick.youtube.conn.execute("SELECT id FROM youtube_uploads ORDER BY id DESC").fetchone()
    return quick.youtube.run_upload(int(row[0]))


def _sent(google: Google) -> list[bytes]:
    return [body for _, path, _, body in google.requests if "thumbnails/set" in path]


def test_an_upload_without_a_thumbnail_is_unchanged(
    quick: QuickUploadService, exported: ShortProject, named: None, google: Google
) -> None:
    plan = quick.plan(exported.id, answers(quick, exported.id), CHANNEL)
    assert plan.details is not None and "thumbnail_name" not in plan.details.to_dict()
    submit(quick, exported.id, answers(quick, exported.id))
    record = _run(quick)
    assert _sent(google) == [] and record.thumbnail_note is None  # type: ignore[attr-defined]


def test_the_approved_picture_is_set_after_youtube_processed_the_video(
    settings: Settings,
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    google: Google,
    waits: list[float],
) -> None:
    name = _picture(settings, exported.id)
    choices = answers(quick, exported.id, thumbnail=name)
    plan = quick.plan(exported.id, choices, CHANNEL)
    assert plan.details is not None and plan.details.thumbnail_name == name
    assert len(plan.details.thumbnail_sha256) == 64
    submit(quick, exported.id, choices)
    google.videos = [{"id": "VID_abc123", "processingDetails": {"processingStatus": "succeeded"}}]
    record = _run(quick)
    assert record.status == yt.UPLOADED  # type: ignore[attr-defined]
    assert record.thumbnail_note == THUMBNAIL_SET  # type: ignore[attr-defined]
    path = thumbnail_path(settings, exported.id, name)
    assert path is not None and _sent(google) == [path.read_bytes()] and waits == []


def test_a_video_still_processing_is_waited_for_a_bounded_time(
    settings: Settings,
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    google: Google,
    waits: list[float],
) -> None:
    submit(
        quick, exported.id, answers(quick, exported.id, thumbnail=_picture(settings, exported.id))
    )
    google.videos = [{"id": "VID_abc123", "processingDetails": {"processingStatus": "processing"}}]
    record = _run(quick)
    assert record.thumbnail_note == THUMBNAIL_EARLY  # type: ignore[attr-defined]
    assert len(waits) == 19 and len(_sent(google)) == 1


def test_a_refused_thumbnail_does_not_fail_the_upload(
    settings: Settings,
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    google: Google,
) -> None:
    submit(
        quick, exported.id, answers(quick, exported.id, thumbnail=_picture(settings, exported.id))
    )
    google.videos = [{"id": "VID_abc123", "processingDetails": {"processingStatus": "succeeded"}}]
    google.thumbnail_status = 403
    record = _run(quick)
    assert record.status == yt.UPLOADED  # type: ignore[attr-defined]
    assert "verified channel" in str(record.thumbnail_note)  # type: ignore[attr-defined]


def test_a_picture_changed_after_approval_stops_the_upload(
    settings: Settings,
    quick: QuickUploadService,
    exported: ShortProject,
    named: None,
    google: Google,
) -> None:
    name = _picture(settings, exported.id)
    submit(quick, exported.id, answers(quick, exported.id, thumbnail=name))
    (thumbnail_folder(settings, exported.id) / name).write_bytes(_jpeg(colour="#ff0000"))
    with pytest.raises(UploadNotApprovedError, match="changed after approval"):
        _run(quick)
    assert google.count("POST", "/upload/youtube/v3/videos") == 0 and _sent(google) == []


def test_a_missing_picture_is_a_problem_before_approval(
    quick: QuickUploadService, exported: ShortProject
) -> None:
    choices = answers(quick, exported.id, thumbnail="design-ffffffffffff.jpg")
    plan = quick.plan(exported.id, choices, CHANNEL)
    assert any("thumbnail is gone" in p for p in plan.problems)
