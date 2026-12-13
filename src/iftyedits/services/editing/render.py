"""Render a vertical clip from an original via FFmpeg.

Applied through the real FFmpeg graph: exact trim, pause (silence) removal driven by word
timestamps, focus-weighted 9:16 crop, word-highlight captions, loudness normalisation, fades.
Dynamic face-following pan or a stacked two-person layout comes from a ``CameraPlan``
(tracking.py); ``focus_x`` remains the static fallback. Zoom shots / jump-cut zoom changes
(zoom.py). Optional background music is mixed under the voice with sidechain ducking.

"""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from iftyedits.adapters.ffmpeg import probe, run_ffmpeg
from iftyedits.config import Settings
from iftyedits.core.transcript import Word, split_sentences
from iftyedits.services.editing.captions import CaptionStyle, plan_frames, write_track
from iftyedits.services.editing.timeline import keep_segments, remap, total_duration
from iftyedits.services.editing.tracking import CameraPlan
from iftyedits.services.editing.zoom import pan_expression, zoom_expression, zoom_shots
from iftyedits.storage.originals import assert_safe_output_path


@dataclass(frozen=True, slots=True)
class Preset:
    """Parameters that the renderer really applies."""

    name: str
    target_lufs: float = -14.0
    fade_seconds: float = 0.0
    focus_x: float = 0.5
    width: int = 1080
    height: int = 1920
    captions: bool = False
    remove_silence: bool = False
    face_aware: bool = False
    two_person: bool = False
    zoom: bool = False
    caption_style: CaptionStyle = field(default_factory=CaptionStyle)


