# Decisions

Major technology and architecture choices. Newest last. Each entry: context, decision,
consequences. Do not rewrite past entries; add a new one that supersedes them.

## D1 — Python 3.12 managed by uv (2026-11-18)

**Context:** System Python is 3.9.6 from Xcode and must not be changed.
**Decision:** uv-managed CPython 3.12 in a project `.venv`; `uv.lock` committed.
**Consequences:** Reproducible installs (`uv sync --locked`), no system changes.

## D2 — Modular monolith with inward dependencies (2026-11-18)

**Context:** Eleven pipeline stages, one developer machine.
**Decision:** One package with `core` (no I/O), `storage`, `adapters`, `services`,
`pipeline`, `ui`; Streamlit in `app/` stays thin.
**Consequences:** Stages are testable in isolation; FastAPI can reuse services later.

## D3 — Content-addressed, read-only originals vault (2026-11-18)

**Context:** Source media must never be modified, moved, deleted or linked.
**Decision:** Independent byte copies named by SHA-256 under `data/originals/<sha[:2]>/`,
mode `0444`, written via `data/staging/` and moved in under a lock; no hard links;
`chflags uchg` not used by default.
**Consequences:** Dedupe by content, no partial files in the vault, originals survive DB loss.

## D4 — Single-pass copy and hash (2026-11-18)

**Context:** Hash-then-copy doubled reads on large files and external drives.
**Decision:** Hash while copying; reject the import if source size or mtime changes.
A size-match shortcut hashes only when stored content has the same size.
**Consequences:** One read for new files; duplicates are found without a copy.

## D5 — SQLite with numbered SQL migrations, no ORM (2026-11-18)

**Context:** Simple relational data, strict typing, minimal dependencies.
**Decision:** stdlib `sqlite3`, WAL, foreign keys, `NNNN_name.sql` migrations versioned by
`PRAGMA user_version`, explicit repositories.
**Consequences:** No SQLAlchemy/Alembic; migrations must be additive and contiguous.

## D6 — pydantic-settings for configuration (2026-11-18)

**Context:** README promised `.env` support that did not exist; FastAPI will need pydantic.
**Decision:** `Settings` on pydantic-settings, `IFTYEDITS_` prefix, `.env` from
`IFTYEDITS_HOME` (default: current directory).
**Consequences:** One validated settings object; relative paths resolve predictably.

## D7 — SQLite job queue and separate worker process (2026-11-18)

**Context:** Streamlit reruns its script on every interaction; long copies must not run there.
**Decision:** `jobs` table, atomic claim with `UPDATE … RETURNING`, heartbeat thread,
stale-job recovery, requeue on SIGTERM/Ctrl-C; `iftyedits ui` starts a worker alongside Streamlit.
**Consequences:** UI stays responsive; jobs survive restarts. Moved forward from Phase 1B.

## D8 — Probe before copy (2026-11-18)

**Context:** Non-video files should never enter the vault.
**Decision:** ffprobe the source first and require a real video stream; probe the vault copy
again for the stored metadata.
**Consequences:** Two probes per new file (cheap); rejected files leave no trace.

## D9 — Localhost-only UI (2026-11-18)

**Context:** The app exposes local file paths and media.
**Decision:** Streamlit bound to `127.0.0.1` via CLI and `.streamlit/config.toml`; usage
statistics off; no browser uploads for media (path-based import).
**Consequences:** Not reachable from the network by default; large files are never buffered.

## D10 — CI split (2026-11-18)

**Context:** macOS 14 runners were retired; FFmpeg is not on the macOS runner image.
**Decision:** `checks` on `macos-26` (lint, types, unit tests); `integration` on
`ubuntu-24.04` with apt FFmpeg and `IFTYEDITS_REQUIRE_FFMPEG=1`. Actions pinned by SHA.
**Consequences:** FFmpeg tests run in CI and cannot be skipped silently there.

## D11 — Roadmap separate from development rules (2026-11-18)

**Context:** The product roadmap and the permanent engineering rules serve different purposes.
**Decision:** `CLAUDE.md` holds rules for all phases; `docs/ROADMAP.md` holds phases and
acceptance criteria; `docs/PROGRESS.md` tracks status. Rules in `CLAUDE.md` win on conflict.
**Consequences:** Rules stay loaded for every session; the roadmap can evolve freely.

## D12 — Job ownership and cooperative cancellation (2026-11-20)

**Context:** Phase 1B jobs run FFmpeg for minutes. A stalled worker that wakes up after
stale recovery must not overwrite the result of the worker that took over, and the user
must be able to stop a job without corrupting state.
**Decision:** Migration `0003` rebuilds `jobs` (SQLite cannot alter a CHECK constraint)
with a `cancelled` status and `cancel_requested_at`. Every state change is a guarded
`UPDATE ... WHERE status = 'running' AND worker_id = ?`; it returns False when the caller
no longer owns the job. Stage and artifact writes check ownership in the same
transaction. Cancelling a queued job is immediate; cancelling a running job sets a flag
that the worker's heartbeat thread turns into a cancel event. FFmpeg is stopped with
SIGTERM, then SIGKILL after 5 s, and cancellation is reported only after the process has
exited. Stale recovery cancels (rather than requeues) jobs with a pending cancellation.
**Consequences:** Stale workers cannot corrupt results; cancellation latency is about one
heartbeat (2 s) plus FFmpeg shutdown. Superseded D7 in part: `succeed`, `fail` and
`requeue` now only act on running jobs.

## D13 — Processing stages and artifacts (2026-11-20)

**Context:** Outputs must be traceable to their video and job, reusable when valid and
never written over originals.
**Decision:** `processing_stages` keeps the latest state of each (video, stage);
`artifacts` keeps the current file of each (video, kind) with size, SHA-256, parameter
hash, metadata and job id. Output paths are deterministic:
`data/derived/<sha[:2]>/<sha>/<name>-<params_hash>.<ext>`. FFmpeg writes a unique hidden
`*.partial` file next to the final path; the output is probed and validated, hashed and
renamed into place atomically, then registered. A valid artifact with the same parameter
hash is reused unless the run is forced. A failed stage does not stop the other stages.
**Consequences:** No stage history beyond the latest run (job rows keep the history of
runs). Changing stage parameters or `STAGE_VERSION` regenerates outputs at a new path and
removes the superseded file.

## D14 — Proxy, audio and thumbnail formats (2026-11-20)

**Context:** Phase 1C needs speech audio; later phases need fast previews on an M1 Max.
**Decision:** Audio: first audio stream, downmixed to 16 kHz mono PCM s16le WAV. Proxy:
H.264 MP4, shorter side at most 720 px (never upscaled, even dimensions), constant frame
rate equal to the source average capped at 30 fps, keyframe every 2 s, AAC 128 kb/s stereo
when the source has audio, `+faststart`. VideoToolbox (`h264_videotoolbox`, 3 Mb/s) is used
only after a test encode succeeds, otherwise libx264 (`veryfast`, CRF 26); a VideoToolbox
failure during a real encode is retried once with libx264. FFmpeg's default auto-rotation
applies display rotation. Thumbnail: one 640x360 JPEG (letterboxed), chosen by the
`thumbnail` filter from 50 frames starting 10% into the proxy (or the original when no
proxy exists).
**Consequences:** HDR sources are converted to 8-bit SDR without tone mapping (the
installed FFmpeg has no `zscale`), so their proxies look flat. Proxies are for preview and
analysis, not final export.

## D15 — Transcription engine: faster-whisper on the CPU (2026-11-21)

**Context:** Phase 1C needs local speech-to-text with segment and word timestamps, language
detection and selection, on an M1 Max with 32 GB RAM, without recurring cost.
**Options considered** (package metadata checked on PyPI on 2026-11-21):
- **faster-whisper 1.2.1** (MIT; CTranslate2 4.9.0). Wheels for macOS arm64 and Linux on Python
  3.12. Dependencies: `ctranslate2`, `tokenizers`, `onnxruntime` (Silero voice-activity
  detection), `av` (PyAV), `huggingface-hub`, `tqdm`; about 60 MB of wheels, no PyTorch. Word
  timestamps, language detection, VAD, int8 CPU inference. CTranslate2 4.9.0 also ships an
  **experimental** Apple Metal (`mps`) device; it was measured and is slower than CPU int8 for
  `tiny` and `base` on the M1 Max (see D16), so it is not used.
- **mlx-whisper 0.4.3** (MIT). Runs on the Apple GPU through MLX. Requires `torch`, `numba`,
  `scipy`, `tiktoken` and `mlx`, i.e. a full PyTorch install, and Apple Silicon only (no Linux CI).
