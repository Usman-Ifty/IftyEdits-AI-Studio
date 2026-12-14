# IftyEdits AI Studio

Local-first AI studio that turns long-form video into YouTube Shorts. The app is called
**IftyClips** on screen.
Built for Apple Silicon (M1 Max). Development rules live in [CLAUDE.md](CLAUDE.md). The phased product plan is in
[docs/ROADMAP.md](docs/ROADMAP.md), status in [docs/PROGRESS.md](docs/PROGRESS.md) and
decisions in [docs/DECISIONS.md](docs/DECISIONS.md). How to use the app:
[docs/USER_GUIDE.md](docs/USER_GUIDE.md). How to run checks and tests:
[docs/TESTING.md](docs/TESTING.md).

**Status:** Phases 1A (import), 1B (media preparation and jobs) and 1C (transcription) are
implemented on local branches and awaiting review; see [docs/PROGRESS.md](docs/PROGRESS.md).
Videos are imported into a protected vault, prepared in a background worker (16 kHz audio,
720p proxy, thumbnail) and transcribed locally with faster-whisper into searchable,
timestamped transcripts that export to SRT, WebVTT, text and JSON. Phase 2 (clip
intelligence, implemented on `feat/phase-2-clip-intelligence`, awaiting review) analyses a
transcript with loudness and scene changes, proposes sentence-aligned clips and ranks them
with an explainable algorithmic score on the **Clips** page. Nothing is rendered yet.

## Requirements