PRESETS: dict[str, Preset] = {
    p.name: p
    for p in (
        Preset("default"),
        Preset("podcast", target_lufs=-16.0, fade_seconds=0.15, captions=True, remove_silence=True,
               face_aware=True, two_person=True, zoom=True),
        Preset("interview", target_lufs=-16.0, fade_seconds=0.1, captions=True, face_aware=True,
               two_person=True),
        Preset("gaming", target_lufs=-14.0, captions=True, zoom=True,
               caption_style=CaptionStyle(font_size=96, highlight=(0, 255, 140))),
        Preset("streamer", target_lufs=-14.0, focus_x=0.65, captions=True, face_aware=True,
               zoom=True,
               caption_style=CaptionStyle(max_words=2, highlight=(255, 80, 160))),
        Preset("motivational", target_lufs=-12.0, fade_seconds=0.3, captions=True,
               remove_silence=True, face_aware=True, zoom=True,
               caption_style=CaptionStyle(font_size=100, max_words=2)),
    )
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class RenderOutput:
    """Result of a render: the file and the caption spans placed on its timeline."""

    path: Path
    duration: float
    caption_spans: list[tuple[float, float]]


def _crop_scale(preset: Preset, pan: str | None = None) -> str:
    ratio = f"{preset.width}/{preset.height}"
    x = f"clip(({pan})-ow/2,0,iw-ow)" if pan else f"(iw-ow)*{preset.focus_x}"
    crop = f"crop=w='min(iw,ih*{ratio})':h='min(ih,iw/({ratio}))':x='{x}':y='(ih-oh)/2'"
    return f"{crop},scale={preset.width}:{preset.height},setsar=1"


def _fades(preset: Preset, duration: float) -> tuple[str, str]:
    if preset.fade_seconds <= 0:
        return "", ""
    f = min(preset.fade_seconds, duration / 4)
    out = duration - f
    video = f",fade=t=in:st=0:d={f},fade=t=out:st={out:.3f}:d={f}"
    audio = f",afade=t=in:st=0:d={f},afade=t=out:st={out:.3f}:d={f}"
    return video, audio


def build_filters(preset: Preset, duration: float) -> tuple[str, str]:
    """Return (video filter, audio filter) for a preset and clip duration."""
    v_fade, a_fade = _fades(preset, duration)
    audio = f"loudnorm=I={preset.target_lufs}:TP=-1.5:LRA=11{a_fade}"
    return _crop_scale(preset) + v_fade, audio


def render_edit(
    source: Path,
    start: float,
    end: float,
    output: Path,
    preset: Preset,
    settings: Settings,
    words: Sequence[Word] = (),
    focus_x: float | None = None,
    music: Path | None = None,
    camera: CameraPlan | None = None,
) -> RenderOutput:
    """Render ``source[start:end]`` with every feature the preset enables."""
    if end <= start:
        raise ValueError("end must be after start")
    if focus_x is not None:
        preset = replace(preset, focus_x=min(1.0, max(0.0, focus_x)))
    safe = assert_safe_output_path(
        output, originals_root=settings.originals_dir, allowed_roots=settings.output_roots
    )
    safe.parent.mkdir(parents=True, exist_ok=True)
    has_audio = probe(source).has_audio
    in_clip = [w for w in words if w.end > start and w.start < end]
    segments = keep_segments(in_clip, start, end) if preset.remove_silence else [(start, end)]
    rel = [(a - start, b - start) for a, b in segments]
    duration = total_duration(rel)

    spans: list[tuple[float, float]] = []
    with tempfile.TemporaryDirectory(dir=settings.derived_dir) as tmp:
        inputs = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(source)]
        music_index = 2 if (preset.captions and in_clip) else 1
        graph: list[str] = []
        for i, (a, b) in enumerate(rel):
            graph.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
            if has_audio:
                graph.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
        pads = "".join(f"[v{i}][a{i}]" if has_audio else f"[v{i}]" for i in range(len(rel)))
        outs = "[vc][ac]" if has_audio else "[vc]"
        graph.append(f"{pads}concat=n={len(rel)}:v=1:a={int(has_audio)}{outs}")
        local_words = [
            replace(
                w,
                start=max(remap(w.start, segments), 0.0),
                end=min(remap(w.end, segments), duration),
            )
            for w in in_clip
        ]
        stack = camera is not None and camera.layout == "stack" and camera.stack_centres
        if stack and camera and camera.stack_centres:
            half = preset.height // 2
            graph.append("[vc]split[sa][sb]")
            for tag, cx in zip("ab", camera.stack_centres, strict=True):
                graph.append(
                    f"[s{tag}]crop=w='min(iw,ih*{preset.width}/{half})':h=ih"
                    f":x='clip({cx:.1f}-ow/2,0,iw-ow)':y=0,"
                    f"scale={preset.width}:{half},setsar=1[t{tag}]"
                )
            graph.append("[ta][tb]vstack[vb]")
        else:
            pan = None
            if camera is not None and camera.keyframes:
                frames: list[tuple[float, float]] = []
                for t, cx in camera.keyframes:
                    mapped = remap(t, segments)
                    if not frames or mapped > frames[-1][0] + 1e-3:
                        frames.append((mapped, cx))
                pan = pan_expression(frames)
            graph.append(f"[vc]{_crop_scale(preset, pan)}[vs]")
            if preset.zoom:
                shots = zoom_shots(
                    [b - a for a, b in rel], [s.end for s in split_sentences(local_words)]
                )
                z = zoom_expression(shots)
                graph.append(
                    f"[vs]scale=w='trunc({preset.width}*({z})/2)*2':"
                    f"h='trunc({preset.height}*({z})/2)*2':eval=frame,"
                    f"crop={preset.width}:{preset.height}[vb]"
                )
            else:
                graph.append("[vs]null[vb]")

        if preset.captions and in_clip:
            caption_frames = plan_frames(local_words, duration, preset.caption_style)
            spans = [(f.start, f.end) for f in caption_frames if f.chunk]
            listing = write_track(
                caption_frames,
                (preset.width, preset.height),
                preset.caption_style,
                Path(tmp) / "cap",
            )
            inputs += ["-f", "concat", "-safe", "0", "-i", str(listing)]
            graph.append("[1:v]fps=30,format=rgba[cap]")
            graph.append("[vb][cap]overlay=0:0:eof_action=pass:format=auto[vo]")
        else:
            graph.append("[vb]null[vo]")

        v_fade, a_fade = _fades(preset, duration)
        graph.append(f"[vo]null{v_fade}[vout]" if v_fade else "[vo]null[vout]")
        maps = ["-map", "[vout]"]
        if has_audio:
            voice = "[ac]"
            if music is not None:
                inputs += ["-stream_loop", "-1", "-i", str(music)]
                graph.append(f"{voice}asplit[vox][side]")
                graph.append(f"[{music_index}:a]volume=0.35,aresample=48000[bed]")
                graph.append("[bed][side]sidechaincompress=threshold=0.03:ratio=10:attack=20"
                             ":release=400[ducked]")  # fmt: skip
                graph.append("[vox]aresample=48000[voxr]")
                graph.append("[voxr][ducked]amix=inputs=2:duration=first:normalize=0[mix]")
                voice = "[mix]"
            graph.append(f"{voice}loudnorm=I={preset.target_lufs}:TP=-1.5:LRA=11{a_fade}[aout]")
            maps += ["-map", "[aout]", "-c:a", "aac"]
        run_ffmpeg(
            ["-y", *inputs, "-filter_complex", ";".join(graph), *maps, "-t", f"{duration:.3f}",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(safe)]
        )  # fmt: skip
    return RenderOutput(safe, duration, spans)


def render_clip(
    source: Path, start: float, end: float, output: Path, preset: Preset, settings: Settings
) -> Path:
    """Render without transcript data (no captions or pause removal); returns the output path."""
    return render_edit(source, start, end, output, preset, settings).path