- whisper.cpp bindings and OpenAI's `openai-whisper` (PyTorch, slow on CPU) were not pursued.
**Decision:** faster-whisper is the only engine, added as a runtime dependency. It is imported
only inside `adapters/faster_whisper.py` (lazily, when a job runs), behind the
`SpeechTranscriber` protocol, so the rest of the app runs and explains the problem if it is
missing, and another engine can be added later without touching services or storage. Device
is always `cpu`; compute type defaults to `int8`. Audio is decoded by the adapter (stdlib
`wave` + numpy, chunked) and passed to faster-whisper as a float32 array: faster-whisper
1.2.1's own PyAV decoder calls `av.open(..., metadata_errors=...)`, which PyAV 19.0.2 rejects
(`TypeError`, found by the opt-in real-model test). mlx-whisper was **not** benchmarked in this
phase: the network on 2026-11-21 delivered roughly 10–700 KB/s, which made a PyTorch install
plus a second set of weights impractical, and adding PyTorch for a comparison is exactly the
"large framework without evidence" the roadmap warns against.
**Consequences:** One engine, CPU only; GPU acceleration is not claimed anywhere. The `mps`
device can be re-measured for larger models later; it is not exposed as a setting. A fair
faster-whisper vs mlx-whisper comparison (same model size, same audio) is an open follow-up:
run `scripts/benchmark_transcription.py` for faster-whisper, and mlx-whisper in a throwaway
environment (`uv run --isolated --with mlx-whisper ...`) so the project lock is not changed.

## D16 — Speech models, defaults and benchmark (2026-11-21)

**Context:** Model choice trades speed against accuracy; downloads must be explicit and
reproducible (roadmap 1C.2).
**Decision:** A fixed catalog (`adapters/model_store.py`): `tiny`, `base`, `small`, `medium`,
`large-v3-turbo`, `large-v3`, each pinned to a Hugging Face repository **revision** (commit
hash) with the exact file list and sizes, and the SHA-256 of `model.bin` from the Hugging Face
API. Multilingual models only (no `.en` variants), because content includes non-English speech.
Default model `small`, compute type `int8`, beam size 5, VAD on, word timestamps on, CPU
threads left to faster-whisper (`0`). All are settings (`IFTYEDITS_TRANSCRIPTION_*`).
**Benchmark:** see the table under "Benchmark results" below, produced with
`scripts/benchmark_transcription.py`. Only models that could be downloaded over the available
network were measured.
**Consequences:** The same model name always means the same weights. Changing a pinned
revision changes the transcript parameter hash, so old transcripts are not silently reused.

### Benchmark results

Measured 2026-11-21 on the M1 Max (32 GB, macOS 26.2) with faster-whisper 1.2.1 /
CTranslate2 4.9.0, beam 5, VAD and word timestamps on, each configuration in a fresh process
(`scripts/benchmark_transcription.py --models tiny base --threads 0 4 8 --repeats 6`).
Audio: 222.9 s of English speech synthesised with macOS `say` from the script's fixed text,
which is also the WER reference. Synthetic speech is much cleaner than real podcasts, so
these WER values are optimistic; speed is representative.

| Model | Device / compute | Threads | Load (s) | Transcribe (s) | Speed (x real time) | Peak RAM | WER |
|---|---|---|---|---|---|---|---|
| tiny | CPU int8 | default (4) | 0.1 | 6.7 | 33.2 | 0.74 GB | 5.5% |
| tiny | CPU int8 | 4 | 0.1 | 6.6 | 33.6 | 0.73 GB | 5.5% |
| tiny | CPU int8 | 8 | 0.1 | 10.2 | 21.8 | 0.74 GB | 5.5% |
| base | CPU int8 | default (4) | 0.2 | 11.0 | 20.3 | 0.83 GB | 4.5% |
| base | CPU int8 | 4 | 0.2 | 10.8 | 20.6 | 0.82 GB | 4.5% |
| base | CPU int8 | 8 | 0.2 | 21.2 | 10.5 | 0.85 GB | 4.5% |

Apple Metal comparison (same audio, same process, one run each):

| Model | CPU int8 | MPS float16 (experimental) |
|---|---|---|
| tiny | 6.4 s (35.0x) | 9.9 s (22.5x) |
| base | 10.2 s (21.8x) | 25.5 s (8.7x) |

Findings: 8 threads is slower than the default (CTranslate2 uses 4 intra-op threads by default;
8 contends with the efficiency cores and other work), so `IFTYEDITS_TRANSCRIPTION_CPU_THREADS`
stays `0`. MPS is slower than CPU int8 for these small models. Requesting `int8` on MPS is
silently run as float16 by CTranslate2.

**Not measured:** `small` (the default), `medium`, `large-v3-turbo` and `large-v3` could not be
downloaded in reasonable time over the network available on 2026-11-21 (often 5–50 KB/s), and
mlx-whisper was not installed (D15). `small` is the default because it is the usual
speed/accuracy balance for Whisper models; confirm with
`scripts/benchmark_transcription.py --models small` once it is downloaded, ideally with a real
recording and a hand-checked reference (`--audio`, `--reference`). Memory figures in the model
catalog for models other than `tiny` and `base` are estimates.

## D17 — Transcript storage, reuse and search (2026-11-21)

**Context:** Later phases (moment detection, captions) need structured, timestamped text;
the UI needs search; re-running must not create duplicates.
**Decision:** Migration `0004_transcripts` adds `transcripts`, `transcript_segments` and
`transcript_words`, plus an FTS5 index `transcript_search` over segment text kept in sync by
triggers (tokenizer `unicode61 remove_diacritics 2`). A transcript row stores provenance: the
audio artifact's SHA-256, engine and version, model and pinned revision, device, compute type,
requested and detected language with probability, parameters and their hash, counts and
processing time. It is written once, with all segments and words, in one transaction after a
job-ownership check; run state (progress, errors, cancellation) stays on the job. Identity is
(video, parameter hash): the same parameters reuse the stored transcript (or replace it with
`force`); other parameters add a version. Exactly one transcript per video is current
(partial unique index); later phases read `TranscriptRepository.current()`. Transcript ids use
`AUTOINCREMENT` because they appear in job results and exports. Engine output passes through
`core/transcript.normalize_segments`: finite, non-negative, millisecond-rounded times, end not
before start, nothing past the audio end (0.5 s tolerance clamped, beyond that dropped and
counted), words inside their segment, text stripped. Overlapping segments are kept. Search
quotes every user word as an FTS5 prefix term, so user input cannot inject FTS syntax.
SRT, WebVTT, TXT and JSON exports are generated from the database on demand; `--save` writes
under `data/exports/transcripts/` after `assert_safe_output_path`.
**Consequences:** No partial transcripts after failures or cancellation, and an earlier
transcript survives a failed re-run. Languages without spaces are only searchable by whole
runs (no CJK segmentation). One language per transcript; no diarisation.

## D18 — Explicit, verified model downloads (2026-11-21)

**Context:** Roadmap 1C.2 requires showing the download size and disk space before
downloading; CLAUDE.md requires model weights outside Git and clear errors for missing models.
**Decision:** Transcription loads models with `local_files_only=True` and never downloads.
Downloads happen only through a `download_model` job (Transcripts page) or
`iftyedits models download`, using `urllib` against `https://huggingface.co/<repo>/resolve/<revision>/<file>`
(any other URL is refused). The store checks free space (download size + 512 MB), streams into
a hidden `.download-*` folder under `models/faster-whisper/` with byte progress and
cancellation, verifies sizes and the weights' SHA-256, writes a manifest, and only then renames
the folder into place. Abandoned staging folders older than an hour are removed when a worker
starts. A models directory inside the originals vault is refused. `huggingface_hub` (a
faster-whisper dependency) is not used for downloads because it offers no byte-level progress
callback or cancellation.
**Consequences:** Downloads are reproducible and auditable, but cannot resume; a cancelled or
failed download starts again. Installed-model checks compare sizes (cheap); `models verify`
re-hashes the weights.


---

## D19 — Clip intelligence is deterministic, local and explainable (2026-11-22)

**Context:** Phase 2 must rank suggested Shorts without a paid API, with reasons the user can
check, and without claiming anything it did not analyse.
**Decision:** Signals, candidate generation and scoring are plain deterministic algorithms in
`core/` (no model, no network, no randomness). `numpy` is a direct dependency for the loudness
analysis. A score is a weighted sum of 12 named components minus penalties; the stored record
keeps every component value, weight and explanation, plus `SCORING_VERSION` and the
generation version, so a result can be recomputed. Confidence measures evidence quality (word
timings, transcript reliability, language support, audio and scene data present), not the
chance of success. Wording cues exist for English only; other languages skip those components
(weight 0, "Not assessed"). Faces, speakers and emotions from tone are not analysed, and the
UI says so. Results are recommendations; they are not a prediction of views and not a
copyright or policy check.
**Consequences:** Results are reproducible and testable, and work offline. Quality is bounded
by simple cues; an optional language-model provider (roadmap 2B.3) and OpenCV face detection
(2A.3) remain future, opt-in work.

## D20 — Scene changes from FFmpeg, not PySceneDetect (2026-11-22)

