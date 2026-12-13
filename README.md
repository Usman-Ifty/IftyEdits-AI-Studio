# IftyEdits AI Studio

Local-first AI studio that turns long-form video into YouTube Shorts.
Built for Apple Silicon (M1 Max). Development rules live in [CLAUDE.md](CLAUDE.md).

## Requirements

- macOS on Apple Silicon
- [uv](https://docs.astral.sh/uv/) (manages Python 3.12; system Python is not used)
- FFmpeg and ffprobe on `PATH` (Homebrew)

## Setup

```bash
uv sync
cp .env.example .env
uv run python scripts/check_env.py
```

## Quality checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

## Layout

```
src/iftyedits/   application package
  core/          domain models and errors (no I/O)
  storage/       SQLite and file storage, original-media vault
  adapters/      FFmpeg, YouTube, LLM wrappers
  services/      one module per pipeline stage
  pipeline/      job runner
app/             Streamlit dashboard
tests/           unit/ and integration/
scripts/         developer utilities
data/            local data, git-ignored
  originals/     read-only imported copies
  derived/       generated audio, proxies, clips
  exports/       finished Shorts
  db/            SQLite database
models/          model weights, git-ignored
```

## Original media protection

Imported videos are copied into `data/originals/` as independent, read-only files
named by their SHA-256 hash. The source file is never modified, moved or linked.
All generated files go to `data/derived/` or `data/exports/`.

## Configuration

See [.env.example](.env.example).

| Variable | Default | Purpose |
|---|---|---|
| `IFTYEDITS_DATA_DIR` | `./data` | Root of local data |
| `IFTYEDITS_MODELS_DIR` | `./models` | Model weights cache |
| `IFTYEDITS_LOG_LEVEL` | `INFO` | Log level |

## Phase 8: clipping intelligence (see `PHASE8_PROGRESS.md` for evidence and open items)

Run locally (Python 3.12 via uv):

```bash
uv sync
uv run streamlit run app/Home.py --server.address 127.0.0.1
uv run python scripts/benchmark.py        # compare configurations from your stored judgements
```

Dashboard flow: upload -> analyse in a background job with live progress and a **Cancel**
button -> review scores and explanations -> edit boundaries -> accept / reject / rate -> choose a
preset and render -> read the quality report -> optionally record benchmark references ->
export accepted clips to `data/exports/`. Nothing is uploaded or published; export needs manual
acceptance. A cancelled analysis keeps the vault import and any finished transcript; running it
again resumes from them (a transcription cancelled mid-way restarts that one stage).

### What the renderer does (all in one FFmpeg graph)
- Trim, 9:16 crop, loudness normalisation, fades, Pillow word-highlight captions (overlay; no
  libass needed), pause removal driven by word timestamps, optional music with sidechain ducking.
- **Dynamic face following** (`face_aware` presets): OpenCV Haar faces are sampled every 0.25 s,
  associated into per-person tracks, and the crop pans smoothly (speed-limited, dead-zone).
- **Active speaker**: when several faces are visible and the transcript says someone is
  talking, the camera follows the face whose mouth region moves most. Weak evidence keeps the
  current subject; switching needs ~1.2 s of consistent evidence. Optional diarization labels
  act as a prior. This is a motion heuristic, not a trained audio-visual model.
- **Two-person layout** (`podcast`, `interview`): when two faces stay on screen, a stacked
  top/bottom layout is rendered (left person on top); otherwise a single panning shot.
- **Zoom / jump cuts** (`zoom` presets): alternating punch-in levels (x1.08) at pause cuts, and
  at sentence ends inside long shots, with a slow push-in; never cut mid-sentence.
- Presets: default, podcast, interview, gaming, streamer, motivational.

### Models, tokens and licences
| Feature | Requirement |
|---|---|
| Transcription | `faster-whisper` (installed). Weights download from huggingface.co on first use into `IFTYEDITS_MODELS_DIR`. |
| Face detection | OpenCV Haar cascade (bundled with `opencv-python-headless` 4.x). OpenCV 5 removed it, so the dependency is pinned `<5`. Frontal faces only. |
| Speaker diarization (optional) | `uv add pyannote.audio` (PyTorch), a Hugging Face token in `IFTYEDITS_HF_TOKEN`, and accepting the conditions of `pyannote/speaker-diarization-3.1` and `pyannote/segmentation-3.0` on Hugging Face. Never required: without it the pipeline continues unlabelled and says so. Not installed or run in the development sandbox. |
| LLM analysis (optional) | None needed. No Anthropic API key is used or required. |

Audio-visual sync options considered: SyncNet / TalkNet / Light-ASD (PyTorch models with separate
weights, heavier than needed here) and MediaPipe lip landmarks (extra dependency and model
assets). None were installed or benchmarked; the dependency-free mouth-motion heuristic was
implemented instead, with hold-on-uncertainty as the fallback.

### Benchmark (your data only)
Stored per candidate: accept/reject, 1-5 rating, corrected reference start/end, reference caption
text, framing rating; stored per run: analysis seconds and render seconds. Reports show
precision@k over judged clips, mean rating, boundary error against the *original automatic*
boundaries, caption text WER, mean framing rating and timings, with `n/a` where you have entered
nothing. Scores are estimated editorial quality, never a prediction of views, and no comparison
with any commercial tool has been run.

### Config
`IFTYEDITS_HF_TOKEN` (optional, diarization only; never logged) is read by `Settings`. It is
documented here rather than in `.env.example`, which was left untouched on request.

### Not implemented
Per-frame (non-linear) zoom targeting of faces, three-or-more-person layouts, trained
audio-visual speaker detection, cancelling a render mid-FFmpeg, and benchmark views of several
videos at once.