- macOS on Apple Silicon (Linux works for development and CI)
- [uv](https://docs.astral.sh/uv/) (manages Python 3.12; system Python is not used)
- FFmpeg and ffprobe on `PATH` (Homebrew)
- FriBiDi (`brew install fribidi`), only for Hindi letters typed into captions
- Disk space for speech models (74 MB to 2.9 GB each, downloaded only on request)

## Setup

```bash
uv sync
cp .env.example .env
uv run iftyedits check
uv run iftyedits models download small   # optional now; also available in the UI
uv run iftyedits models download yunet   # 227 KB face model for face-aware cropping
```

## Running

Start the dashboard and a background worker together (binds to `127.0.0.1:8501`):

```bash
uv run iftyedits ui          # or double-click IftyClips.command in Finder
```

The port is checked first, and the worker starts only after the dashboard is healthy. If a healthy
dashboard already answers on the port, nothing is started: the command reports whether a worker is
active and how many jobs are waiting. `uv run iftyedits ui --start-worker` then starts a worker
only (never a second one), which begins processing the queued jobs.

Or run them separately, in two terminals:

```bash
uv run iftyedits worker
uv run streamlit run app/Home.py
```

`.streamlit/config.toml` binds Streamlit to `127.0.0.1` and disables usage statistics.

### One-command startup (no Terminal juggling)

From any directory, the scripts locate the project themselves and use the existing `uv`
environment. They never run `uv sync` unless `.venv` is missing (or you pass `--sync`).

```bash
./start.sh      # start in the background, wait until healthy, print the URL
./stop.sh       # stop the instance start.sh / the LaunchAgent started
./restart.sh    # stop, then start
```

- **First time:** do the Setup steps above once (`uv sync`, `cp .env.example .env`), then `./start.sh`.
- **Already running?** `start.sh` detects a healthy dashboard on the port and starts nothing.
  A port held by some other program is reported as an error and left alone.
- **Safe stop:** `stop.sh` signals only the process recorded in `data/run/studio.pid`, and only if
  its command line is `iftyedits ui`. It never kills anything just because it uses port 8501; a
  dashboard started elsewhere (e.g. `IftyClips.command`) is left running and reported.
- **Port:** `IFTYEDITS_PORT=8601 ./start.sh` (default 8501; always bound to `127.0.0.1`).
- **Logs:** `tail -f data/logs/studio.log` (plain `./start.sh`) or
  `scripts/launchagent.sh logs` (LaunchAgent).
- After pulling new dependencies: `./start.sh --sync`.

#### Start automatically at login (optional, macOS)

Nothing is installed until you run `install`:

```bash
scripts/launchagent.sh print       # preview the plist, changes nothing
scripts/launchagent.sh install     # write ~/Library/LaunchAgents/com.iftyedits.studio.plist and load it
scripts/launchagent.sh status      # installed / loaded / healthy?
scripts/launchagent.sh logs        # follow data/logs/studio.launchd.log
scripts/launchagent.sh unload      # stop it for this login only
scripts/launchagent.sh uninstall   # unload and delete the plist (disables auto start)
```

The agent runs as you, with absolute paths, starts at login and restarts only after a crash
(non-zero exit, at most every 30 s). While it is loaded, `./stop.sh` unloads it first so the app
does not come straight back. It is separate from the worker-only agent (`com.iftyedits.worker`) if
you use that one; run only one of the two, since `ui` starts its own worker.

#### Troubleshooting

- *"port 8501 is in use by something that is not the IftyEdits dashboard"*: find it with
  `lsof -nP -iTCP:8501 -sTCP:LISTEN`, close it yourself, or use another `IFTYEDITS_PORT`.
- *Exited during startup*: the last log lines are printed; the full log is `data/logs/studio.log`.
- *`uv` not found*: `brew install uv` (the scripts add `~/.local/bin` and Homebrew to `PATH`).
- *Stale state*: `data/run/studio.pid` is validated on every run and removed if stale.

### Remote access

`tailscale serve --bg 8501` gives the dashboard a private HTTPS address inside your Tailscale
network; Streamlit stays bound to `127.0.0.1`. The app has no login: never use Tailscale Funnel or
another public address. Steps are in [docs/USER_GUIDE.md](docs/USER_GUIDE.md).

### CLI

| Command | What it does |
|---|---|
| `iftyedits import PATH... [-r]` | Import files or folders now, in this process |
| `iftyedits enqueue PATH... [-r] [--process]` | Queue files or folders for the worker; `--process` also prepares media |
| `iftyedits worker [--once]` | Run queued jobs (imports, preparation, transcription, downloads, production) |
| `iftyedits fetch URL [--process]` | Queue a download of a YouTube link (only for videos you may use) |
| `iftyedits analytics [list\|add LINK\|refresh]` | Follow uploaded Shorts and fetch their numbers (read only) |
| `iftyedits produce SOURCE [--clips N] [--min-score S] [--captions P] [--layout auto\|split\|full\|crop] [--caption-language english\|spoken] [--force]` | Queue the whole link-to-Shorts pipeline for a link, video id or SHA-256 prefix |
| `iftyedits process VIDEO... \| --all [--stage S] [--force]` | Queue media preparation (audio, proxy, thumbnail) |
| `iftyedits models [list\|download NAME\|verify NAME]` | List, download or verify speech models |
| `iftyedits transcribe VIDEO... \| --all [--model M] [--language L] [--force]` | Queue transcription |
| `iftyedits transcript VIDEO [--format txt\|srt\|vtt\|json] [--save]` | Print or save the current transcript |
| `iftyedits analyze VIDEO... \| --all [--force]` | Queue clip analysis (suggested Shorts) |
| `iftyedits clips list\|show\|favorite\|reject\|clear VIDEO [REF]` | Review ranked clip suggestions |
| `iftyedits search QUERY [--video VIDEO] [--limit N]` | Search current transcripts |
| `iftyedits jobs [--limit N] [--active]` | List jobs |
| `iftyedits cancel JOB_ID...` | Cancel queued jobs or stop running ones |
| `iftyedits artifacts VIDEO [--verify]` | Show preparation stages and generated files |
| `iftyedits list [--limit N]` | List imported videos (default 100) |
| `iftyedits show VIDEO [--verify]` | Show one video; `--verify` re-hashes the vault copy |
| `iftyedits reconcile` | Record vault files that have no database row |
| `iftyedits check` | Verify ffprobe, ffmpeg, faster-whisper, models, database and workers |
| `iftyedits ui [--port N] [--address A] [--no-worker \| --start-worker]` | Start Streamlit plus a worker; binds to `127.0.0.1:8501` by default. With a dashboard already running, starts nothing unless `--start-worker` is given |

`VIDEO` is a video ID or a SHA-256 prefix of at least 6 characters.
`-r` / `--recursive` includes subfolders. Every entry that is not imported (symbolic link,
hidden file, other extension, subfolder without `-r`) is listed with its reason.

## Short editor

**Clips → Edit as a Short** opens an editor to trim a suggestion, frame it for 9:16, edit
captions, adjust look and sound, render a preview and export an H.264/AAC MP4 (1080x1920,
VideoToolbox when available, libx264 otherwise) to `data/exports/shorts/`. Captions are drawn
with Pillow because the installed FFmpeg has no text filters. Planned, not built:
transitions, multi-clip timelines, speaker tracking, side-by-side split screens. See D24, D25, D36,
D42 and D43 in
[docs/DECISIONS.md](docs/DECISIONS.md).

## One-click production (Phase 4)

Paste a YouTube link on **Import** (tick that you may use the video) and press **Produce
Shorts**, or run `iftyedits produce <link>`. One job downloads the video, prepares media,
transcribes, finds the best moments, frames them and exports each chosen clip as its
own 1080x1920 MP4 in `data/exports/shorts/<title>-v<id>/`. Each file is checked with ffprobe.
Re-running reuses finished stages and never overwrites an export. Needs a running worker
(`iftyedits ui` starts one). **My Shorts** lists the files; **Guides & Help** walks through it.
`--review` lists the picks without rendering; `--min-length` and `--max-length` bound clip
length. Weak clips are never added to reach the count. A video with a face camera in a corner
(gaming, reactions) shows that camera on top and the game below, filling the screen; `--layout
split`, `full` or `crop` forces a layout. Captions are translated into English on this computer
(`--caption-language spoken` keeps the words as said). Otherwise, when the picture is wide, the crop
follows faces if the face model is installed (it never identifies anyone), otherwise the busiest
part of the scene; a crop you set by hand always wins. Caption presets: Classic, Boxed, Highlight, Minimal, Impact, Studio, Clean,
Punchy, Cinematic, Mobile; optional colouring of key words.
Downloading does not grant rights: you are responsible for being allowed to use each video.

## How import works

1. The path is resolved and checked: a regular file with an allowed extension, outside `data/`.
2. ffprobe reads the source. Files without a video stream are rejected before any copy.
3. If stored content has the same size, the source is hashed. Identical content
   (any filename or extension) is recorded as another source of the existing video.
4. Otherwise the file is copied once into `data/staging/` while its SHA-256 is computed,
   checked for changes during the copy, made read-only and moved into
   `data/originals/<sha[:2]>/<sha><ext>`.
5. The vault copy is probed and the video, its streams and its source path are
   written to SQLite in one transaction.

The source file is only ever opened for reading. It is never modified, moved, deleted or linked.
If the database write fails, the vault copy is kept and `iftyedits reconcile` records it later.
Interrupted copies are removed from `data/staging/`; the worker requeues interrupted jobs.

The Streamlit pages only queue jobs. Copying, probing, FFmpeg work, model downloads and
transcription run in the worker process.

## How transcription works

1. The job checks that the video has an audio stream and that the model is downloaded
   (transcription never downloads anything).
2. It uses the 16 kHz mono WAV from media preparation, regenerating it from the original if
   it is missing or damaged, and checks the WAV header.
3. faster-whisper (CTranslate2, CPU, int8) transcribes it with voice-activity detection and
   word timestamps, reporting progress per segment; cancellation is checked between segments.
4. Timings are validated and normalised, then the transcript, its segments and words are
   stored in SQLite in one transaction, with an FTS5 search index. The same settings reuse the
   stored transcript; different settings add a version, and one version per video is current.

Details: decisions D15 to D18 in [docs/DECISIONS.md](docs/DECISIONS.md).

## Quality checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest                     # all tests (FFmpeg tests need ffmpeg installed)
uv run pytest -m "not ffmpeg and not slow"   # fast unit tests only
IFTYEDITS_RUN_MODEL_TESTS=1 uv run pytest -m model   # real speech model (needs `models download tiny`)
```

## Layout

```
src/iftyedits/
  config.py      settings (env vars and .env)
  cli.py         `iftyedits` command
  core/          domain models, protocols and errors (no I/O)
  storage/       SQLite (db.py, migrations/), video repository, originals vault
  adapters/      ffprobe, ffmpeg, faster-whisper, speech model store
  services/      ingest, media preparation, transcription, subtitle exports, clip analysis
  pipeline/      job queue and worker
  ui/            display formatting for Streamlit
app/             Streamlit dashboard (Home.py, views/)
tests/           unit/ and integration/
scripts/         developer utilities
data/            local data, git-ignored
  originals/     read-only vault
  staging/       in-progress copies
  derived/       generated audio, proxies, thumbnails
  exports/       saved transcript exports (finished Shorts in later phases)
  db/            SQLite database (including transcripts)
models/          speech models (faster-whisper/<name>/), git-ignored
```

## Configuration

See [.env.example](.env.example). Precedence: environment > `.env` > defaults.
Relative paths resolve against `IFTYEDITS_HOME`, or the current directory if unset.

| Variable | Default | Purpose |
|---|---|---|
| `IFTYEDITS_HOME` | current directory | Project root for `.env` and relative paths |
| `IFTYEDITS_DATA_DIR` | `./data` | Root of local data |
| `IFTYEDITS_MODELS_DIR` | `./models` | Model weights cache |
| `IFTYEDITS_TRANSLATION_MODEL` | `small` | Speech model for English captions; turbo models cannot translate |
| `IFTYEDITS_FACE_FRAMING` | `true` | Follow faces with the crop when the face model is installed |
| `IFTYEDITS_LOG_LEVEL` | `INFO` | Log level |
| `IFTYEDITS_FFPROBE_PATH` | `ffprobe` | ffprobe executable |
| `IFTYEDITS_PROBE_TIMEOUT_S` | `60` | ffprobe timeout per file |
| `IFTYEDITS_FFMPEG_PATH` | `ffmpeg` | ffmpeg executable |
| `IFTYEDITS_FFMPEG_TIMEOUT_S` | `86400` | Limit for one FFmpeg command |
| `IFTYEDITS_PROXY_ENCODER` | `auto` | `auto`, `h264_videotoolbox` or `libx264` |
| `IFTYEDITS_MIN_FREE_BYTES` | `2147483648` | Free space that must remain after an import |
| `IFTYEDITS_VIDEO_EXTENSIONS` | `.mp4,.m4v,.mov,.mkv,.webm,.avi,.mts,.m2ts,.mxf` | Accepted extensions |
| `IFTYEDITS_TRANSCRIPTION_MODEL` | `small` | Default speech model |
| `IFTYEDITS_TRANSCRIPTION_LANGUAGE` | `auto` | `auto` or a language code such as `en` |
| `IFTYEDITS_TRANSCRIPTION_COMPUTE_TYPE` | `int8` | `int8`, `int8_float32` or `float32` |
| `IFTYEDITS_TRANSCRIPTION_CPU_THREADS` | `0` | CPU threads (0 = faster-whisper default) |
| `IFTYEDITS_TRANSCRIPTION_BEAM_SIZE` | `5` | Beam size (1 to 10) |
| `IFTYEDITS_TRANSCRIPTION_VAD` | `true` | Skip silence with voice-activity detection |
| `IFTYEDITS_TRANSCRIPTION_WORD_TIMESTAMPS` | `true` | Store word timings |
| `IFTYEDITS_TRANSCRIPTION_TIMEOUT_S` | `172800` | Limit for one transcription job |
| `IFTYEDITS_CLIP_MIN_S` / `_TARGET_S` / `_MAX_S` | `15` / `40` / `60` | Preferred clip length in seconds (min <= target <= max) |
| `IFTYEDITS_CLIP_MAX_CANDIDATES` | `120` | Suggestions kept per video |
| `IFTYEDITS_CLIP_MAX_OVERLAP` | `0.5` | Largest overlap allowed between two suggestions (0 to 1) |
| `IFTYEDITS_CLIP_SCENE_THRESHOLD` | `0.3` | FFmpeg scene-change sensitivity |
| `IFTYEDITS_CLIP_USE_AUDIO` / `_USE_SCENES` | `true` | Use loudness and scene changes as evidence |
| `IFTYEDITS_URL_MAX_DURATION_S` | `0` | Longest link downloaded whole (0 = no limit) |
| `IFTYEDITS_HIGHLIGHTS_ABOVE_S` | `3600` | Above this length only the best parts of a link are downloaded |
| `IFTYEDITS_HIGHLIGHT_PARTS` / `_PART_S` | `16` / `150` | Fewest parts taken from a long video, and their length in seconds |
| `IFTYEDITS_HIGHLIGHT_PARTS_MAX` | `48` | Most parts taken (8 per hour of video up to this) |
| `IFTYEDITS_URL_MAX_STREAM_S` | `0` | Longest video accepted for best-parts download (0 = no limit) |
| `IFTYEDITS_TRASH_DIR` | `~/.Trash` | Where deleted videos and Shorts are moved |
| `IFTYEDITS_URL_DOWNLOAD_TIMEOUT_S` | `43200` | Safety stop for one download that hangs |
| `IFTYEDITS_URL_MAX_FILESIZE_MB` | `0` | Largest single download in MB (0 = no limit) |
| `IFTYEDITS_AI_PROVIDER` | `ollama` | `ollama`, `claude` or `hybrid` (Settings can override) |
| `ANTHROPIC_API_KEY` | empty | Claude API key; hidden, never stored in the database |
| `IFTYEDITS_CLAUDE_MODEL` | `claude-opus-5-5` | Claude model id |
| `IFTYEDITS_CHANNEL_PROFILE` | the IftyEdits Shorts description | What the channel is about, for AI picks and upload text |
| `IFTYEDITS_METADATA_LANGUAGE` | `English` | Language of AI-written upload text |
| `IFTYEDITS_ANTHROPIC_BASE_URL` | `https://api.anthropic.com` | Claude API address |
| `IFTYEDITS_CLAUDE_TIMEOUT_S` / `IFTYEDITS_AI_MAX_RETRIES` | `300` / `2` | Claude time limit and bounded retries |
| `IFTYEDITS_AI_MAX_OUTPUT_TOKENS` | `16000` | Largest reply requested per call, including the model's thinking |
| `IFTYEDITS_AI_MONTHLY_BUDGET_USD` / `_TOKEN_LIMIT` | `0` | Monthly Claude limits (0 = none) |
| `IFTYEDITS_AI_BUDGET_HARD` | `false` | Block Claude calls at the limit instead of only warning |
| `IFTYEDITS_CLAUDE_PRICE_INPUT_PER_MTOK` / `_OUTPUT_` | empty | USD per million tokens, needed for USD limits and cost estimates |
| `IFTYEDITS_LLM_MODEL` | empty | Model name for AI writing and review; empty turns AI off |
| `IFTYEDITS_LLM_BASE_URL` | `http://127.0.0.1:11434/v1` | OpenAI-compatible endpoint (default local Ollama) |
| `IFTYEDITS_LLM_API_KEY` | empty | Optional bearer key (needed for Gemini), never shown or logged |
| `IFTYEDITS_LLM_FALLBACK_MODELS` | empty | Comma-separated models asked in order when `IFTYEDITS_LLM_MODEL` is out of its daily limit, rate limited or busy |
| `IFTYEDITS_LLM_TIMEOUT_S` | `180` | Per-request time limit |
| `IFTYEDITS_LLM_MAX_TRANSCRIPT_CHARS` | `12000` | Transcript characters sent per request |
| `IFTYEDITS_IMAGE_API_KEY` | empty | Gemini key with billing, used only for paid thumbnail pictures; empty turns them off. Never shown or logged |
| `IFTYEDITS_IMAGE_MODEL` | `gemini-nano-banana-2.1` | Image model asked for paid thumbnails |
| `IFTYEDITS_IMAGE_BASE_URL` | `https://generativelanguage.googleapis.com/v1beta` | Image service address (https, or this computer) |
| `IFTYEDITS_IMAGE_TIMEOUT_S` | `180` | Time limit for one picture |

## Optional YouTube upload (Phase 7)

Connect a YouTube account in Settings (optional) and upload a Short as **Private, Unlisted or Public**:
one screen on the **Upload** page ending in one **Approve and upload** button, or the longer
Upload package checklist with a typed approval. Both show the exact details first. The Upload page
takes your own thumbnail or makes one (free design, or a paid Gemini picture) and sends it. The
studio never schedules, and Public is used only when you choose it. Manual export remains available. Setup, limits and security: [docs/YOUTUBE.md](docs/YOUTUBE.md).
Variables: `IFTYEDITS_YOUTUBE_CLIENT_SECRETS`, `IFTYEDITS_YOUTUBE_TOKEN_PATH`,
`IFTYEDITS_YOUTUBE_CHUNK_MB`, `IFTYEDITS_YOUTUBE_DAILY_UPLOAD_LIMIT`,
`IFTYEDITS_YOUTUBE_CHANNEL_ID` (the only channel uploads may go to; empty allows the signed-in one).

## Watching clips and scheduling

Gemini can watch an exported Short and write its upload text (`IFTYEDITS_VIDEO_API_KEY` and
`IFTYEDITS_VIDEO_MODELS` are optional; the Gemini writing key and models are used otherwise). The
**Schedule** page uploads several approved Shorts as private with a time at which YouTube makes
them public. Details are in [docs/USER_GUIDE.md](docs/USER_GUIDE.md).

## TikTok

**Upload → TikTok** prepares one Short for posting by hand: the video file, a caption built from the
title, description and hashtags, and a link to TikTok's upload page. The studio does not sign in to
TikTok or post there. Variable: `IFTYEDITS_TIKTOK_HANDLE` (your `@name`, shown on that view).

## Analytics (Phase 8) and What to Clip

Optional and read only. **Analytics → Reach** charts the channel's daily views, traffic sources,
viewers and search words, and judges from traffic sources whether YouTube is showing the videos.
**Best upload time** compares the early views of your own uploads and names no time without enough
videos. **What to Clip** ranks recent popular YouTube videos and creators for a topic; YouTube
offers no search-volume figures. The **Videos** tab (or `iftyedits analytics`) follows uploaded Shorts,
fetches views, likes and comments when you ask, adds watch time and retention if you grant the
extra Analytics permission (including where viewers came from), and compares editing choices
with their sample sizes. It never changes anything on YouTube or in ranking. Tested against a
local stub only. Setup:
[docs/YOUTUBE.md](docs/YOUTUBE.md). Variable for local testing: `IFTYEDITS_YOUTUBE_ANALYTICS_BASE`.

## Upload preparation (Phase 6)

Per-Short metadata, advisory content review, source rights tracking and a readiness checklist,
inside the Clip Editor. Optional AI uses a local model (Ollama), Claude (API key) or both (hybrid);
see [docs/AI_PROVIDERS.md](docs/AI_PROVIDERS.md). Nothing is uploaded. See [docs/PUBLISHING.md](docs/PUBLISHING.md).