**Context:** Roadmap 2A.1 allows PySceneDetect "or a justified alternative".
**Decision:** Scene changes come from FFmpeg's `select='gt(scene,T)'` filter run on the 720p
proxy through the existing transcoder adapter (threshold `IFTYEDITS_CLIP_SCENE_THRESHOLD`,
default 0.3). Work files go under `data/derived/.clip_analysis_work/` after
`assert_safe_output_path()`.
**Consequences:** No new dependency and one decode of the small proxy. Cut detection is
coarser than PySceneDetect's adaptive detector. Scenes only snap clip boundaries and add
evidence, so the weaker detector is acceptable. A missing proxy or FFmpeg failure is
recorded in the analysis `sources` and the analysis continues without scenes.

## D21 — Clip storage: replaceable analyses, durable decisions (2026-11-22)

**Context:** Re-analysis must not duplicate results or lose the user's choices, and a failed
run must not leave partial results.
**Decision:** Migration `0005_clips.sql` stores analyses, signals and candidates.
`UNIQUE(video_id, params_hash)` makes a retry replace the earlier row; a partial unique index
keeps one `is_current` analysis per video. All rows of an analysis are written in one
transaction after `assert_job_owned`, so a failed or cancelled job writes nothing. Favorite,
reject and adjusted boundaries are stored apart, keyed by `(video_id, candidate_key)` with a
snapshot of the span, where the key is a hash of the video SHA-256 and the boundaries; they
survive re-analysis. The feedback fingerprint is part of the parameters hash, so a new
decision makes the next analysis re-rank instead of reusing the old one. Reuse is checked
before the expensive passes. An analysis that ran without a requested source (for example, a
damaged audio file) is marked degraded and is not reused.
**Consequences:** Re-running is cheap and idempotent. Changing a transcript, a setting or
feedback produces a new analysis automatically. Decisions about a boundary that later moves
by a different key no longer attach to the new candidate.


---

## D22 — Model downloads retry and resume; stale processes are an operational risk (2026-11-22)

**Context:** Two real `small` downloads failed (an incomplete `model.bin`, then a read timeout)
and each restarted from zero. Separately, a dashboard and worker started before the Phase 2
code landed kept the old modules in memory and failed with `ImportError` on the new job kind
and error class, although the files on disk were correct.
**Decision:** This supersedes the "cannot resume" consequence of D18. A file download now makes
up to 4 attempts. Transient failures (network errors, timeouts, dropped connections, HTTP 429
and 5xx, short bodies) keep the partial file and the next attempt sends an HTTP `Range`
request; the partial bytes are re-hashed first, so the SHA-256 check still covers the whole
file. A server that answers 200 instead of 206 makes the file restart. Client errors (404),
oversized bodies and checksum mismatches fail at once. Nothing is installed until every file
passes its size and SHA-256 check, as before. Python does not reload imported modules, so after
updating the code stop `iftyedits ui` and start it again (the guide says so).
**Consequences:** A flaky connection no longer throws away hundreds of megabytes. Resume
across separate jobs is not implemented: a failed job's staging folder is discarded.


---

## D23 — Boilerplate penalty, stricter affect labels, strengths and weaknesses kept apart (2026-11-22)

**Context:** The real GTA 6 analysis ranked a closing "like and subscribe" clip fifth and an
intro line fourth. Ordinary commentary was labelled "Funny moment" or "Emotional moment" on one
mild word, and a component's detail text such as "Weak start" could appear under Strengths.
**Decision:** `SCORING_VERSION`, `SIGNALS_VERSION` and `CANDIDATES_VERSION` are now 2, so
existing analyses are not reused and a new run replaces them.
- *Boilerplate.* English call-to-action, channel-intro and sign-off wording is matched by
  lexicon (`core/signals.py`). Each sentence gets a strength; a clip's boilerplate share is the
  word-weighted fraction of such sentences. The penalty is proportional, not positional: 0 below
  8% share, then 45 points per unit share, capped at 25. A genuine hook with one incidental
  "subscribe" stays almost untouched. A boilerplate first or last sentence also halves the
  hook, context and payoff values. Boilerplate is never a hook, question or dialogue, and the
  generator no longer proposes a topic block that is mostly boilerplate or starts or ends on a
  boilerplate sentence by choice. The matched sentences are stored under `evidence.boilerplate`.
- *Affect.* Humor or emotion is accepted only with a strong cue (weight 0.8 or more), two cues,
  an exclamation mark, or a short reaction opener. Negated cues are dropped ("not funny"), and
  literal uses such as "I guess what" are blocked. A weak single word no longer sets the
  category.
- *Strengths and weaknesses.* Strengths come only from the positive text of components scoring
  0.7 or more. Weaknesses list penalties first, then components under 0.4, otherwise the
  component's specific flaw. A component that found no cue is not reported as a weakness.
**Consequences:** Scores of genuine clips are unchanged or nearly so; intro, outro and CTA clips
drop. Limits: English only; heuristic text cues, no tone-of-voice analysis; CTA wording outside
the lexicon is missed, so a partly recognised outro can still appear low in the list; a mid-video
host handover is not boilerplate and may still rank.

## D24 — Short editing: stored edit config, Pillow caption overlay, hard-linked exports (2026-11-22)

**Context:** Phase 3 must turn a Phase 2 suggestion into a finished vertical MP4 without ever
changing the suggestion, the transcript or the original, and the installed FFmpeg has no
`subtitles`, `ass` or `drawtext` filter.
**Decision:**
- *Edit config, not edited clips.* A `short_projects` row (migration `0006`) is keyed by
  `(video_id, candidate_key)` and holds one JSON `ShortConfig` (trim, crop, captions, look,
  audio, output). The AI start/end stay in the candidate; the config stores only the user's
  values, so "Reset to the AI suggestion" is exact and switching clips can never leak settings.
  Caption text edits live in the config as per-cue overrides; the transcript is read-only.
- *Crop.* Full source height, width = height x 9/16 rounded down to an even integer (1280x720
  keeps a 404x718 window; 1920x1080 keeps 606x1078, then scales to 1080x1920), x from a 0-100
  slider clamped to the frame, y centred. Already-9:16 sources are not cropped; narrower
  portrait sources keep full width. Scaling is uniform so nothing is stretched. Preview and
  export call the same function. No face detection.
- *Captions.* Drawn with Pillow into transparent RGBA PNGs, listed in a concat-demuxer input
  and composited with `overlay`. Timing is word, segment or estimated and labelled as such;
  active-word highlight only runs with real word timing. Pillow is the one new dependency.
- *Render.* H.264 (`h264_videotoolbox` when `ffmpeg -encoders` lists it and a probe succeeds,
  else `libx264`; failure at runtime retries with libx264) plus AAC 48 kHz, yuv420p, 30 fps
  (60 for 60 fps sources). Optional `loudnorm` (single pass, -16 LUFS); volume above 100%
  adds `alimiter`. Missing audio is not an error. HDR is not tone-mapped.
- *Output.* Work in `derived/shorts/work/render_<id>` (removed after), encode to
  `exports/shorts/.partial/render_<id>.partial`, verify with ffprobe (streams, size,
  duration within tolerance) and a full `-xerror` decode, then hard-link to
  `exports/shorts/<slug>_v<id>_<start>-<end>_<hash8>[-N].mp4` with `claim_unique_path`, so an
  existing file is never replaced. Previews go to `derived/shorts/previews/`.
- *Jobs.* `RENDER_SHORT` reuses the queue and worker. A unique partial index allows one active
  render per config hash; a repeat click returns the running render. Progress comes from
  FFmpeg `-progress`. On worker start, renders whose job vanished or died (60 s grace) are
  closed as failed; `sync_renders` closes renders whose job was cancelled or failed.
**Consequences:** Edits are cheap to store and reproduce (config hash covers video SHA and
settings). Limits: single-pass loudnorm is approximate; HDR looks flat; the preview is a
540x960 render of the same graph, not a live player; one worker runs one render at a time;
no intelligent reframing, transitions or multi-clip timeline (future enhancements).

## D25 — Phase 4: URL ingestion, one-job production, detail-based framing (2026-11-22)

**Context:** Phase 4 asks for link ingestion, an automated link-to-Shorts pipeline, better
reframing and captions, and a redesigned interface.
**Decisions:**
- *yt-dlp as a subprocess.* One new dependency (`yt-dlp`, locked). It is run through
  `subprocess.run` with an argument list and timeouts by `adapters/ytdlp.py`; no cookies, no
  login, no DRM or age-gate circumvention, no playlists, channels or live streams. Only
  `youtube.com/watch`, `youtu.be` and Shorts links are accepted (`core/sources.py`). Limits:
  `IFTYEDITS_URL_MAX_DURATION_S`, `_URL_DOWNLOAD_TIMEOUT_S`, `_URL_MAX_FILESIZE_MB`. The UI and
  CLI state that a download is not permission to reuse a video. Downloads go to
  `data/staging/` and are imported through the same vault path as local files
  (`IngestService.import_download`); the link is recorded in `video_urls` (migration `0007`)
  so a repeat link maps to the stored video and is never downloaded twice.
