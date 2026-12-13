"""Build and verify the FFmpeg render of a Short.

One filter graph serves preview and export, so the crop, captions and polish match; only
the output size, quality and encoder settings differ. Captions are Pillow-drawn PNG frames
(see :mod:`iftyedits.adapters.caption_render`) read through the concat demuxer and laid
over the picture with ``overlay``, because the installed FFmpeg has no text filters.

Every value that reaches an FFmpeg argument is a number we computed or a path we built; no
user text is placed in a filter string. Caption text only ever goes into PNG pixels.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from iftyedits.adapters.caption_render import cue_states as _cue_states
from iftyedits.adapters.caption_render import render_cue
from iftyedits.adapters.ffmpeg import HARDWARE_H264, SOFTWARE_H264
from iftyedits.core.captions import CaptionCue
from iftyedits.core.errors import ExternalToolError, ShortRenderError
from iftyedits.core.protocols import MediaProber, MediaTranscoder
from iftyedits.core.shorts import (
    LAYOUT_CROP,
    LAYOUT_FULL,
    LAYOUT_SPLIT,
    OUTPUT_SIZES,
    QUALITY_CRF,
    Box,
    CaptionStyle,
    CropGeometry,
    ShortConfig,
    SplitFrame,
    compose_full,
    compose_split,
    compute_crop,
    crop_x_expression,
    visible_changes,
)

DURATION_TOLERANCE_S = 0.5
AV_DRIFT_TOLERANCE_S = 0.5
PREVIEW_CRF = 28
_BASE_BITRATE_1080 = {"high": 14_000_000, "balanced": 9_000_000, "small": 6_000_000}
BACKDROP_SHRINK = 4
"""The blurred backdrop is made at a quarter size, which is quick and looks the same."""
BACKDROP_BLUR = 8
BACKDROP_DIM = 0.15


def target_fps(source_fps: float | None) -> int:
    """Constant output frame rate: 60 for high-rate sources, otherwise 30."""
    return 60 if source_fps is not None and source_fps >= 50 else 30


# ---------------------------------------------------------------------- captions


@dataclass(frozen=True, slots=True)
class CaptionAssets:
    """The overlay image sequence for a render."""

    list_path: Path
    frames: int


def _concat_quote(path: Path) -> str:
    return "'" + str(path).replace("'", "'\\''") + "'"


def write_caption_assets(
    cues: Sequence[CaptionCue],
    style: CaptionStyle,
    frame: tuple[int, int],
    duration_s: float,
    work_dir: Path,
) -> CaptionAssets | None:
    """Draw every caption state and write the concat list covering the whole clip.

    Returns ``None`` when there is nothing to show. Gaps use a fully transparent frame.
    """
    if not style.enabled or not cues:
        return None
    work_dir.mkdir(parents=True, exist_ok=True)
    blank = work_dir / "blank.png"
    Image.new("RGBA", frame, (0, 0, 0, 0)).save(blank)
    timeline: list[tuple[float, Path]] = []  # (duration, file)
    cursor = 0.0
    count = 0
    for cue in cues:
        for start, end, active in _cue_states(cue, style):
            start = max(start, cursor)
            end = min(end, duration_s)
            if end - start < 0.02:
                continue
            if start - cursor > 0.001:
                timeline.append((start - cursor, blank))
            image, _ = render_cue(cue, style, frame, active_word=active)
            count += 1
            target = work_dir / f"cap_{count:04d}.png"
            image.save(target)
            timeline.append((end - start, target))
            cursor = end
    if not timeline:
        return None
    if duration_s - cursor > 0.001:
        timeline.append((duration_s - cursor, blank))
    lines = ["ffconcat version 1.0"]
    for length, path in timeline:
        lines.append(f"file {_concat_quote(path)}")
        lines.append(f"duration {length:.3f}")
    lines.append(f"file {_concat_quote(timeline[-1][1])}")  # the demuxer needs a final entry
    list_path = work_dir / "captions.ffconcat"
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return CaptionAssets(list_path, count)


# ---------------------------------------------------------------------- command


@dataclass(frozen=True, slots=True)
class EncodeChoice:
    """Encoder used for one render."""

    name: str
    hardware: bool


def pick_encoder(preference: str, hardware_verified: bool) -> EncodeChoice:
    """VideoToolbox only when verified by a test encode and not turned off; else libx264."""
    if preference != SOFTWARE_H264 and hardware_verified:
        return EncodeChoice(HARDWARE_H264, True)
    return EncodeChoice(SOFTWARE_H264, False)


def _crop_step(config: ShortConfig, crop: CropGeometry) -> str:
    """The crop filter: steady, or sliding along the automatic framing path."""
    if len(config.crop_path) > 1:
        x = crop_x_expression(crop, config.crop_path)
        return f"crop={crop.width}:{crop.height}:x='{x}':y={crop.y}"
    return f"crop={crop.width}:{crop.height}:{crop.x}:{crop.y}"


def _whole_picture_graph(
    picture: Box,
    out_w: int,
    out_h: int,
    fps: int,
    finish: Sequence[str],
    *,
    source: str = "0:v:0",
    tag: str = "",
    output: str = "base",
) -> str:
    """The blurred backdrop with the whole picture laid on it. ``tag`` keeps the inner labels
    apart when the graph is used beside another view."""
    graph = (
        f"[{source}]fps={fps},split=2[{tag}bg0][{tag}fg0];"
        f"{_backdrop(out_w, out_h, tag)};"
        f"[{tag}fg0]scale={picture.width}:{picture.height}:flags=lanczos,setsar=1[{tag}fg];"
    )
    place = f"[{tag}bg][{tag}fg]overlay={picture.x}:{picture.y}"
    return graph + ",".join([place, "setsar=1", *finish]) + f"[{output}]"


def _backdrop(out_w: int, out_h: int, tag: str = "") -> str:
    """``[bg0]`` filled over the screen, blurred and dimmed, as ``[bg]``."""
    small_w = out_w // BACKDROP_SHRINK // 2 * 2
    small_h = out_h // BACKDROP_SHRINK // 2 * 2
    return (
        f"[{tag}bg0]scale={small_w}:{small_h}:force_original_aspect_ratio=increase,"
        f"crop={small_w}:{small_h},gblur=sigma={BACKDROP_BLUR},"
        f"eq=brightness=-{BACKDROP_DIM},scale={out_w}:{out_h},setsar=1[{tag}bg]"
    )


def _split_graph(plan: SplitFrame, fps: int, finish: Sequence[str], source: str = "0:v:0") -> str:
    """The face camera panel stacked on the game panel, over a backdrop if room is left."""
    if plan.rest:
        graph = f"[{source}]fps={fps},split=3[cam0][game0][bg0];"
        graph += f"{_backdrop(plan.out_w, plan.out_h)};"
    else:
        graph = f"[{source}]fps={fps},split=2[cam0][game0];"
    for name, box, height in (
        ("cam", plan.cam_source, plan.cam_h),
        ("game", plan.game_source, plan.game_h),
    ):
        graph += (
            f"[{name}0]crop={box.width}:{box.height}:{box.x}:{box.y},"
            f"scale={plan.out_w}:{height}:flags=lanczos,setsar=1[{name}];"
        )
    if plan.rest:
        graph += "[bg][cam]overlay=0:0[top];"
        stack = f"[top][game]overlay=0:{plan.cam_h}"
    else:
        stack = "[cam][game]vstack"
    return graph + ",".join([stack, "setsar=1", *finish]) + "[base]"


def _base_graph(
    config: ShortConfig, crop: CropGeometry, fps: int, finish: Sequence[str], source: str
) -> str:
    """The usual view of the Short, as ``[base]``."""
    if config.layout == LAYOUT_SPLIT and config.facecam is not None:
        split = compose_split(
            crop.source_w,
            crop.source_h,
            config.facecam,
            crop.out_w,
            crop.out_h,
            reach=config.facecam_reach,
            side=config.side_cam,
        )
        return _split_graph(split, fps, finish, source)
    if config.layout == LAYOUT_FULL:
        picture = compose_full(crop.source_w, crop.source_h, crop.out_w, crop.out_h)
        return _whole_picture_graph(picture, crop.out_w, crop.out_h, fps, finish, source=source)
    steps = [
        f"fps={fps}",
        _crop_step(config, crop),
        f"scale={crop.out_w}:{crop.out_h}:flags=lanczos",
        "setsar=1",
        *finish,
    ]
    return f"[{source}]" + ",".join(steps) + "[base]"


def _during(spans: Sequence[tuple[float, float]]) -> str:
    """FFmpeg expression that is true inside any of the ``(from, to)`` spans."""
    return "+".join(f"gte(t,{first:.3f})*lt(t,{last:.3f})" for first, last in spans)


def _moved_window(
    crop: CropGeometry,
    moves: Sequence[tuple[float, float, float]],
    fps: int,
    finish: Sequence[str],
    source: str,
) -> str:
    """The window at the place chosen for each ``(from, to, position)``, as ``[moved]``."""
    windows = [
        (last, compute_crop(crop.source_w, crop.source_h, position)) for _, last, position in moves
    ]
    x = str(windows[-1][1].x)
    for last, window in reversed(windows[:-1]):
        x = f"if(lt(t,{last:.3f}),{window.x},{x})"
    first = windows[0][1]
    steps = [
        f"fps={fps}",
        f"crop={first.width}:{first.height}:x='{x}':y={first.y}",
        f"scale={crop.out_w}:{crop.out_h}:flags=lanczos",
        "setsar=1",
        *finish,
    ]
    return f"[{source}]" + ",".join(steps) + "[moved]"


def _picture_graph(
    config: ShortConfig, crop: CropGeometry, fps: int, finish: Sequence[str]
) -> tuple[str, str]:
    """The picture of the whole clip and the label it ends in.

    Without view changes this is the usual view. Each kind of change is one more copy of the
    source, laid over the usual view only during its stretches.
    """
    changes = visible_changes(config)
    moves = [(a, b, c.position) for a, b, c in changes if c.layout == LAYOUT_CROP]
    whole = [(a, b) for a, b, c in changes if c.layout == LAYOUT_FULL]
    if config.layout == LAYOUT_FULL:
        whole = []  # that is the usual view already
    if not moves and not whole:
        return _base_graph(config, crop, fps, finish, "0:v:0"), "base"
    copies = 1 + bool(moves) + bool(whole)
    names = [f"src{index}" for index in range(copies)]
    parts = [
        f"[0:v:0]split={copies}" + "".join(f"[{name}]" for name in names),
        _base_graph(config, crop, fps, finish, names[0]),
    ]
    layers: list[tuple[str, str]] = []
    spare = iter(names[1:])
    if moves:
        parts.append(_moved_window(crop, moves, fps, finish, next(spare)))
        layers.append(("moved", _during([(a, b) for a, b, _ in moves])))
    if whole:
        picture = compose_full(crop.source_w, crop.source_h, crop.out_w, crop.out_h)
        parts.append(
            _whole_picture_graph(
                picture,
                crop.out_w,
                crop.out_h,
                fps,
                finish,
                source=next(spare),
                tag="w",
                output="whole",
            )
        )
        layers.append(("whole", _during(whole)))
    last = "base"
    for index, (layer, when) in enumerate(layers):
        parts.append(f"[{last}][{layer}]overlay=0:0:enable='{when}'[mix{index}]")
        last = f"mix{index}"
    return ";".join(parts), last


def _video_chain(
    config: ShortConfig, crop: CropGeometry, fps: int, has_captions: bool, duration_s: float
) -> str:
    polish = config.polish
    finish: list[str] = []
    if polish.has_color_change:
        finish.append(
            f"eq=brightness={polish.brightness:.3f}:contrast={polish.contrast:.3f}"
            f":saturation={polish.saturation:.3f}"
        )
    graph, last = _picture_graph(config, crop, fps, finish)
    if has_captions:
        graph += f";[{last}][1:v]overlay=0:0:eof_action=pass:format=auto[lay]"
        last = "lay"
    tail: list[str] = []
    if polish.fade_in_s > 0:
        tail.append(f"fade=t=in:st=0:d={polish.fade_in_s:.3f}")
    if polish.fade_out_s > 0:
        start = max(0.0, duration_s - polish.fade_out_s)
        tail.append(f"fade=t=out:st={start:.3f}:d={polish.fade_out_s:.3f}")
    tail.append("format=yuv420p")
    return f"{graph};[{last}]{','.join(tail)}[v]"


def _audio_chain(config: ShortConfig, duration_s: float, limiter: bool) -> str:
    audio = config.audio
    steps: list[str] = []
    if audio.normalize:
        steps += ["loudnorm=I=-16:TP=-1.5:LRA=11", "aresample=48000"]
    if audio.volume_percent != 100:
        steps.append(f"volume={audio.volume_percent / 100:.3f}")
        if audio.volume_percent > 100 and limiter:
            steps.append("alimiter=limit=0.95")
    if audio.fade_in_s > 0:
        steps.append(f"afade=t=in:st=0:d={audio.fade_in_s:.3f}")
    if audio.fade_out_s > 0:
        start = max(0.0, duration_s - audio.fade_out_s)
        steps.append(f"afade=t=out:st={start:.3f}:d={audio.fade_out_s:.3f}")
    steps.append("aresample=48000")
    return "[0:a:0]" + ",".join(steps) + "[a]"


def join_args(parts: Sequence[Path], listing: Path, output: Path, *, audio: bool) -> list[str]:
    """FFmpeg arguments that play finished parts one after another. The picture is copied as
    it is; the sound is encoded again so that the joins stay clean."""
    lines = "".join(f"file {_concat_quote(part)}\n" for part in parts)
    listing.write_text(lines, encoding="utf-8")
    args = ["-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c:v", "copy"]
    args += ["-c:a", "aac", "-b:a", "160k", "-ar", "48000"] if audio else ["-an"]
    return [*args, "-movflags", "+faststart", "-f", "mp4", str(output)]


def build_args(
    config: ShortConfig,
    *,
    source: Path,
    output: Path,
    crop: CropGeometry,
    source_fps: float | None,
    has_audio: bool,
    captions: CaptionAssets | None,
    encoder: EncodeChoice,
    preview: bool,
    limiter: bool = True,
) -> list[str]:
    """FFmpeg arguments (without the binary) that render ``config`` to ``output``."""
    duration = config.duration_s
    fps = target_fps(source_fps)
    graph = _video_chain(config, crop, fps, captions is not None, duration)
    keep_audio = has_audio and config.audio.keep
    if keep_audio:
        graph += ";" + _audio_chain(config, duration, limiter)
    args = ["-y", "-ss", f"{config.start_s:.3f}", "-t", f"{duration:.3f}", "-i", str(source)]
    if captions is not None:
        args += ["-f", "concat", "-safe", "0", "-i", str(captions.list_path)]
    args += ["-filter_complex", graph, "-map", "[v]"]
    if keep_audio:
        args += ["-map", "[a]"]
    else:
        args += ["-an"]
    quality = config.output.quality
    pixels = crop.out_w * crop.out_h / float(OUTPUT_SIZES["1080p"][0] * OUTPUT_SIZES["1080p"][1])
    if encoder.hardware:
        rate = _BASE_BITRATE_1080[quality] * pixels * (0.35 if preview else 1.0)
        args += ["-c:v", encoder.name, "-b:v", str(int(rate)), "-profile:v", "high"]
    else:
        crf = PREVIEW_CRF if preview else QUALITY_CRF[quality]
        preset = "veryfast" if preview else "medium"
        args += ["-c:v", encoder.name, "-preset", preset, "-crf", str(crf), "-profile:v", "high"]
    args += ["-pix_fmt", "yuv420p", "-r", str(fps), "-g", str(fps * 2)]
    if keep_audio:
        args += ["-c:a", "aac", "-b:a", "128k" if preview else "192k", "-ar", "48000", "-ac", "2"]
    args += ["-movflags", "+faststart", "-map_metadata", "-1", "-f", "mp4", str(output)]
    return args


# ---------------------------------------------------------------------- verification


@dataclass(frozen=True, slots=True)
class VerifiedOutput:
    """Facts read back from a finished file."""

    width: int
    height: int
    duration_s: float
    size_bytes: int
    has_audio: bool
    video_codec: str


def verify_output(
    path: Path,
    *,
    expect_size: tuple[int, int],
    expect_duration_s: float,
    expect_audio: bool,
    prober: MediaProber,
    ffmpeg: MediaTranscoder,
) -> VerifiedOutput:
    """Probe and fully decode ``path``; raise :class:`ShortRenderError` on any mismatch."""
    if not path.is_file() or path.stat().st_size <= 0:
        raise ShortRenderError("The export is missing or empty")
    try:
        info = prober.probe(path)
    except ExternalToolError as exc:
        raise ShortRenderError(f"The export could not be read back: {exc}") from exc
    video = info.primary_video
    if video is None:
        raise ShortRenderError("The export has no video stream")
    if video.codec_name != "h264":
        raise ShortRenderError(f"The export is {video.codec_name}, expected h264")
    if video.pix_fmt != "yuv420p":
        raise ShortRenderError(f"The export pixel format is {video.pix_fmt}, expected yuv420p")
    size = video.display_size
    if size != expect_size:
        raise ShortRenderError(f"The export is {size}, expected {expect_size}")
    duration = info.duration_s or video.duration_s
    if duration is None or abs(duration - expect_duration_s) > DURATION_TOLERANCE_S:
        raise ShortRenderError(
            f"The export lasts {duration}s, expected about {expect_duration_s:.2f}s"
        )
    audio = info.audio_streams
    if expect_audio and not audio:
        raise ShortRenderError("The export lost its audio track")
    if not expect_audio and audio:
        raise ShortRenderError("The export has audio but none was expected")
    if audio and audio[0].codec_name != "aac":
        raise ShortRenderError(f"The export audio is {audio[0].codec_name}, expected aac")
    a_len = audio[0].duration_s if audio else None
    v_len = video.duration_s
    if a_len is not None and v_len is not None and abs(a_len - v_len) > AV_DRIFT_TOLERANCE_S:
        raise ShortRenderError("Audio and video lengths differ; they may be out of sync")
    try:
        ffmpeg.run(["-xerror", "-i", str(path), "-f", "null", "-"], timeout_s=600)
    except ExternalToolError as exc:
        raise ShortRenderError(f"The export failed a full decode: {exc}") from exc
    return VerifiedOutput(
        width=size[0],
        height=size[1],
        duration_s=float(duration),
        size_bytes=path.stat().st_size,
        has_audio=bool(audio),
        video_codec="h264",
    )


# ---------------------------------------------------------------------- stills


def extract_frame(ffmpeg: MediaTranscoder, source: Path, at_s: float, output: Path) -> Path:
    """Save one source frame (rotation applied) as PNG."""
    ffmpeg.run(
        ["-y", "-ss", f"{max(0.0, at_s):.3f}", "-i", str(source), "-frames:v", "1", str(output)],
        timeout_s=120,
    )
    if not output.is_file():
        raise ShortRenderError("Could not read a picture from the video at that time")
    return output


def crop_guide(frame: Image.Image, crop: CropGeometry) -> Image.Image:
    """The source frame with the vertical window outlined and the outside dimmed."""
    base = frame.convert("RGBA")
    sx = base.width / crop.source_w
    sy = base.height / crop.source_h
    box = (
        round(crop.x * sx),
        round(crop.y * sy),
        round((crop.x + crop.width) * sx),
        round((crop.y + crop.height) * sy),
    )
    shade = Image.new("RGBA", base.size, (0, 0, 0, 150))
    ImageDraw.Draw(shade).rectangle(box, fill=(0, 0, 0, 0))
    out = Image.alpha_composite(base, shade)
    ImageDraw.Draw(out).rectangle(box, outline=(255, 212, 0, 255), width=max(2, base.width // 240))
    return out.convert("RGB")


def split_guide(frame: Image.Image, plan: SplitFrame, source_w: int) -> Image.Image:
    """The source frame with both windows of the split layout outlined.

    Yellow is the face camera (top of the Short), blue the game picture (bottom).
    """
    out = frame.convert("RGB")
    scale = out.width / source_w
    draw = ImageDraw.Draw(out)
    for box, colour in ((plan.cam_source, (255, 212, 0)), (plan.game_source, (0, 229, 255))):
        draw.rectangle(
            (
                round(box.x * scale),
                round(box.y * scale),
                round((box.x + box.width) * scale) - 1,
                round((box.y + box.height) * scale) - 1,
            ),
            outline=colour,
            width=max(2, out.width // 240),
        )
    return out


def _part(source: Image.Image, box: Box, size: tuple[int, int]) -> Image.Image:
    cut = source.crop((box.x, box.y, box.x + box.width, box.y + box.height))
    return cut.resize(size, Image.Resampling.LANCZOS)


def _split_still(frame: Image.Image, plan: SplitFrame) -> Image.Image:
    """The preview twin of :func:`_split_graph`."""
    source = frame.convert("RGB")
    if plan.rest:
        screen = _backdrop_still(source, plan.out_w, plan.out_h)
    else:
        screen = Image.new("RGB", (plan.out_w, plan.out_h))
    screen.paste(_part(source, plan.cam_source, (plan.out_w, plan.cam_h)), (0, 0))
    screen.paste(_part(source, plan.game_source, (plan.out_w, plan.game_h)), (0, plan.cam_h))
    return screen


def _backdrop_still(source: Image.Image, out_w: int, out_h: int) -> Image.Image:
    """The preview twin of :func:`_backdrop`."""
    small = (out_w // BACKDROP_SHRINK, out_h // BACKDROP_SHRINK)
    cover = max(small[0] / source.width, small[1] / source.height)
    filled = source.resize(
        (max(small[0], round(source.width * cover)), max(small[1], round(source.height * cover))),
        Image.Resampling.BILINEAR,
    )
    left, top = (filled.width - small[0]) // 2, (filled.height - small[1]) // 2
    backdrop = filled.crop((left, top, left + small[0], top + small[1]))
    backdrop = backdrop.filter(ImageFilter.GaussianBlur(BACKDROP_BLUR))
    backdrop = ImageEnhance.Brightness(backdrop).enhance(1.0 - BACKDROP_DIM)
    return backdrop.resize((out_w, out_h), Image.Resampling.BILINEAR)


def _whole_picture_still(frame: Image.Image, picture: Box, out_w: int, out_h: int) -> Image.Image:
    """The preview twin of :func:`_whole_picture_graph`."""
    source = frame.convert("RGB")
    screen = _backdrop_still(source, out_w, out_h)
    screen.paste(
        source.resize((picture.width, picture.height), Image.Resampling.LANCZOS),
        (picture.x, picture.y),
    )
    return screen


def framed_still(
    frame: Image.Image,
    crop: CropGeometry,
    cue: CaptionCue | None,
    style: CaptionStyle,
    *,
    out_height: int = 960,
    active_word: int | None = None,
    layout: str = "crop",
    facecam: tuple[float, float, float, float] | None = None,
    reach: tuple[float, float, float, float] | None = None,
    side: tuple[float, float, float, float] | None = None,
) -> Image.Image:
    """What the Short looks like at this frame: framed, scaled, with the caption drawn on."""
    out_w = round(out_height * 9 / 16)
    out_w -= out_w % 2
    if layout == LAYOUT_SPLIT and facecam is not None:
        split = compose_split(
            frame.width, frame.height, facecam, out_w, out_height, reach=reach, side=side
        )
        picture = _split_still(frame, split)
    elif layout == LAYOUT_FULL:
        placed = compose_full(frame.width, frame.height, out_w, out_height)
        picture = _whole_picture_still(frame, placed, out_w, out_height)
    else:
        sx = frame.width / crop.source_w
        sy = frame.height / crop.source_h
        box = (
            round(crop.x * sx),
            round(crop.y * sy),
            round((crop.x + crop.width) * sx),
            round((crop.y + crop.height) * sy),
        )
        picture = (
            frame.convert("RGB").crop(box).resize((out_w, out_height), Image.Resampling.LANCZOS)
        )
    if cue is not None and style.enabled:
        overlay, _ = render_cue(cue, style, (out_w, out_height), active_word=active_word)
        picture = Image.alpha_composite(picture.convert("RGBA"), overlay).convert("RGB")
    return picture


def expected_size(crop: CropGeometry) -> tuple[int, int]:
    """Output size the geometry produces."""
    return crop.out_w, crop.out_h


def is_close(a: float, b: float, tol: float) -> bool:
    """Absolute-difference comparison that treats NaN as not close."""
    return math.isfinite(a) and math.isfinite(b) and abs(a - b) <= tol