- *One production job.* `produce_video` runs fetch, prepare, transcribe, analyse, then renders
  each chosen clip one after another inside the same job. Every stage is idempotent and reuses
  stored output; a failed clip is recorded and the others still export; cancel is checked
  between steps. Renders are serialised on purpose (memory and encoder load on one Mac).
  Exports go to `exports/shorts/<slug>-v<id>/` and existing files are never replaced.
- *Clip scoring unchanged.* The Phase 2 scorer is already componentised (12 explained
  components, `SCORING_VERSION = 2`, boundary and boilerplate logic with deterministic tests),
  so no rewrite or version bump was made.
- *Auto-framing without a model.* OpenCV 5.1 was tried and rejected: its wheel ships no Haar
  cascades or models, so no face detector runs without a separate download. Framing instead
  measures edge energy per column on a few sampled frames and picks one steady crop position
  per clip (`core/framing.py`); flat or ambiguous footage keeps the centre. It is a detail
  heuristic, not face or speaker tracking. A crop the user set by hand is never overridden, and
  any failure falls back to the centre.
- *Captions.* Two new presets (`impact`, `studio`) with safe-area tests; emphasis words are not
  implemented.
- *Interface.* Native Streamlit dark theme (`.streamlit/config.toml`) plus a small CSS and HTML
  helper (`ui/theme.py`, no I/O). Onboarding choices (dismissed welcome) are a JSON file in the
  data directory (`services/preferences.py`), not a table.
**Consequences:** Link ingestion depends on yt-dlp keeping pace with YouTube; update it with
`uv lock --upgrade-package yt-dlp`. Framing cannot follow a moving subject within a clip.

## D26 — Phase 4B: density scoring, moving crop, caption emphasis, selection policy (2026-11-22)

**Decision.** Supersedes the framing and caption limits stated in D25.
- *Scoring v3.* A `density` component (informative words per second, boilerplate excluded) joins
  the existing hook, completeness, context, payoff, pacing, clarity and engagement components.
  `SCORING_VERSION` is 3, so stored analyses re-run when the user asks. Strengths, weaknesses and a
  plain reason are kept per candidate; scores are explanations, not predictions.
- *Selection policy.* Production picks by score, favours the user's favourites, skips rejected
  clips, near-duplicates (overlap or less than `min_gap_s` apart) and lengths outside
  `min_duration_s`..`max_duration_s`, and never pads to reach the count. `--review` (or the
  "Review the picks" box) selects and reports without rendering.
- *Moving crop without a face model.* Evaluated: `cv2` is not installed; `onnxruntime` and numpy
  arrive as transitive dependencies but no face model ships with them, and a detector's output
  layout cannot be verified offline without the model and a face image. No face detector is
  therefore shipped. Instead `core/framing.follow_subject` turns per-sample detail readings into a
  smoothed path (median of 3, dead zone 0.08, speed limit 0.12 per second, instant jump only at
  a detected scene cut, steady fallback when travel is under 0.1, none when readings are weak).
  The path is stored as `ShortConfig.crop_path` (at most 32 keyframes) and rendered by an FFmpeg
  `crop` filter whose `x` is a piecewise-linear expression in `t`; a frame at 5.5 s matched a
  static crop at the end position. It follows the busiest part of the picture, not faces or
  speakers. No identity or embedding is stored. A manual crop value or an edited trim drops the
  path, and production never replaces a non-default crop.
- *Caption emphasis.* A deterministic rule (`core/captions.emphasis_indexes`) marks at most a few
  long, numeric, all-caps or exclaimed content words per cue; stop words are never marked.
  Presets `clean`, `punchy`, `cinematic` and `mobile` were added. Config hashes of existing Shorts
  are unchanged because the new keys are omitted when unused.
- *URL ingestion tested for real* on a Creative Commons video (Blender's Big Buck Bunny): metadata
  and a 135 MB download through `YtDlpDownloader` worked without credentials.

**Consequences.** Without a detector the crop cannot keep a person in frame; adding one later
means a new reading source for `follow_subject`, not a new render path.

## D27 — Phase 4C: failed production is failed, replies do not open clips (2026-11-22)

**Decision.** A production job whose rendered clips all failed ends `failed` with the clip
reasons; any success keeps the job succeeded and the summary reports the failures. Candidate
starts avoid short reply lines ("No way.") when an earlier setup line is available, and
`CANDIDATES_VERSION` is 3.

**Why.** The job status is what the owner reads first, so success with zero Shorts misleads.
A clip that starts on an answer to a question it omits is not understandable alone.

**Trade-offs.** The reply rule is a word-list heuristic (four words or fewer, English openers).
Existing analyses are not rewritten; the version bump changes the parameter hash, so the next analysis stores a new one beside the old.

## D28 — Phase 4C: cancel watcher and framing dwell (2026-11-22)

**Decision.** yt-dlp downloads are stopped by a watcher thread that polls the cancel flag, not
by a check on each output line. The moving crop starts to move only after two consecutive
readings on the same side of the dead zone (`DWELL_READINGS`), and ties between equally good
windows resolve to the middle of the tied run.

**Why.** A stalled download prints nothing, so a per-line check never saw Cancel. Two people
talking in turn produced alternating readings and the window swung between them.

**Trade-offs.** The window reacts about one sample (about two seconds) later. Fast lateral
action still outruns the pan; this is a limit of a detail heuristic, not a bug to hide.

## D29 — Phase 4C accepted with a documented real-media gap (2026-11-22)

**Decision.** Phase 4C is accepted for development without real podcast, sports, slides, noisy or
multilingual footage. Real-media validation is mandatory before any release (Phase 9).

**Why.** Downloads need per-file permission, and finishing the application matters more than
repeating the same milestone. All automated gates pass.

**Trade-offs.** Entertainment quality and real-world multilingual performance are unvalidated.

## D30 — Phase 5 UI: group views instead of rewriting them (2026-11-22)

**Decision.** Navigation has eight sections. Sections that combine views (My Videos, Clip Editor)
run the existing view scripts with `runpy` through `ui/chrome.py`. An embed flag, reset by
`Home.py` on every rerun, turns page titles into section headings, and `chrome.halt()` replaces
`st.stop()` so one empty view cannot hide its neighbours. No UI library was added.

**Why.** It keeps every working page and its tests, and removes the nine-entry sidebar.

**Trade-offs.** `chrome.py` imports Streamlit, a deliberate exception to "ui has no I/O". Views
that run in a section share one session, so widget keys must stay unique across them.

## D31 — Phase 6: a provider-neutral text model, off by default (2026-11-22)

**Decision.** AI writing and review use a small `TextModel` protocol with one adapter for any
OpenAI-compatible chat endpoint (standard library `urllib`, no SDK). The default endpoint is local
Ollama, and AI stays off until `IFTYEDITS_LLM_MODEL` is set. With no model the studio says so and
offers manual writing and a manual review; it never fills fields with canned text.

**Why.** No provider existed, local-first processing is a project priority, and a hosted SDK would
add a dependency and send private transcripts out by default.

**Trade-offs.** The owner must run or point to a model. Output quality is model-dependent, so every
reply is validated and labelled as AI output.

## D32 — Readiness is derived, confirmation is fingerprinted (2026-11-22)

**Decision.** Readiness is a pure function of saved facts. Only the owner's checklist ticks,
choices and final confirmation are stored. A confirmation stores the export id and a SHA-256
fingerprint of export, clip, metadata, rights and choices; a mismatch withdraws it. Risk levels are
set by fixed rules from validated flags, never by the model. Reviews and flag resolutions are
append-only. Rights belong to the source video and keep an audit trail.

**Why.** Stale approvals are the main way a gate becomes misleading. Deriving state avoids drift,
and append-only history means a concern is never silently cleared.

**Trade-offs.** Any edit after confirming means confirming again. "Ready" is deliberately weaker
than "cleared": see docs/PUBLISHING.md.

## D33 — Phase 6.10: Claude through the existing text model, standard library client (2026-11-22)

**Decision.** Claude is a second `TextModel` adapter (`adapters/claude.py`) that calls the
Messages API with `urllib`; no Anthropic SDK dependency was added. A small router
(`adapters/ai_router.py`) is the only place that picks a provider. Modes: `ollama` (default, no
external AI call), `claude` (no fallback) and `hybrid` (Claude first, local fallback; choosing
hybrid is the explicit opt-in). A fallback is always visible: the stored model reads
`ollama:<model>` and the result carries a notice. Usage (tokens, provider, model, feature, time)
goes to `ai_usage` (migration 0009); choices go to `ai_settings`. Neither holds secrets or prompt
text. The key is read only from `ANTHROPIC_API_KEY`. Limits are per calendar month (UTC), count
only Claude, and a hard limit blocks before the request is made. A USD limit with no configured
prices cannot be enforced and fails closed when hard.

**Why.** One blocking request at a time against one endpoint does not need an SDK and its HTTP
stack. Keeping the router thin avoids a second provider framework and leaves Phase 6 services
unchanged apart from labelling.

**Trade-offs.** Retry and error handling are written by hand and verified only against a local
stub of the wire format, not the live API. Prices are user-supplied, so cost is an estimate or
"unknown", never an invoice. A bad Claude answer (invalid JSON, truncation) is not retried on the
local model, so quality differences stay visible.

## D34 — Phase 7: YouTube upload through a standard-library client, approval bound to a fingerprint (2026-11-22)

**Decision.** YouTube support is optional and uses `urllib` (no Google client libraries, as in D33):
OAuth for installed apps with a loopback redirect and PKCE, the `youtube.upload` scope plus
`youtube.readonly` (only to show the destination channel), and the resumable upload protocol. Tokens
are kept in a 0600 file outside the project and never in SQLite or logs. An upload is private or
unlisted only. The owner approves a draft by typing a fixed sentence; the approval is a SHA-256
fingerprint over file hash, title, description, tags, visibility, audience and channel, and the
worker re-verifies it (re-hashing the file and re-reading the channel) before sending anything.

**Why.** Public or automatic publishing would break the project's human-approval rule. Binding the
approval to exact content removes the gap between "what I reviewed" and "what was sent".

**Trade-offs.** Hand-written OAuth and resumable-upload code is verified only against a stub of
Google's endpoints, not the live service. Quota figures in sources conflict, so the studio reports
YouTube's actual errors instead of predicting quota. shadcn/ui was not adopted: it is a React/Tailwind
component set and cannot be used inside Streamlit without a separate front-end rewrite.

## D35 — Startup never claims jobs by accident; `small` is the example speech model (2026-11-27)

**Decision.** `iftyedits ui` probes the port before starting anything and starts its worker only
after the dashboard answers `/_stcore/health`. With a healthy dashboard already on the port it
starts nothing; `--start-worker` is the explicit opt-in for a worker only, and no second worker is
started while one has a recent heartbeat. The queue is read through a read-only connection.
`.env.example` now sets the speech model to `small`, matching the code default.

**Why.** The worker used to start before Streamlit. A launch on an occupied port claimed a queued
job and then returned it to the queue.

**Trade-offs.** "Healthy" means a Streamlit health check answers; another Streamlit app on the same
port would look the same. A very small race remains if two launches happen at once. A worker killed
without cleanup counts as active for up to 15 seconds.

## D36 — Face-aware framing with YuNet on ONNX Runtime (2026-11-27)

**Context.** Detail-based framing often missed the person in a clip. Face detection (roadmap 2A.3
and 3A) had been deferred until a model could be verified.

**Decision.** YuNet `face_detection_yunet_2023mar.onnx` (OpenCV Zoo, MIT, 232,589 bytes), pinned
to a Hugging Face revision and SHA-256, downloaded only on request through the existing verified
model store. It runs on the CPU with `onnxruntime`, already locked as a faster-whisper dependency
and now declared directly. Decoding and non-maximum suppression are a small NumPy adapter. Shots
are split at the stored scene cuts (and large picture changes), sampled about once per second,
and smoothed by the existing path follower, which now jumps at cuts and keeps those jumps when
thinning keyframes. This supersedes the "no face tracking" note in D25 and D26.

**Alternatives.** OpenCV `FaceDetectorYN` would add a large dependency for the same model. Apple
Vision needs the PyObjC bridge and would not be testable on the Linux CI runner.

**Trade-offs.** No speaker detection: with two distant faces the window keeps one until the other
is clearly larger. Small faces (under 8% of frame height) are ignored, so crowds and tiny webcam
boxes do not steer the crop. Checked on stills from one gameplay video only; podcast and webcam
footage still need a real-media review.

## D37 — Read-only analytics with two Google sources (2026-11-27)

**Context.** Roadmap Phase 8: optional performance tracking, linked to the right clip, with sample
sizes and no automatic changes.

**Decision.** Views, likes and comments come from the Data API `videos.list`, which the existing
`youtube.readonly` permission covers. Watch time and retention come from the YouTube Analytics API
`reports.query`, whose `yt-analytics.readonly` scope is requested separately and only when the
owner asks. Numbers are fetched on demand and stored as snapshots (migration `0011`). Videos on
another channel are skipped. Comparisons show medians per editing choice and need two groups of at
least five videos. Plain `urllib` is used, as for upload; no Google client library was added.

**Alternatives.** Requiring the Analytics scope at sign-in would widen consent for people who only
upload. Scheduled background refresh would spend quota unasked.

**Trade-offs.** No traffic sources, no charts over time and no ranking tuning from performance:
with a handful of videos any tuning would be noise. Reconnecting in Settings drops the optional
permission. Not verified against real Google.

## D38 — Interface polish, favourites export and traffic sources (2026-11-27)

**Context.** The owner asked for a much better interface that never gets in the way, and for the
remaining buildable work. D37 left traffic sources out.

**Decision.** Keep Streamlit and its native components. The gallery shows the newest export of each
Short, with a picture cached under `data/derived/shorts/thumbs/` and read only from the exports
folder. Batch export is **Export favourites**, which reuses the single-export path with each clip's
saved settings. Traffic sources come from `reports.query` with the `insightTrafficSourceType`
dimension, filtered to one video, stored with the snapshot (migration `0012`). Hide Streamlit's
Deploy button with `client.toolbarMode = "minimal"`.

**Alternatives.** A separate web frontend would rebuild working pages. A channel-wide traffic report
would not say which video the views belong to.

**Trade-offs.** One request per video, so a refresh covers the 25 most recently followed videos.
A failed traffic request leaves a note and keeps the other numbers. The `video==ID` filter follows
the documented examples but is not verified against real Google. The first gallery visit makes the
missing pictures, so it is slower once.

## D39 — Hindi captions through Raqm and FriBiDi (2026-11-28)

**Context.** Pillow drew Hindi with Arial, which showed empty boxes. Devanagari also needs complex
text shaping. Pillow's wheels include Raqm but load FriBiDi from the system at run time.

**Decision.** Install FriBiDi with Homebrew (owner approved; one formula, no dependencies, LGPL and
GPL tools; nothing is bundled or redistributed). Use macOS's Kohinoor Devanagari font. Python does
not search `/opt/homebrew/lib`, so on macOS the command line restarts itself once with
`DYLD_FALLBACK_LIBRARY_PATH` extended; the worker and dashboard inherit it. Refuse captioned
Devanagari renders when shaping is missing.

**Alternatives.** `uharfbuzz` with a FreeType drawing path would add dependencies and a second text
renderer. Drawing without shaping gives wrong letter order.

**Trade-offs.** `streamlit run` started by hand does not get the library path, so Hindi previews
there show the refusal; use `iftyedits ui`. Plain `uv run pytest` skips the three Hindi drawing
tests. Other Indic scripts remain unsupported.

## D40 — Hindi and Urdu speech written in Roman letters (2026-11-28)

**Context.** The owner does not want Hindi letters: English stays English, and Hindi or Urdu speech
must appear as Roman Urdu or Hinglish.

**Decision.** A small rule-based converter (`core/romanize.py`) with a table of common words and
English words that recognition writes in Devanagari. It is applied when transcripts, suggestions
and Short titles are read, so captions, titles, transcript pages and subtitle downloads are Roman
while the stored recognition result is unchanged. Speech detected as Urdu is recognised as Hindi,
because Urdu script leaves out vowels. This supersedes D39 for what appears in captions; its
Devanagari drawing now only applies to text typed by hand.

**Alternatives.** Transliteration packages produce academic spelling and keep the silent vowels.
Models that write Hinglish directly are large downloads and were not tried.

**Trade-offs.** Spelling is approximate and misheard words stay misheard. There is no translation.
Search finds Hindi words only when typed in Devanagari. Transcripts already stored in Urdu script
stay in Urdu script until transcribed again.

## D41 — One-screen upload with one approval button (2026-11-28)

**Context.** Uploading needed six tabs, nine ticks, a confirmation, a draft and a typed sentence per
Short. The owner asked for the work to be automatic. Project rules still require explicit approval
for every upload, and rights and audience answers are the owner's own.

**Decision.** An **Upload** page with text drafted from the Short's and video's names, rights asked
once per source video, the audience choice, one review statement that stands for the nine ticks,
and the exact details. One **Approve and upload** button records the answers, confirms the same
readiness gate and approves the same fingerprinted draft. Audience, rights status and the ticks are
chosen by the studio (only the owner's earlier saved answers are shown again, and the review
statement always starts unticked); visibility starts at Private. The press is refused if the details differ from
what was on screen, and nothing is saved while anything is missing. Open content flags, current or
old, send the owner to the full package page. On this page the button replaces the typed approval
sentence; the Upload package page keeps it. This partly supersedes the Phase 7 flow.

**Alternatives.** Uploading automatically after production breaks the approval rule and would send
unchecked captions and unconfirmed rights to the channel. One button for many Shorts would not be
approval of each upload.

**Trade-offs.** One combined statement is quicker and easier to tick without care than nine
separate ones. A manual review is recorded from it when no current review exists, and the AI review
is not run from this page. Drafted text is plain and needs editing for good titles.

## D42 — Whole-picture layout for videos with a face camera (2026-11-28)

**Context.** On a gaming video the automatic framing followed the only steady face, the creator's
corner camera, so the 9:16 crop showed the creator and none of the game.

**Decision.** A second layout, *whole picture*: the complete source frame on a blurred, dimmed copy
of itself, with the face camera enlarged above it and captions below. Automatic production uses it
for an untouched Short when a small face stays in one corner in at least 60% of 12 sampled
pictures. The camera's edges are the outermost lines near that face that are edges in the same
direction in most pictures; a side without one gets a margin around the face. The user can force
either layout and correct the box. The settings are stored only when used, so earlier render
identities do not change. This partly supersedes the framing in D36.

**Alternatives.** Showing only the whole picture wastes most of the screen and makes the creator
tiny. Detecting gameplay with a model needs a new download. Cutting the camera out of the game
picture would leave a hole or crop the game.

**Trade-offs.** The picture is smaller than a crop (full width, about a third of the height) and
the camera appears twice. One box serves the whole clip. A video without a corner face camera is
still cropped unless *whole picture* is chosen. A small face that really is in a corner of an
ordinary video would be treated as a camera.

## D43 — Split layout and English captions (2026-11-28)

**Context.** The owner rejected D42's picture: the face camera appeared twice and the Short did not
fill the screen. They also asked for captions in English.

**Decision.** A *split* layout replaces D42's enlarged camera: the face camera fills the top 40% of
the screen and a window of the game, taken clear of the camera, fills the rest; captions sit under
the seam. Automatic production uses it for videos with a corner face camera. The whole-picture
layout stays as a choice, without a separate camera. English captions are a translation of the clip
range by faster-whisper's translate task with the `small` model (`IFTYEDITS_TRANSLATION_MODEL`),
made by the worker, cached under the derived folder and used when the transcript language is not
English. One-click production asks for English by default; stored Shorts keep spoken captions until
changed. This supersedes the face camera part of D42 and partly D40.

**Alternatives.** A 16:9 picture cannot both fill a 9:16 screen and stay whole. Cutting the camera
out of a whole game picture leaves a hole. The installed `large-v3-turbo` did not translate in a
trial on the owner's video, while `small` gave readable English; `large-v3` is a new 2.9 GB
download. A cloud translation service would send the audio away.

**Trade-offs.** About half the width of a wide game picture is cut off, with any maps or bars at the
edges. The camera is enlarged about 2.7 times and looks softer. Translations contain mistakes,
especially slang and names, and have phrase timing only, so the spoken word is not highlighted.

## D44 — The game window avoids an enlarged face camera (2026-11-28)

**Context.** In the owner's video the creator enlarges the face camera for a few seconds. Its edge
then showed inside the game panel of a split Short.

**Decision.** The camera search samples about one picture per second (12 to 60). A face at least
1.2 times its usual height and clearly further from the camera's corner counts as an enlargement.
The area the enlarged camera covers is stored as `facecam_reach`, and the game window is placed
clear of both it and the usual box. The camera panel is unchanged. This adds to D43.

**Alternatives.** Switching windows at the moment of enlargement needs exact timing and makes the
picture jump. A permanently wider avoid area would cut more game picture from videos whose camera
never changes.

**Trade-offs.** The game window sits further from the camera for the whole clip. The top panel
still crops the enlarged camera. An enlargement shorter than the sampling step can be missed, and
a camera that moves elsewhere is not followed.

## D45 — Long videos: download only the best parts (2026-11-28)

**Context.** The owner wants clips from multi-hour streams without processing every second. A
five-hour stream was over the four-hour limit and several gigabytes to download.

**Decision.** Above one hour, up to 16 windows of 150 s are chosen from YouTube's most-replayed
graph, or from loudness in an audio-only download when there are fewer than four usable windows.
yt-dlp downloads those sections and FFmpeg joins them without re-encoding into one file that is
imported like any other. Part times are saved beside the derived data and suggestions that cross a
join are excluded. The limit for such videos is 24 hours.

**Alternatives.** Downloading and transcribing everything is the most thorough and takes hours and
gigabytes. Importing each part as its own video would change the library model.

**Trade-offs.** A good moment outside the chosen parts is missed. Replay data reflects the original
audience and loudness favours shouting. Section downloads depend on yt-dlp and FFmpeg behaviour
with YouTube's streams, so cuts can be off by a few seconds. The imported file is not a copy of the
published video. Not yet tried against a real YouTube video.

## D46 — Claude ranks moments, writes subtitles and search-aimed upload text (2026-11-28)

**Context.** The owner asked for the best clips, English subtitles and upload text suited to the
channel and to search. This extends D33 and D43.

**Decision.** When a model is configured it ranks up to 40 suggestions (its score replaces the
heuristic one for selection), writes subtitle lines against the transcript's timing, and drafts
upload text after rendering, using `IFTYEDITS_CHANNEL_PROFILE`. Every step falls back or is skipped
if the model fails. The default Claude model is `claude-opus-5-5`, with a 300 s time limit and
16,000 output tokens because thinking counts against the reply. Server-side `fallbacks: "default"`
is requested for supported models on the first-party address.

**Alternatives.** A cheaper model by default saves money and writes weaker picks. The local
translator alone mishandles slang and names.

**Trade-offs.** Transcript text leaves the Mac when Claude is on, and each stream costs API tokens.
Scores are estimates and cannot promise views. Tested with fakes and a local stub only.

## D47 — IftyClips: a four-page interface and a YouTube-like upload screen (2026-11-28)

**Context.** The owner asked for a name, a much simpler interface in the style of OpusClip, and an
upload screen like YouTube's.

**Decision.** The app is shown as IftyClips (the package and command keep their names). A new Home
page takes a link and shows finished Shorts as scored cards. The sidebar shows Home, My Shorts,
Upload and Settings; other pages sit behind **Show all tools**. The upload page follows YouTube's
order (details, audience, show more, visibility) with a preview, and adds the category field. The
studio's rights, check and approval steps stay.

**Alternatives.** Removing the other pages would lose working tools. An exact copy of YouTube's
screen would show controls that do nothing and imitate its branding.

**Trade-offs.** Advanced tools take one extra click. Thumbnail, Public and Schedule are not offered.

## D48 — Gemini free tier through the existing OpenAI-compatible adapter (2026-11-28)

**Context.** The owner's Claude Pro plan includes no API access and they asked for a free model.

**Decision.** Gemini is configured with the existing `IFTYEDITS_LLM_*` settings against Google's
OpenAI-compatible address, with `gemini-3.8-flash`, the stable free Flash model on 2026-11-28. No
dependency is added. The adapter retries 429 and 503 within `IFTYEDITS_AI_MAX_RETRIES`, the local
connection check sends the key, and Settings and Home say plainly that the service is online and
may use what is sent.

**Alternatives.** A separate Gemini provider or Google's SDK adds code for the same request. Ollama
on this Mac is free and private but needs a large model download and writes weaker text. Other free
hosted services were not compared.

**Trade-offs.** Free-tier content may be used by Google and read by reviewers, limits can change,
and the provider is still labelled `ollama` in results and usage. Not tried against the live
service, including whether the model's thinking shortens long replies.

## D49 — Gemini model changed to `gemini-3.6-flash` (2026-11-28)

**Context.** In a live trial `gemini-3.8-flash` (D48) answered HTTP 503 or timed out.

**Decision.** Recommend and configure `gemini-3.6-flash`, which completed the app's subtitle,
ranking and upload-text prompts on sample text. This supersedes the model named in D48.

**Alternatives.** `gemini-3.5-flash-lite` also completed them and answered faster, but is the
cost-efficient tier. Staying on 3.8 would fall back to local ranking and subtitles while it is busy.

**Trade-offs.** An older model. Availability can change again; `IFTYEDITS_LLM_MODEL` selects another.

## D50 — Errors as notifications and previews before production (2026-11-28)

**Context.** The owner did not want error boxes on the pages and wanted to see layouts and subtitle
styles before creating Shorts. This changes part of D47.

**Decision.** Errors are Streamlit toasts: every time for a failed action, once per session for a
lasting problem. History lists show failure text as plain captions. Home reports only a run started
in that tab. The Home form became live controls with picture galleries and a large preview, drawn by
the real framing and caption renderer on a frame from the library, else a drawn sample.

**Alternatives.** Removing error text entirely would hide why something failed. Previews of the
linked video would need a download before the user asked for one.

**Trade-offs.** A notification can be missed; Processing Queue keeps the reason. Warnings stay on
the page. The preview picture and sentence are not from the new video.

## D51 — Deleting videos and Shorts moves them to the Trash (2026-11-28)

**Context.** The owner asked to delete all, some, or by link, both in the app and on the Mac. Until
now nothing could remove a vault copy.

**Decision.** The owner chose "Move to Trash" over erasing and over keeping originals. A delete is
only started by the owner and needs a ticked confirmation. `services/deletion.py` moves the vault
copy and generated files (only paths strictly inside the vault, derived and export folders, no
links) into a dated folder in `~/.Trash` (`IFTYEDITS_TRASH_DIR` changes it) and removes the records
in one transaction; a failed move puts the files back and changes nothing. Items used by a queued
or running job are kept. The audit log, analytics history, the owner's own files and videos on
YouTube are not touched. This amends the CLAUDE.md rule on originals for this one case.

**Alternatives.** Erasing frees space at once but cannot be undone. Calling Finder or
`/usr/bin/trash` gives "Put Back" but depends on automation permission or the macOS version.

**Trade-offs.** Finder's "Put Back" is not available; the folder keeps the original layout instead.
Records are not restored with the files. If the app is killed in the middle of a move, records can
point at files that are in the Trash. A Short deleted alone may be made again if its video is
produced again.

## D52 — Clips start with a build-up and end after the reaction (2026-11-28)

**Context.** The owner found that clips began on the moment itself and some ended before the
payoff. Cards were titled with the first transcript line.

**Decision.** `core/moments.py` widens each chosen moment to sentence boundaries with about 4 s
before and 3 s after (more when speech runs on, never across a join of downloaded parts, within
the length limit). With an AI model, one extra request (`clip-scenes`) asks where each scene
starts and ends, given 30 s of transcript on both sides; invalid answers fall back to the fixed
padding. Prompts (version 3) favour action, chaos, surprise and loud reactions, ask for exciting
but honest titles without sexual bait, 12 to 15 hashtags and 25 to 35 tags, and the AI title is
used for the Short.

**Trade-offs.** One more AI request per production. Clips are longer. No text can promise views.
Shorts made earlier keep their times and texts.

## D53 — The talking person's camera on top, the game uncut below (2026-11-28)

**Context.** On a two-streamer video the top panel showed the wrong person: the search accepted
only corner cameras, and the main camera sat against the side. The game window was cut to half
the width.

**Decision.** Cameras may sit in a corner or against a side. With several, the one whose mouth
moves most (`adapters/speaker.py`, lower against upper face movement) is chosen; a close call
keeps the larger one. When a much larger face keeps showing outside every camera found, the main
camera has moved and none is used. The game window is the whole area beside the chosen camera,
without another camera at its edge when at least 55% of the width stays, over a blurred backdrop
if room is left; the camera panel takes 40% to 46% of the height. **Automatic** (now the default
on Home) uses this split with a camera, follows the person when a face fills the picture, and
otherwise shows the whole picture.

**Alternatives.** A speaker-detection model needs a new download. Following a moving camera needs
a moving crop and a moving hole in the game picture.

**Trade-offs.** Mouth movement is a heuristic and the speaker is chosen once per clip, not per
sentence. A moving camera gives the whole picture. The old game-window slider is gone.

## D54 — A shorter editor and toasts coloured by kind (2026-11-28)

**Context.** The owner found the editor crowded and wordy, and toasts all looked alike.

**Decision.** The editor keeps four tabs (Time, View, Captions, Sound and quality), folds rare
settings away, shows only the finished picture as preview and drops explanatory paragraphs.
Toasts are red, green, yellow or blue by kind. Streamlit has no styling hook for a toast, so each
starts with an empty hidden link naming its kind, which the stylesheet matches with `:has()`.

**Trade-offs.** The source picture with crop outlines is no longer shown. The colour hook depends
on Streamlit's toast markup and a browser with `:has()`; without it toasts keep the plain look.

## D55 — Moments the owner chooses, and no second download (2026-11-28)

**Context.** A scene the owner wanted from a stream had no Short. A request could not be made, a
failed download of several parts started over, and the free AI tier refused the ranking call
during a real production, so the app picked the clips by its own scoring without saying so.

**Decision.** A production takes requests: a time range used as typed, or words matched against
the transcript (`core/wanted.py`). They are made first, as Shorts keyed `manual-<start>-<end>`.
Times are those of the source video and are mapped through the stored part list; a time outside it
downloads only that stretch as a second original of the link (`video_urls` key
`youtube:<id>@<start>-<end>`, no migration). Parts are named by their window and kept after a
failure. The ranking and scene calls wait 30, 60 and 120 s while rate limited, upload text waits
once, and a run without AI ranking says so. YouTube's most-replayed graph is stored with new
downloads, marked in the ranking prompt and worth up to 15 points when the AI did not rank.

**Alternatives.** Finding a described scene with the AI uses the quota that already ran out.
Joining a new section into the stored original would modify an original.

**Trade-offs.** Word search finds only speech that was transcribed. A requested stretch across two
downloaded parts is fetched again as a section. Waiting can add minutes to a run and cannot help
when a daily quota is used up. Videos downloaded earlier have no replay graph.

## D56 — Fallback models for a used-up free limit (2026-11-29)

**Context.** The free tier of `gemini-3.6-flash` answered HTTP 429 with a per-day quota of 20
requests, so AI titles and upload text stopped until the next day. The app waited and retried as
if the limit would pass in a minute.

**Decision.** `IFTYEDITS_LLM_FALLBACK_MODELS` lists models of the same endpoint to ask in order
(the owner chose automatic fallback). A 429 whose body names a `PerDay` quota raises
`LlmQuotaError` at once, with the reset time from `retryDelay`; nothing waits for it. Rate limits
and server errors also move on to the next model. A bad key or unusable answer from the first
model does not.

**Trade-offs.** Lite models are smaller, so text quality can drop; the label shows which model
answered. The memory of used-up models lasts only as long as the app process. Reading the daily
limit depends on the shape of Google's error body; other services fall back to the plain retry.

## D57 — A different view for part of a Short (2026-11-29)

**Context.** A Short had one view from start to end. In a landscape source the interesting part
moves, and the owner asked to choose where the screen looks during a chosen stretch, after the
Short was made.

**Decision.** `ShortConfig.view_changes` holds up to 20 non-overlapping stretches, each showing a
window at a chosen left-to-right place or the whole picture. Times are source-video seconds. The
renderer adds one copy of the source per kind of change and overlays it on the usual view only
during those stretches, so every usual view takes the same changes. Settings without changes are
stored and hashed as before. Automatic framing leaves a Short with changes alone.

**Trade-offs.** Switches are cuts, not glides. There is no zoom, no up-and-down movement for a
landscape source and no moving the face camera panel alone. Each extra copy makes the render do
more work.

## D58 — Thumbnails made on the Upload page and sent with the upload (2026-11-29)

**Context.** The owner asked for a Gemini-generated thumbnail while uploading, with an optional
prompt and suggestions. The free Gemini key answers image requests with a limit of 0. This
supersedes the earlier rule not to add thumbnail upload, for thumbnails only; the owner chose
"Both" makers and "Send with upload".

**Decision.** The free maker draws a headline on a frame of the Short with Pillow, with the words
chosen by the configured text model. The paid maker calls Gemini's Interactions API with a separate
key (`IFTYEDITS_IMAGE_API_KEY`), one request per button press and no retries. Files live in
`data/derived/thumbnails/p<id>/`. The chosen file's name, size and SHA-256 are part of the approved
upload details only when there is one, so earlier approvals stay valid. `thumbnails.set` runs after
the upload is recorded and processing has finished; its failure is a note, not a failed upload.

**Alternatives.** A local image model needs a large download and was not approved. Using the free
text key for images does not work. Sending the thumbnail before processing finishes risks a refusal.

**Trade-offs.** Free designs use five fixed looks and no cut-outs. The upload job can wait up to
about five minutes after the video is sent. Paid usage is not counted in Settings.

## D59 — The Upload page asks only what YouTube asks; own thumbnails (2026-11-29)

**Context.** The owner found the Upload page's rights questions, review statement and
acknowledgement box too much to repeat, had already answered them on the Upload package page, and
asked to fill in only what YouTube asks. The owner also asked to add a thumbnail made elsewhere.
This supersedes the parts of D41 that ask for rights, the review statement and the acknowledgement
on the Upload page.

**Decision.** The page keeps title, description, thumbnail, made for kids, visibility, the optional
hashtags, tags and category, and the exact details. One sentence beside **Approve and upload** says
what the press confirms: the video was watched and checked, the owner may use the source, and the
studio does not verify rights. On approval an unconfirmed rights record is confirmed with its
status unchanged, an unverified status is recorded as accepted, the checklist is ticked and a
manual review quoting the sentence is saved when no current review exists. The approval itself, the
made-for-kids answer, and the blocks for restricted sources, missing source name, evidence or
credit, open review flags, outdated exports and repeated uploads stay. The page can start the
missing export. Own thumbnails arrive by file choice, drag, or pasting into a chat-style box
(Streamlit's file uploader does not accept the clipboard), are decoded with Pillow with size and
pixel limits, and are stored as JPEG within YouTube's 2 MB. The Upload package page is unchanged.

**Alternatives.** Ticking the boxes automatically would record answers nobody gave. Removing the
rights record or the readiness gate would lose the history and the restricted-source block.

**Trade-offs.** One press now carries statements that were separate boxes, so it is easier to
approve without thinking about rights. A "Permission unknown" video can be uploaded after that one
press; it remains a copyright risk the studio cannot judge.

## D60 — Public uploads, chosen for each upload (2026-11-29)

**Context.** The owner could not find an uploaded Private Short on the channel and asked for Public
by default. The project rule is that nothing is made public automatically. Asked how Public should
work, the owner chose "Add Public, I choose it". This supersedes the Private-or-Unlisted limit of
the Phase 7 upload and of D41.

**Decision.** `ALLOWED_VISIBILITY` includes `public` on both upload paths. The visibility stays part
of the approved fingerprint. The one-screen page preselects Private, or Unlisted when saved, never
Public, and warns when Public is chosen. Videos already uploaded are not changed by the studio.

**Alternatives.** Preselecting Public would let one press publish without a choice. Changing an
uploaded video's visibility needs a wider OAuth permission.

**Trade-offs.** A wrong press can now publish and notify subscribers. YouTube may keep uploads from
an unverified API project private whatever was asked.

## D61 — Uploads only to the owner's chosen channel (2026-11-29)

**Context.** A Short went to a different channel than the owner's IftyEdits channel, because the
studio uploads to whichever channel was picked at sign-in. The owner asked to make sure the channel
is IftyEdits.

**Decision.** An optional `IFTYEDITS_YOUTUBE_CHANNEL_ID`. When set, a different signed-in channel
is refused on the upload page, when preparing and approving, and again in the worker before any byte
is sent. The sign-in address asks Google to show the account chooser. The studio does not switch
accounts itself and adds no channel selector.

**Trade-offs.** The id must be copied from the YouTube Studio address. Switching channels also
switches which channel Analytics reads.

## D62 — No length limits, and more of a long video is considered (2026-11-29)

**Context.** The owner asked for no limit on the length of a video or stream, and for the best
moments to be caught. Links were refused above 4 h (24 h for best-parts download) or 4 GB, a
download stopped after 1 h, a long stream had at most 40 minutes looked at, 40 suggestions were
kept, and the model saw only the first 900 characters of a moment.

**Decision.** The length and size limits default to 0 (none) and still work when set. One download
may run 12 h before it is stopped as hung; FFmpeg steps 24 h and transcription 48 h. A long video
gives 8 parts per hour, between 16 and 48. When it has a replay graph, a quarter of the parts are
chosen by loudness instead, so a loud moment outside the graph is seen; if the sound cannot be
read, the graph alone decides. 120 suggestions are kept. The model judges up to 120 in batches of
60, replayed ones first, seeing the start and end of a long transcript; a failed later batch keeps
the earlier answers.

**Alternatives.** Downloading and transcribing whole streams would miss nothing the transcript can
show but needs many hours and much disk per stream. One request for 120 moments risks a cut-off
reply, which would lose the whole ranking.

**Trade-offs.** Long videos take longer (up to three times as much audio to transcribe) and use up
to three times the disk. Audio is now also downloaded when there is a replay graph. A large
ranking can use two AI requests. There is no size guard: a download larger than the free disk
fails. Live streams are still refused, a Short is still at most 3 minutes, and no method can
promise the best moments.

## D63 — Stricter picking and joined Shorts (2026-11-29)

**Context.** The owner asked for only the best and funniest moments, and for separate parts to be
connected into one Short.

**Decision.** The model scores against a stricter written scale, and when more than 20 moments are
found the leaders are judged again against each other. Moments under 55 are not made while any
moment reaches it (moments the owner asked for are kept), and the run says so. A joined Short is a
project of up to 8 non-overlapping pieces of one video, 180 s at most, each rendered as usual and
concatenated (video copied, audio re-encoded). The optional automatic join uses up to 4 pieces and
120 s, best first and the rest in time order. Existing project hashes are unchanged.

**Alternatives.** One FFmpeg filter graph over all pieces would repeat the crop and caption logic.
Joining different videos raises timing, rights and style questions and was not asked for.

**Trade-offs.** Fewer Shorts than requested are possible. The ranking can use one more AI request.
The model judges text, loudness and replay data only; it cannot see or hear, so it cannot promise
the funniest part. Joins are hard cuts, and joined Shorts are not editable in the Short editor.

## D64 — Reach, upload time and topic research from YouTube's own figures (2026-11-29)

**Context.** The owner asked when to upload, whether YouTube is pushing the Shorts, for accurate
charts, and for guidance on which creators and topics to clip.

**Decision.** Show only figures Google returns, stored per refresh. "Pushed" is the studio's rule:
the share of the last 7 reported days' views from the Shorts feed, home and suggested videos (50%
yes, 15% partly, under 20 views no verdict beyond "hardly shown"), labelled as such. A best upload
time is named only when two time groups hold 5 public videos each; otherwise 19:00 in the top
viewer countries is offered as an untested guess. What to Clip uses `search.list` and public
statistics, and links to Google Trends for search interest.

**Alternatives.** Scraping YouTube Studio or Trends is fragile and against their terms. A paid
keyword service adds cost and its volumes are estimates.

**Trade-offs.** The API has no hourly viewer, swipe-away or search-volume figures, so those
questions are answered only partly. Reports run days late. Research sees the 50 most viewed
results of one query. Verified with a fake client, not yet with real Google.

## D65 — TikTok is posted by hand, with the post prepared here (2026-11-29)

**Context.** The owner wants Shorts on TikTok too, with title and description. TikTok's Content
Posting API pages (read 2026-11-29) say unaudited apps can post only as private to private
accounts, the audit guidance rejects a tool for uploading to accounts you manage and apps for
personal use, and the inbox (draft) upload request has no caption field.

**Decision.** No TikTok API. The Upload page has a TikTok view with the exported file, one editable
caption (title, description, hashtags; YouTube-only hashtags removed; 2,200 UTF-16 units) and a
link to TikTok's upload page. A restricted source is not offered.

**Alternatives.** Direct Post would publish only private videos. Inbox upload needs a registered
app with a website and privacy policy and still needs the caption pasted in the phone app. Driving
TikTok's web page with automation is fragile and risks the account.

**Trade-offs.** Posting takes a few manual steps, and the studio does not know what was posted.

## D66 — Remote access through Tailscale Serve, not public hosting (2026-12-04)

**Context.** The owner wants to use the app from anywhere. It needs FFmpeg, local speech models,
a long-running worker and large files on disk, and it has no login.

**Decision.** The app keeps running on the Mac, bound to `127.0.0.1`. Tailscale Serve proxies a
private HTTPS address inside the owner's tailnet to it. No code or Streamlit setting changed.

**Alternatives.** Vercel and similar serverless hosts cannot run the worker, FFmpeg jobs or keep
the media. A rented server costs money, means moving the originals and needs a login to be built.
Tailscale Funnel or another public tunnel would let strangers use the app.

**Trade-offs.** The Mac must be on and awake, and each viewing device needs Tailscale. Anyone
added to the tailnet has full use of the app.

## D67 — Gemini watches the exported Short (2026-12-04)

**Context.** The owner found titles unrelated to the clips. The writing model saw only the
transcript.

**Decision.** On the owner's button press, a 360-pixel-wide, 10 fps copy of the export is sent
inline to Gemini `generateContent`, which returns the metadata and a description of what happens.
The copy is made in `data/derived/watch/` and deleted. It runs as a background job.

**Alternatives.** The Files API keeps a file at Google for up to 48 hours and needs upload and
polling steps; a small inline copy is enough for clips up to ten minutes. The Interactions API is
newer, but its reply shape is documented inconsistently.

**Trade-offs.** The video leaves the Mac; free-tier content may be used by Google and read by
reviewers. `generateContent` is described as legacy, still supported. Names and events can still
be wrong.

## D68 — Scheduled publishing, approved per Short (2026-12-04)

**Context.** The owner asked for top Shorts to be posted automatically on a schedule. This lifts
the earlier instruction not to add scheduling. Project rules still forbid upload or publication
without explicit approval.

**Decision.** A **Schedule** page orders waiting Shorts by moment score and proposes times. The
owner ticks each Short, answers the audience question and approves once, seeing every detail. Each
becomes a normal approved upload, private with `publishAt`; the time is part of the fingerprint. A
close or past time is refused at approval and again before sending.

**Alternatives.** Posting without approval, or downloading and reposting other people's videos on
a timer, was rejected: it breaks the project rules and risks strikes. Holding files on the Mac
until the time would need it to be awake then.

**Trade-offs.** The owner must still look at each Short. Schedules can only be changed in YouTube
Studio. Views are not guaranteed.
