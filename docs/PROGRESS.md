# Progress

Tracks each phase of [ROADMAP.md](ROADMAP.md) in the roadmap's progress format.
Update after every completed milestone.

| Phase | Status |
|---|---|
| 1A Import foundation | IN PROGRESS (implementation complete, CI green; awaiting review and merge of PR #1) |
| 1B Media preparation and jobs | IN PROGRESS (implementation complete and verified locally; committed locally on branch `feat/phase-1b-media`; awaiting CI and merge) |
| 1C Transcription | IN PROGRESS (implementation complete, verified locally and by the owner on a real video; committed locally with 1B; benchmark covers tiny and base only; awaiting CI and merge) |
| 2A Content signals | COMPLETE locally (branch `feat/phase-2-clip-intelligence`); face detection deferred |
| 2B Candidate generation | COMPLETE locally; LLM assistance, preview and boundary editing deferred |
| 2C Clip scoring | COMPLETE locally |
| 3A Vertical reframing | COMPLETE locally (branch `feat/phase-2-clip-intelligence`) |
| 3B Captions | COMPLETE locally |
| 3C Editor and preview | COMPLETE locally |
| 4 SEO metadata | IN PROGRESS (built with Phase 6; manual and optional AI drafting; AI not tried against a real model) |
| 5 Export and batch | IN PROGRESS (single, one-click and favourites batch export built and tested locally; awaiting review and merge) |
| 6 Safety review | IN PROGRESS (rights, advisory review and checklist built; real AI provider not tried; awaiting review) |
| 7 YouTube integration | IN PROGRESS (built and tested against a local stub; real sign-in and channel read worked; no real upload) |
| 8 Analytics | IN PROGRESS (built and tested against a local stub; not verified with real Google) |
| 9 Release readiness | IN PROGRESS (release checklist written; real-media validation open) |

---

## Phase 1A — Video Import Foundation

**Status:** IN PROGRESS. Implementation is complete on branch `feat/phase-1a-import`,
[PR #1](https://github.com/Usman-Ifty/IftyEdits-AI-Studio/pull/1). CI passed on the PR head
`9d4991d` (both jobs green, 2026-11-18). The phase is marked COMPLETE after the PR is reviewed
and merged.

### Completed tasks

- 1A.1 SQLite schema (`videos`, `video_sources`, `media_streams`, `jobs`, `workers`),
  numbered migrations (`0001_initial`, `0002_stream_time_base`) versioned by
  `PRAGMA user_version`, transactional repository, migration/upgrade/rollback tests.
- 1A.2 pydantic-settings with `.env`, `IFTYEDITS_HOME`, validated log level and extensions.
- 1A.3 ffprobe adapter: duration, dimensions, codecs, pixel format, average and nominal
  frame rate, time base, bitrate, audio, language, rotation/display matrix, VFR, HDR,
  cover art; domain errors for malformed output and timeouts.
- 1A.4 Ingest: path/type validation, probe before copy, single-pass copy + SHA-256,
  duplicate detection across names and extensions with source records, disk-space
  reserve and `ENOSPC` handling, interruption cleanup, DB-failure safety and `reconcile`.
- 1A.5 CLI: `check`, `import`, `enqueue`, `worker`, `list`, `show [--verify]`,
  `reconcile`, `ui`. Progress output; every skipped folder entry is printed with a reason
  and counted; paths with spaces and Unicode are tested.
- 1A.6 Streamlit: Overview, Import (file and folder paths, no uploader, skipped-item list,
  live job table with outcome), Library (table with source count, details with streams,
  integrity, sources and duplicate notice). Heavy work runs only in the worker.

### Acceptance criteria

| Criterion | Evidence |
|---|---|
| Import MP4 and MOV | `test_full_import_preserves_source`, `test_video_without_audio_is_accepted` |
| Reject unsupported or corrupt files | `test_non_video_inputs_are_rejected_before_copy` (audio-only, text, truncated) |
| Correct metadata | `test_ffprobe_reads_generated_clip`, `test_ffprobe_parse.py` fixtures |
| Persist in SQLite | `test_db.py`, `test_full_import_preserves_source` |
| Duplicates by content hash | `test_renamed_copy_with_other_extension_is_duplicate` |
| Source bytes and hash preserved | `test_full_import_preserves_source`, `test_source_is_unchanged_by_import` |
| Interrupted import and DB failure | `test_interrupted_import_leaves_no_partial_and_source_intact`, `test_database_failure_keeps_original_and_reconcile_recovers` |
| Media shown in UI | `test_library_page_lists_imported_video`, `test_library_marks_duplicate_imports` |
| Tests, lint, format, types | see results below; CI green on PR #1 |

### Files

See PR #1 for the full list. Main modules: `src/iftyedits/{config,cli}.py`,
`core/{models,protocols,errors}.py`, `adapters/ffprobe.py`, `storage/{db,videos,originals}.py`,
`storage/migrations/`, `services/ingest.py`, `pipeline/{jobs,worker}.py`, `ui/formatting.py`,
`app/Home.py`, `app/views/`.

Documentation cleanup (2026-11-19 and 2026-11-20, not committed): `CLAUDE.md`, `README.md`,
`docs/PROGRESS.md`, new `docs/TESTING.md` and `docs/USER_GUIDE.md`.

### Dependencies

- `streamlit` (runtime): dashboard.
- `pydantic-settings` (runtime): environment and `.env` configuration.
- `watchdog` (dev): faster Streamlit reload during development.

### Commands and results

Local, 2026-11-18, M1 Max:

```text
uv lock --check                              Resolved 52 packages
uv run ruff check .                          no issues
uv run ruff format --check .                 43 files already formatted
uv run mypy                                  no issues (strict, src tests scripts app)
uv run pytest (the 45 pre-1A tests)          45 passed
uv run pytest -m "not ffmpeg and not slow"   164 passed, 13 deselected
IFTYEDITS_REQUIRE_FFMPEG=1 uv run pytest -m "ffmpeg or slow"   13 passed
uv run pytest                                177 passed
```

Local re-check, 2026-11-19, M1 Max (run without syncing the environment):

```text
uv lock --check                              Resolved 52 packages
uv run ruff check .                          All checks passed
uv run ruff format --check .                 45 files already formatted
uv run mypy                                  Success: no issues found in 40 source files
uv run pytest                                177 passed (ffmpeg/ffprobe present)
```

Ruff 0.17.5 includes Markdown files in `ruff format`, so its file count is Python plus
Markdown. On 2026-11-19 that was 45 = 40 Python + 5 Markdown. After the documentation cleanup
added `docs/TESTING.md` and `docs/USER_GUIDE.md`, it is 47 = 40 Python + 7 Markdown
(2026-11-20). `ruff check` and mypy still cover the same 40 Python files. The 2026-11-18 count
of 43 was not broken down at the time.

CI on PR #1 (head `9d4991d`, run 44253341921, 2026-11-18):

```text
checks       macos-26       success
integration  ubuntu-24.04   success
```

### Known limitations

- Duplicates are byte-exact; a remuxed or re-encoded copy is stored again.
- `reconcile` cannot recover the original filename or source path.
- The source is probed, then the vault copy is probed again (copy and hash are one pass).
- One job runs at a time; no cancellation yet (planned in 1B).
- No thumbnails or in-app preview yet (planned in 1B with proxies).
- FFmpeg lacks `libass`/`freetype`; irrelevant until captions (3B).

### Remaining work

- Owner review of PR #1. No reviews or comments yet.
- Decide what joins PR #1 before merge: the local commit `0089f00` (whitespace-only change to
  `docs/ROADMAP.md`, not pushed) and the Phase 1A documentation cleanup (rewritten `CLAUDE.md`,
  new `docs/TESTING.md` and `docs/USER_GUIDE.md`, this file). Not committed yet.
- If anything is pushed, CI must pass again on the new head.
- Merge PR #1 into `main` (owner approval required), then mark Phase 1A COMPLETE here.

### Next recommended task

Phase 1B, in dependency order:

1. Job schema migration `0003`: `cancelled` status, cancellation requests, and job updates
   restricted to the owning worker.
2. FFmpeg adapter and protocol.
3. Stage records with parameters, version and output hashes.
4. 16 kHz mono WAV extraction.
5. 720p proxies and thumbnails.
6. UI progress, cancellation and thumbnails.

---

## Phase 1B — Media Preparation and Job System

**Status:** IN PROGRESS. Implementation is complete and verified locally on branch
`feat/phase-1b-media` (created from `feat/phase-1a-import` at `0089f00`; nothing committed
yet). It is marked COMPLETE after review, commit, a green CI run and merge. Phase 1B depends
on Phase 1A (PR #1), which is not merged yet.

### Completed tasks

- 1B.1 Job lifecycle: migration `0003_processing` rebuilds `jobs` with a `cancelled` status
  and `cancel_requested_at` (existing rows and ids copied unchanged), and adds
  `processing_stages` and `artifacts`. State changes only apply to running jobs owned by the
  calling worker; stale workers cannot overwrite results; queued jobs cancel immediately and
  running jobs cancel cooperatively; stale recovery and shutdown honour pending
  cancellations. Decision D12.
- 1B.1 Stage and artifact records: latest state per (video, stage) with parameters and
  their hash, progress, timestamps, errors and job id; one current artifact per (video,
  kind) with relative path, size, SHA-256, parameter hash and metadata. Ownership is checked
  in the same transaction as each write. Decision D13.
- 1B.2 Worker: dispatches `import_file` and `process_video` jobs; a heartbeat thread reports
  progress, turns cancellation requests into a cancel event and detects lost ownership. An
  import queued with `process` queues media preparation when it finishes. On start the
  worker marks interrupted stages failed and removes abandoned `*.partial` outputs older
  than one hour. Imports can now be cancelled too (the partial vault copy is removed).
- FFmpeg adapter (`adapters/ffmpeg.py`): detects version, encoders and filters; verifies
  VideoToolbox with a test encode before using it; runs commands as argument lists with
  `-progress pipe:1`, timeouts and cancellation (SIGTERM, then SIGKILL after 5 s; reports
  only after exit); error output is truncated and has full paths replaced by file names.
- 1B.3 Audio: first audio stream to 16 kHz mono PCM WAV; videos without audio are recorded
  as `skipped`; output codec, rate, channels and duration are validated.
- 1B.4 Proxy: H.264 MP4, shorter side at most 720 px, never upscaled, even dimensions,
  rotation applied, constant frame rate (source average, capped at 30 fps), AAC stereo when
  the source has audio. VideoToolbox when verified, else libx264; a VideoToolbox failure
  during an encode is retried with libx264. Size, codec, audio presence and duration are
  validated. Decision D14.
- 1B.4 Thumbnail: one 640x360 JPEG per video from the proxy (or the original), chosen by
  FFmpeg's `thumbnail` filter starting 10% into the video, with a retry from the start for
  short clips.
- Reuse: a stage with a valid artifact (same parameter hash, size and SHA-256) is reused;
  damaged or missing outputs are regenerated; `force` regenerates everything. Outputs are
  written to `data/derived/<sha[:2]>/<sha>/` via `assert_safe_output_path`, through a
  hidden `*.partial` file and an atomic rename.
- UI: Library table shows Audio / Proxy / Thumbnail status per video; the details panel
  (refreshed every 2 s) shows the thumbnail, stage table with progress and errors, generated
  files, **Prepare media**, **Regenerate all** and **Cancel processing**. New Jobs page:
  active jobs with progress bars and **Cancel**, history and error list. Import page:
  "Prepare media after import" (on by default). Overview: "Media prepared" count.
- CLI: `enqueue --process`, `process VIDEO... | --all [--stage S] [--force]`,
  `jobs [--limit N] [--active]`, `cancel JOB_ID...`, `artifacts VIDEO [--verify]`; `check`
  now also reports FFmpeg, the chosen H.264 encoder and missing encoders or filters.
- Settings: `IFTYEDITS_FFMPEG_PATH`, `IFTYEDITS_FFMPEG_TIMEOUT_S`,
  `IFTYEDITS_PROXY_ENCODER` (`.env.example` updated).

### Acceptance criteria

| Criterion | Evidence |
|---|---|
| Jobs survive application/worker restarts | `test_stale_worker_cannot_overwrite_new_owner`, `test_requeue_honours_cancellation`, `test_startup_marks_interrupted_stages_and_cleans_old_partials`, 1A `test_worker_interrupt_requeues_job` |
| UI remains responsive during processing | FFmpeg runs only in the worker process; pages read SQLite in fragments refreshed every 2 s (`test_ui_processing.py`) |
| Jobs show progress and useful errors | `test_run_reports_progress`, `test_jobs_page_cancels_running_job_and_lists_errors`, `test_library_shows_stage_errors`, `test_process_failure_is_recorded_and_other_stages_finish` |
| Cancellation works safely | `test_cancel_during_proxy_keeps_completed_audio`, `test_real_ffmpeg_cancel_and_timeout`, `test_run_kills_process_that_ignores_sigterm`, `test_cancelling_a_running_job_stops_it`, `test_cancelling_an_import_removes_the_partial_copy`; manual run below |
| Audio and proxy outputs are validated | `test_full_preparation_outputs_and_originals`, `test_proxy_shapes`, `test_failed_validation_leaves_no_partial_and_no_artifact` |
| Re-running a completed stage reuses valid cached output | `test_rerun_reuses_valid_outputs_and_repairs_damaged_ones` |
| Integration tests verify source preservation | `test_full_preparation_outputs_and_originals`, `test_worker_imports_and_prepares_end_to_end`, `test_derived_symlink_into_vault_is_refused` |

### Files

New: `src/iftyedits/storage/migrations/0003_processing.sql`,
`src/iftyedits/storage/processing.py`, `src/iftyedits/adapters/ffmpeg.py`,
`src/iftyedits/services/media_prep.py`, `app/views/jobs.py`, `tests/unit/test_job_lifecycle.py`,
`tests/unit/test_processing_db.py`, `tests/unit/test_ffmpeg_adapter.py`,
`tests/unit/test_media_prep.py`, `tests/unit/test_worker_processing.py`,
`tests/unit/test_ui_processing.py`, `tests/integration/test_media_prep_ffmpeg.py`.

Modified: `src/iftyedits/{cli,config}.py`, `core/{models,errors,protocols}.py`,
`pipeline/{jobs,worker}.py`, `ui/formatting.py`, `app/Home.py`,
`app/views/{library,import_videos,overview}.py`, `.env.example`, `tests/unit/test_cli.py`,
`tests/unit/test_config.py`, `tests/integration/test_import_ffmpeg.py` (expects schema v3),
`docs/{ROADMAP,DECISIONS,PROGRESS}.md`.

### Dependencies

None added. FFmpeg and ffprobe (already required) are used through subprocess.

### Commands and results

Local, 2026-11-20, M1 Max, Homebrew FFmpeg 9.0.2 (VideoToolbox verified):

```text
uv lock --check                              Resolved 52 packages
uv run ruff check .                          All checks passed!
uv run ruff format --check .                 58 files already formatted
uv run mypy                                  Success: no issues found in 51 source files
uv run pytest -m "not ffmpeg and not slow"   246 passed, 25 deselected
IFTYEDITS_REQUIRE_FFMPEG=1 uv run pytest -m "ffmpeg or slow"   25 passed, 246 deselected
uv run pytest                                271 passed
same fast suite with FFmpeg removed from PATH 246 passed (24 ffmpeg tests skip without it)
```

All 177 Phase 1A tests still pass; one assertion changed from `schema v2` to `schema v3`.
Phase 1B added 94 tests (82 fast, 12 FFmpeg).

Manual end-to-end run (temporary data directory, generated media): five videos (1080p60
with audio, display-rotated, odd-sized FFV1, VFR, silent) imported with `enqueue --process`
and prepared by `iftyedits worker --once`; all stages succeeded, `artifacts --verify`
reported OK for every file and the source files' SHA-256 were unchanged. A second run
reused every output. A 4-minute 1080p proxy job (libx264) was cancelled with
`iftyedits cancel` at about 22%: the job ended `cancelled`, the proxy stage `cancelled`, no
FFmpeg process or `*.partial` file remained and no artifact was registered.

### Known limitations

- HDR sources are converted to SDR without tone mapping (no `zscale` in the installed
  FFmpeg); proxies of HDR footage look flat.
- Non-square-pixel (anamorphic) sources are scaled by their stored size, so their proxies
  and thumbnails are not corrected to display aspect.
- Only the first audio stream is extracted.
- Contact sheets are deferred to Phase 3C (see ROADMAP plan changes).
- Failed stages are not retried automatically; queue the video again (valid outputs are
  reused).
- No in-app video playback of proxies yet (Phase 3C).
- One job runs at a time; cancellation takes effect within about one heartbeat (2 s) plus
  FFmpeg shutdown.
- `README.md`, `docs/USER_GUIDE.md` and `docs/TESTING.md` described Phase 1A only until
  2026-11-21; they were updated for Phases 1B and 1C during the Phase 1C session.

### Remaining work

- Owner review of the Phase 1B diff; decide how to commit it relative to PR #1.
- CI run on the Phase 1B branch (Ubuntu FFmpeg 6.1 uses the libx264 path).
- ~~Update README, USER_GUIDE and TESTING for Phase 1B~~ (done 2026-11-21).

### Next recommended task

Phase 1C was implemented on top of this work on 2026-11-21 (see below). Review and commit
Phases 1B and 1C.

---

## Phase 1C — Transcription

**Status:** IN PROGRESS. Implementation complete and verified locally (2026-11-21); every
acceptance criterion has evidence below except a full benchmark: only `tiny` and `base` were
measured, because the network was too slow to download `small` and larger models (D16). The
phase is marked COMPLETE after owner review, the remaining benchmark, commit, a green CI run
and merge (it depends on Phases 1A and 1B, which are not merged).

Work is uncommitted on branch `feat/phase-1b-media` (HEAD `0089f00`), on top of the uncommitted
Phase 1B changes. Nothing was committed or pushed.

### Audit at the start of Phase 1C (2026-11-21)

- Branch `feat/phase-1b-media` at `0089f00`, the same commit as local `feat/phase-1a-import`
  (one commit ahead of `origin/feat/phase-1a-import` at `9d4991d`): the 1B branch was created
  from the 1A branch and all 1B work is uncommitted. PR #1 is still OPEN (head `9d4991d`).
- `CLAUDE.md` has staged and unstaged changes (the rewritten project instructions); left as is.
- Baseline before any Phase 1C change: `uv sync --locked` OK (52 packages), Ruff, format (59
  files) and mypy (51 files) clean, `pytest` 271 passed. Homebrew FFmpeg 9.0.2, VideoToolbox
  verified; `subtitles`/`ass`/`drawtext` still missing (irrelevant to 1C).
- Phase 1B implementation inspected (jobs, worker, media preparation, processing storage, UI):
  it matches the description above.

### Completed tasks

- 1C.1 Provider-neutral interface: `SpeechTranscriber` and `SpeechModelStore` protocols
  (`core/protocols.py`); domain models `TranscriptionOptions`, `TranscriptSegment`,
  `TranscriptWord`, `EngineTranscription`, `Transcript`, `StoredSegment`,
  `TranscriptSearchHit`, `SpeechModelSpec`, `ModelStatus` (`core/models.py`); language list
  (`core/languages.py`, checked against the engine); validation and normalisation of engine
  output (`core/transcript.py`). Language: automatic detection or any of the 100 Whisper codes;
  word timestamps when the engine provides them.
- 1C.2 Local engine: faster-whisper 1.2.1 adapter (`adapters/faster_whisper.py`), CPU int8,
  lazy import, cached model, cancellation and time limit between segments, clear errors for a
  missing package, damaged model or inference failure. Model catalog pinned to Hugging Face
  revisions with sizes and SHA-256 (`adapters/model_store.py`); explicit, verified downloads
  with free-space check, progress and cancellation; configurable default model (D15, D16, D18).
  Benchmark script `scripts/benchmark_transcription.py`.
- 1C.3 Persistence and exports: migration `0004_transcripts` (transcripts, segments, words,
  FTS5 search with triggers); `storage/transcripts.py` (atomic save with ownership check,
  reuse/replace by parameter hash, one current transcript per video, search); exports SRT, VTT,
  TXT and JSON (`services/subtitles.py`) (D17).
- Service `services/transcription.py`: checks, reuse of the Phase 1B WAV (regenerated when
  missing or damaged), WAV header validation, progress, normalisation, storage.
- Jobs and worker: `transcribe_video` and `download_model` job kinds with de-duplication,
  progress, cancellation and the existing ownership/recovery rules.
- UI: new **Transcripts** page (models with sizes and downloads, transcribe with model and
  language, progress and cancel, failure and retry hint, transcript versions, segment and word
  tables, four downloads, search); **Transcript** column in the Library; **Transcribed** count
  on the Overview; new job kinds on the Jobs page.
- CLI: `models [list|download|verify]`, `transcribe`, `transcript [--format] [--save]`,
  `search`; `check` reports the engine and installed models.
- Settings: `IFTYEDITS_TRANSCRIPTION_{MODEL,LANGUAGE,COMPUTE_TYPE,CPU_THREADS,BEAM_SIZE,VAD,
  WORD_TIMESTAMPS,TIMEOUT_S}` (`.env.example` updated).

### Acceptance criteria

| Criterion | Evidence |
|---|---|
| A user can transcribe an imported video locally | Real faster-whisper `tiny`: `test_real_model_transcribes_speech` (opt-in, passed); manual UI run below (Transcripts page → Transcribe → transcript shown); `test_transcription_job_succeeds`, `test_transcribe_button_queues_a_job` |
| Transcript and timestamps persist | `test_save_and_read_back`, `test_transcribes_and_stores`, `test_same_parameters_replace_other_parameters_add`, `test_constraints_reject_invalid_timings`, `test_normalize_*`; real-model test checks every segment and word lies inside the audio |
| Search works | `test_search_matching_rules`, `test_search_only_uses_current_transcripts`, `test_deleting_video_cascades_and_cleans_search`, `test_transcript_viewer_downloads_and_search`, CLI `test_transcript_print_save_and_search`; manual UI search below |
| SRT/VTT exports are valid | `test_srt_is_well_formed`, `test_vtt_is_well_formed_and_escaped`; FFmpeg's own demuxers read both (`subrip`, `webvtt`, cue counts match) in `test_transcription_uses_prepared_audio_and_preserves_original` |
| Model failures and missing models are clearly explained | `test_missing_and_unknown_models_are_explained`, `test_missing_model_fails_with_instructions`, `test_load_failure_is_explained`, `test_inference_failure_is_wrapped`, `test_missing_package_is_explained`, `test_bad_downloads_are_discarded`, `test_network_errors_are_explained`; a real truncated download of `small` failed with "model.bin of model small is incomplete (11669790 of 483546902 bytes). Try again." and left nothing behind |
| Benchmark results are documented | D16: `tiny` and `base`, CPU threads 0/4/8, CPU vs experimental MPS. **Partial**: `small` and larger models and mlx-whisper not measured (bandwidth) |

Other required behaviour: cancellation (`test_cancelling_a_running_transcription`,
`test_cancellation_stores_nothing`, `test_cancellation_between_segments`,
`test_cancelled_download_leaves_nothing`), lost ownership (`test_lost_ownership_stores_nothing`,
`test_save_requires_ownership`), retry (`test_engine_error_fails_job_and_retry_succeeds`),
no audio (`test_video_without_audio_is_refused`, unit and FFmpeg), corrupt or wrong-format audio
(`test_corrupt_or_wrong_audio_is_refused`), damaged WAV regenerated from the original and source
hashes unchanged (`test_transcription_uses_prepared_audio_and_preserves_original`), silence and
zero-length audio (`test_silence_gives_an_empty_transcript_without_language`,
`test_zero_length_audio_skips_the_engine`), malformed segments
(`test_malformed_engine_segments_are_dropped`), timeout (`test_deadline`).

### Files

New: `src/iftyedits/core/{transcript,languages}.py`,
`src/iftyedits/adapters/{faster_whisper,model_store}.py`,
`src/iftyedits/services/{transcription,subtitles}.py`, `src/iftyedits/storage/transcripts.py`,
`src/iftyedits/storage/migrations/0004_transcripts.sql`, `app/views/transcripts.py`,
`scripts/benchmark_transcription.py`, `tests/transcription_fakes.py`,
`tests/unit/test_{transcript_core,transcripts_db,model_store,transcription_service,worker_transcription,cli_transcription,ui_transcripts,faster_whisper_adapter}.py`,
`tests/integration/test_transcription_ffmpeg.py`.

Modified: `pyproject.toml` and `uv.lock` (faster-whisper, `model` marker, mypy override),
`.env.example`, `src/iftyedits/{cli,config}.py`, `core/{models,errors,protocols}.py`,
`pipeline/{jobs,worker}.py`, `storage/processing.py` (shared `assert_job_owned`),
`ui/formatting.py`, `app/Home.py`, `app/views/{library,overview,jobs}.py`,
`scripts/check_env.py`, `tests/unit/test_processing_db.py` and
`tests/integration/test_import_ffmpeg.py` (expected schema version 3 changed to 4), and
`README.md`, `docs/{ROADMAP,PROGRESS,DECISIONS,TESTING,USER_GUIDE}.md`.

### Dependencies

- `faster-whisper>=1.2.1` (runtime; resolved 1.2.1). Brings `ctranslate2` 4.9.0, `tokenizers`,
  `onnxruntime` 1.32.0, `av` 19.0.2, `huggingface-hub`, `hf-xet`, `tqdm` and their
  dependencies (68 packages in `uv.lock`, up from 52). MIT-licensed engine and weights. Why:
  D15.

### Commands and results

Local, 2026-11-21, M1 Max, macOS 26.2, FFmpeg 9.0.2, faster-whisper 1.2.1, CTranslate2 4.9.0:

```text
uv sync --locked                             Checked 66 packages
uv lock --check                              Resolved 68 packages
uv run ruff check .                          All checks passed!
uv run ruff format --check .                 78 files already formatted
uv run mypy                                  Success: no issues found in 70 source files
uv run pytest                                363 passed, 1 skipped (the opt-in model test)
uv run pytest -m "not ffmpeg and not slow"   336 passed
IFTYEDITS_REQUIRE_FFMPEG=1 uv run pytest -m "ffmpeg or slow"   27 passed, 1 skipped
IFTYEDITS_RUN_MODEL_TESTS=1 uv run pytest -m model             1 passed (model tiny)
uv run python scripts/check_env.py           OK (faster-whisper 1.2.1, ctranslate2 4.9.0)
```

Phase 1C added 93 tests (364 collected, up from 271). All 271 earlier tests still pass; two
of them assert the schema version and now expect 4 instead of 3.

The real-model test found a real incompatibility: faster-whisper 1.2.1 decodes files with
`av.open(..., metadata_errors=...)`, which PyAV 19.0.2 rejects. The adapter now decodes the
WAV itself and passes a float32 array (D15).

Manual end-to-end run (scratch data and models folders, not the repository's `data/`): a
10.8 s video with synthesised speech and a silent clip were imported and prepared by the
worker; `tiny` and `base` were downloaded through the app (the `tiny` download was started
with the UI's Download button) and verified (`models verify`: OK). On the Transcripts page,
Transcribe queued job 6, the worker ran it and the page refreshed to show 4 segments, 33
words, English (99%), with Start/End times; the silent clip showed "This video has no audio
track". Search for "money" in All videos highlighted the match at 0:07.860.
`transcript 1 --format srt` printed valid cues, `check` reported schema v4 and the installed
models, and `show 1 --verify` reported `integrity OK` with the same SHA-256 as the source file.

Owner verification on real data (2026-11-21): the owner imported a real 15:06 commentary
video through the app's Import page and transcribed it with `tiny` on the Transcripts page.
Result: 163 segments, 2,905 words, English (100%), 28.2 s processing (32.2x real time).
`tiny` mistakes were visible (for example "Grand Peft Auto", "GGA" for GTA); `small` could
not be downloaded on the owner's network at the time.

### Known limitations

- CPU only. CTranslate2's experimental Metal (`mps`) device was measured slower than CPU int8
  for `tiny` and `base` and is not used; no GPU acceleration is claimed.
- mlx-whisper was not benchmarked (D15); larger models were not benchmarked (D16).
- One language per transcript; code-switching is transcribed in the detected language. No
  speaker separation.
- Cancellation and the time limit take effect between segments; one long segment cannot be
  interrupted.
- FTS5 `unicode61` search does not segment Chinese, Japanese or Thai text.
- Downloads cannot resume. Installed-model checks compare file sizes; `models verify` re-hashes.
- Upgrading faster-whisper does not invalidate stored transcripts (the engine version is
  recorded, but not part of the reuse key).
- Transcripts of a deleted video are removed with it (cascade); videos cannot be deleted from
  the app yet.

### Remaining work

- Owner review of the Phase 1B and 1C diff; decide how to commit it relative to PR #1.
- Benchmark `small` (the default) and preferably `large-v3-turbo` with
  `scripts/benchmark_transcription.py`, ideally on a real recording with a hand-checked
  reference; update D16 and, if needed, the default model.
- Optional: compare mlx-whisper in a throwaway environment (D15).
- CI run: the lock now includes faster-whisper and its wheels for macOS and Linux.

### Next recommended task

After review: download `small` (`uv run iftyedits models download small`), run the benchmark
and record it in D16, then commit 1B/1C and get CI green. Phase 2A (content signals) only
after that.

---

## Phase 2 — Clip Intelligence (2A signals, 2B candidates, 2C scoring)

**Status:** COMPLETE locally against the Phase 2 definition of done; owner review, push and merge still pending (nothing pushed). Deferred items are listed below. Branch `feat/phase-2-clip-intelligence` (created from
`feat/phase-1b-media` at `c1e4e6d`, the local commit of Phases 1B and 1C).

### Audit at the start of Phase 2 (2026-11-21)

- Phases 1B and 1C were uncommitted; with the owner's approval they were committed locally
  as `c1e4e6d` on `feat/phase-1b-media` (with the staged CLAUDE.md). Nothing was pushed.
- Baseline before Phase 2: `uv sync --locked` OK, Ruff and format clean, mypy clean,
  pytest 363 passed and 1 opt-in real-model test skipped.

### Milestones

- [x] 2A content signals: sentence rebuilding, transcript, audio and scene signals, with
  unit and FFmpeg tests.
- [x] 2B candidate generation: anchor, topic-block and thought-start proposals with
  sentence-aligned, scene-snapped boundaries and duplicate merging.
- [x] 2C scoring and ranking (`core/scoring.py`)
- [x] Persistence (migration 0005, `storage/clips.py`) and service (`services/clip_analysis.py`)
- [x] Job kind `analyze_clips`, worker execution, progress, cancellation, idempotent retry
- [x] CLI (`analyze`, `clips ...`) and the Clips page, plus Library and Overview columns
- [x] Documentation (ROADMAP, DECISIONS D19 to D21, USER_GUIDE, TESTING, README)

### Local commits on `feat/phase-2-clip-intelligence` (none pushed)

`2fa35a7` 2A signals, `dd55d83` and `dd99d7e` 2B candidates, `b92c8d9` 2C scoring,
`2429cc9` persistence and service, `86ad555` job and worker, `52faf48` Clips page, CLI and
display helpers, then the documentation commit that follows them.

### Verification (2026-11-22)

- `uv sync --locked`, `ruff check`, `ruff format --check` and `mypy` (93 source files) clean.
- `IFTYEDITS_REQUIRE_FFMPEG=1 uv run pytest`: 483 passed, 1 skipped (the opt-in real-model
  test, `IFTYEDITS_RUN_MODEL_TESTS`). Clip-specific tests: signals, candidates, scoring,
  storage, service, worker, CLI, UI helpers and page (AppTest), plus FFmpeg scene tests.
- Dashboard started headless on 127.0.0.1 (health `ok`).
- Real-media smoke test in a scratch folder (never `data/`): a generated 90 s H.264 video was
  imported and prepared by the real worker and FFmpeg (audio, proxy, thumbnail), then
  analysed through the CLI and worker. It produced 3 suggestions from 16 signals. After
  favoriting the top one, re-analysis re-ranked it (best score 72 to 81). **Limitation:** the
  transcript in that run was a scripted fixture, not a real Whisper transcript, because no
  speech model is installed; transcription itself was verified in Phase 1C.

### Limitations and deferred work

- Not implemented: face detection (2A.3), speaker separation, optional language-model
  assistance (2B.3), preview playback and a boundary-adjust screen (database fields exist).
- Wording cues are English only. Scores are algorithmic recommendations, not predictions.
- Suggestion quality on real long-form speech is not yet benchmarked by the owner.

### Next recommended task

Owner review of the Phase 2 diff and a try on a real transcript (`uv run iftyedits ui`,
Clips page). Then Phase 3A (vertical reframing), which can use `ClipCandidate.effective_start_s`
and `effective_end_s` as its input.

---

## Phase 2 stabilization (2026-11-22)

Triggered by a real-world run on the GTA 6 video. Branch `feat/phase-2-clip-intelligence`.

### Root causes

- **`ImportError: ANALYZE_CLIPS` / `ClipAnalysisError`:** not a code defect. `iftyedits ui`
  (dashboard and worker, pid 67645 onward) was started at 23:19, before the Phase 2 code was on
  disk. Streamlit reloads page scripts but not already imported library modules, so the
  running process kept the old `pipeline.jobs` and `core.errors`. Both names exist on the
  branch (`jobs.py:31`, `errors.py:93`). Fix: restart the app. A test now imports every name the
  pages use.
- **`No video with id 1` / `No videos imported yet`:** same database, no mismatch. The CLI
  command ran at about 23:19, before the video was imported at 23:38. Both the CLI and the
  pages use `Settings.from_env()`; `check` showed the same `data/db/iftyedits.sqlite`. The
  one real hazard is documented: relative paths resolve against the current directory, so a
  CLI run from another folder opens (and creates) a different, empty `data/`.
- **Duplicate `transcribe_video` jobs:** job 4 was a second click; it was reused
  (`Reused existing tiny transcript`) in 0.05 s, as designed.
- **Job 5 (`download_model` small):** not stuck. It is a live third attempt, heartbeating, in
  a `.download-small-*` staging folder, left alone. The earlier failures were CLI downloads.

### Changes

- `adapters/model_store.py`: retry up to 4 times with `Range` resume, re-hash the partial
  file, restart when the server ignores `Range`, treat `IncompleteRead` and other `OSError`s
  as transient (they used to escape as raw tracebacks). Never marks a partial model installed.
- Tests: `tests/unit/test_model_store.py` (resume, ignored range, give-up, 5xx versus 404),
  `tests/unit/test_ui_pages_consistency.py` (every page runs, every imported name exists, job
  kinds and clip errors importable, CLI and pages share a database, late import visible).

### Real GTA 6 validation

Real transcript (tiny, 163 segments, 2,905 words), real 15:06 video, real data folder, no
fixture. Result: 168 signals, 49 proposals, 20 suggestions, scores 45 to 63, analysis 9.8 s.
Boundaries land on sentence edges and every clip is 13 to 61 s. Known weaknesses found: the
closing "like and subscribe" outro ranks #5 and the host's intro line anchors #4 (no
intro/outro/call-to-action detection yet), and "Emotional moment" or "Funny moment" labels
fire on commentary wording in a gameplay breakdown. Strength and weakness lines can show a
component's detail text (for example "Weak start") under Strengths when its score is high.
Suggested follow-up: a boilerplate/CTA penalty with a `SCORING_VERSION` bump.



### Scoring quality pass (2026-11-22)

Versions bumped to scoring 2, signals 2, candidates 2 (see D23). New `core/signals.py`
boilerplate and affect gating, `core/candidates.py` edge rules, `core/scoring.py` penalty and
strength/weakness separation; new `tests/unit/test_scoring_quality.py` (about 45 tests).

Real GTA 6 re-analysis (analysis 3; analysis 1 kept as the old v1 result, 17 suggestions):
the old #5 outro ("If you liked this video, click like", 61.6) is now rank 16 of 17 at 33.3 with
"Channel boilerplate" as its first weakness; the intro-anchored clip no longer starts on the
intro sentence (60.3, a mid-video handover, still rank 5); the "disgusting" false emotional clip
is gone; the 10:26-11:05 Q&A stays 63.0 and the "Oh my god" clip 60.8. Remaining limits are in D23.

Next recommended task: owner review of the re-ranked clips, then Phase 3A (not started).

---

## Phase 3 — Short editing, captions, preview and export (2026-11-22)

### Completed tasks
- Edit config model, validation and crop geometry (`core/shorts.py`); caption cue building with
  clip-relative timing and honest timing kinds (`core/captions.py`).
- Pillow caption renderer (`adapters/caption_render.py`); FFmpeg render, verification and unique
  output naming (`adapters/short_render.py`); `short_projects` and `short_renders` tables
  (migration `0006`, `storage/shorts.py`); `ShortService`; `RENDER_SHORT` job with progress,
  duplicate prevention, cancel and stale-render recovery.
- Streamlit **Short editor** page (Trim, Framing, Captions, Look and sound, Output), live
  still preview, preview video, export, reset; "Edit as a Short" button on Clips.

### Commands and results
- `uv run ruff check .`: all checks passed. `uv run ruff format --check .`: 115 files formatted.
  `uv run mypy`: no issues in 107 source files.
- `IFTYEDITS_REQUIRE_FFMPEG=1 uv run pytest`: 640 passed, 1 skipped (opt-in real-model test).
- Real GTA 6 video, via the running app in a browser: clip 1 (Q&A, 10:26.3-11:05.0) exported to
  `data/exports/shorts/gta-6-gameplay-details-we-found_v1_10m26s-11m05s_65ce8991.mp4`; clip 3
  (13:06.4-13:47.1, Highlight captions, 0.8 s fade-in, loudness on) to
  `..._v1_13m06s-13m47s_6ea5b641.mp4`. Both: h264 yuv420p 1080x1920 30 fps, AAC 48 kHz stereo,
  duration equal to the clip (38.7 s, 40.7 s), clean full decode; clip 3 measured -16.2 LUFS.
  A second Export click while running was refused ("The same request is already running").

### Known limitations
- Streamlit resets the active tab after a rerun that rebuilds the page.
- Single-pass loudnorm; HDR sources are not tone-mapped; word timing is only as good as the
  transcript (the `tiny` model is rough).
- Preview is a rendered 540x960 clip plus a live still, not a scrubbing player.
- No CLI command for Short export yet.

### Next recommended task
Phase 4 metadata (titles, descriptions, tags) or batch export.

## Phase 4A — Link ingestion, one-click production, studio interface (2026-11-22)

### Completed tasks
- YouTube link ingestion: `core/sources.py` (URL parsing), `adapters/ytdlp.py` (subprocess,
  timeouts, no cookies), `services/url_ingest.py`, `storage/video_urls.py` and migration `0007`
  (`video_urls`), `IngestService.import_download`. Repeat links reuse the stored video.
- `produce_video` and `fetch_url` jobs, `ProductionService` (idempotent stages, per-clip
  isolation, serialised renders, cancel between steps), CLI `fetch` and `produce`.
- Auto-framing (`core/framing.py`, `adapters/framing.py`): steady per-clip crop from image
  detail, centre fallback, manual crops never overridden, "Auto-frame" button in the editor.
- Caption presets `impact` and `studio` with safe-area tests.
- Dark theme, `ui/theme.py`, Overview, Import (YouTube and local tabs), Getting started,
  Exports pages; Jobs production summary; Library "Produce Shorts" button; dismissable welcome
  (`services/preferences.py`).
- Docs: D25, README, USER_GUIDE, TESTING, ROADMAP, `.env.example`.

### Commands and results
- `uv run ruff check .`: all checks passed. `uv run ruff format --check .`: 134 files formatted.
  `uv run mypy`: no issues in 126 source files.
- `IFTYEDITS_REQUIRE_FFMPEG=1 uv run pytest`: 732 passed, 1 skipped (opt-in real-model test),
  after updating one stale expectation (`schema v6` to `schema v7`, migration 0007).
- Browser (built-in, 1280x800): every page (Overview, Getting started, Import, Library,
  Transcripts, Clips, Short editor, Exports, Jobs) loaded with no Streamlit exception; the
  only console errors were 404s for Streamlit's own deep-link health probes.
- Real media: `iftyedits produce 1 --clips 3 --captions impact` on the GTA 6 video through the
  running worker: job succeeded, 3 of 3 Shorts; clip 1 reused the earlier export, two new files
  in `data/exports/shorts/gta-6-gameplay-details-we-found-v1/` (24.5 s and 40.7 s), both h264
  yuv420p 1080x1920 with AAC and a clean full decode. No orphan streamlit, worker or ffmpeg
  processes after shutdown.
- Not tested: a real YouTube download (no network test in CI, and no link was used).

### Known limitations
- Auto-framing is an image-detail heuristic, one position per clip; no face or speaker tracking.
- No emphasis-word captions. Scoring was already componentised and was not changed.
- Link downloads depend on yt-dlp and YouTube; restricted videos fail with a message.

### Next recommended task
SEO metadata (titles, descriptions, tags) and the safety review, then optional upload with
explicit approval.

## Phase 4B — Clip quality, moving crop, caption emphasis, onboarding (2026-11-22)

### Completed tasks
- Scoring v3 with a density component; selection policy (count, length, gap, near-duplicates,
  never pad); review-only production (`--review`, `--min-length`, `--max-length`).
- Time-varying crop (`crop_path`) from `ShortService.suggest_path`, smoothed with dead zone, speed
  limit and scene-cut jumps; rendered by an FFmpeg `crop` expression; editor shows the active
  framing mode and keeps the manual slider authoritative.
- Caption emphasis (key words coloured), four new presets, bold toggle.
- Clips page: best-match cards with thumbnails, reasons and warnings; Getting started progress
  tracker, score and troubleshooting sections; Jobs "Retry" for failed or cancelled productions.
- Real URL test: metadata and download of a CC-BY video (see D26).
- Docs: D26, README, USER_GUIDE, TESTING, ROADMAP.

### Known limitations
- The crop follows image detail, not faces or speakers (no face model available offline; D26).
- Analyses stored before scoring v3 show generic card reasons until re-analysed.
- Narrow screens: editor metric values truncate long time ranges.
- Downloaded Shorts sources may be AV1; the local FFmpeg decoded it, but speed was not benchmarked.

### Next recommended task
SEO metadata and the safety review, then optional upload with explicit approval.

## Phase 4C — Production QA and hardening (2026-11-22)

Status: ACCEPTED WITH A DOCUMENTED GAP (owner decision, 2026-11-22). Details are in [PHASE_4C_AUDIT.md](PHASE_4C_AUDIT.md).

Done: false-success fix (P1); reply-opening fix and `CANDIDATES_VERSION` 3; editor range fix;
yt-dlp cancel watcher (P2); two-speaker window dwell rule (P2); tie-break centring; Library
wrap fix; production reliability tests (cancel, kill, disk, concurrency, partial failure,
recovery); caption matrix (8 transcripts x 10 presets); reframing matrix; synthetic media
validation (noisy, Spanish, German, slides-like, sports-like); narrow-width audit of all nine
pages; performance, log and error-handling reviews.

Gates: ruff, format and mypy clean. `IFTYEDITS_REQUIRE_FFMPEG=1 uv run pytest`: 1015 passed,
1 skipped.

Gap: Entertainment quality and real-world multilingual performance are not yet fully validated. All speech tests so far used synthetic voices (Spanish and German included) and generated video; no real podcast, sports, slides, noisy-recording or multilingual footage has been run. Clip suggestions are scored by explainable signals, not by how entertaining a clip is.
Real-media validation is a mandatory pre-release requirement (Phase 9).
Known limitation: fast sideways action can leave the 9:16 window.

Next: Phase 5, UI/UX modernization.
Never mark a phase COMPLETE until all its acceptance criteria are verified.

## Phase 5 (UI) — UI/UX modernization (2026-11-22)

Status: IMPLEMENTED, awaiting owner review. Nothing committed.

Done:
- Nine sidebar entries came from nine `st.Page` registrations in `app/Home.py`. They are now
  eight, in workflow order, with Material icons and a brand block: Dashboard, Create Shorts,
  My Videos (Library + Transcripts tabs), Clip Editor (Review candidates / Edit Short),
  Finished Shorts, Processing Queue, Settings, Guides & Help. Every earlier view script still
  runs unchanged inside its section, so no capability was removed.
- `ui/chrome.py` (the one `ui` module that imports Streamlit): embedded headings, `halt()` (a
  `st.stop()` that ends only the current view inside a section) and `run_view()`.
- `services/journey.py`: read-only seven-step progress of the newest video; `theme.journey` draws it
  on Dashboard, Create Shorts and Guides & Help.
- Dashboard quick actions; Finished Shorts gallery (cards, on-demand video preview limited to the
  exports folder, file location); Processing Queue status counts; Settings page; guide text
  renamed. Clips "Edit as a Short" uses an `on_click` callback inside the Clip Editor.
- Theme: scoped CSS only (journey, brand, gallery card, empty state, wrapping code blocks).
- Dependencies: none added. Streamlit components plus CSS cover the design; third-party
  component libraries were not adopted (extra dependency and breakage risk, no feature needed).

Results: ruff, format and mypy clean; `IFTYEDITS_REQUIRE_FFMPEG=1 uv run pytest`: 1037 passed,
1 skipped (new: `tests/unit/test_ui_phase5.py`; two wording assertions updated, none weakened).
Browser (isolated library, never `data/`): all eight pages at 390 px have page width 390 with no
horizontal scroll and no Streamlit exception; the gallery Preview plays; Clips to Edit Short
hand-off switches step; server log has no errors.

Known limitations:
- Data tables scroll sideways inside their own box at 390 px (the page itself does not).
- Browser console shows 404s for expired Streamlit media after reloads; harmless, not investigated.
- Settings is read-only: values change through environment variables or `.env`.
- Service error messages still name old page titles in a few places (for example "Clips page").
- Real-media validation limits from Phase 4C still apply.

Next recommended: SEO metadata and the safety review (roadmap Phases 4 and 6). Acceptance:
titles, descriptions and tags generated and editable per Short; a rights and policy checklist the
user must confirm before any export is marked upload-ready; no upload without explicit approval.

## Phase 6 — Metadata, safety review, rights and upload readiness (2026-11-22)

Status: implemented, verified by the gates below, awaiting owner review. Uncommitted.

- 6A metadata engine, 6B upload package, 6C advisory review, 6D rights center, 6E readiness gate,
  6F interface (Clip Editor → Upload package; Finished Shorts hand-off; Settings AI tab), 6G
  persistence (migration 0008, additive) and tests, 6H docs: done. See docs/PUBLISHING.md.
- Gates: Ruff clean, format clean (158 files), mypy clean, `IFTYEDITS_REQUIRE_FFMPEG=1 uv run
  pytest -q`: 1114 passed, 1 skipped (the skip pre-dates this phase; Phase 5 had the same one).
- New tests: 41 core, 26 service, 8 UI. Two existing assertions updated from schema v7 to v8.
- Browser: isolated library, upload package page, saving a title, the Finished Shorts hand-off
  and a 390px audit of all 8 pages and 6 tabs showed no horizontal overflow. The full confirm
  flow was not driven in the browser; it is covered by service and AppTest tests.

Limitations: no real model was run (a fake `TextModel` only), so real output quality and the
live Ollama path are unverified; a non-local endpoint receives transcripts; the thumbnail is a
plan plus a real still, not a rendered image; review reads transcript text only; no YouTube
upload (out of scope); the review is advisory, not a policy or copyright guarantee. The browser
console showed two 404s on static assets, not investigated (Phase 5 noted the same).

Next: Phase 7, approved YouTube upload or analytics. Acceptance: explicit per-upload approval
tied to the confirmed fingerprint, private-by-default, OAuth tokens kept out of Git and logs,
no automatic publish or schedule, and tests with a fake uploader.

## Phase 6.9 — Validation pass (2026-11-22)

See docs/VALIDATION_PHASE_6_9.md. No provider is available (Ollama not installed), so live AI
quality is unvalidated. Added HTTP-level adapter tests and readiness/package tests (27 tests).
Fixed: the package exposed an absolute export path. 404s explained (deep-link health probes).
Gates: 1141 passed, 1 skipped; Ruff, format and mypy clean.

## Phase 6.10 — Hybrid AI providers: Claude + Ollama (2026-11-22)

Status: implemented and mock-tested; awaiting owner review. Uncommitted. See
docs/AI_PROVIDERS.md and docs/PHASE_6_10_VALIDATION.md.

- Claude adapter (`adapters/claude.py`, stdlib, no new dependency, D33), router
  (`adapters/ai_router.py`), usage accounting (`core/usage.py`, `storage/ai.py`, migration 0009),
  Settings → AI writing and review (provider, status, limits, usage), service labelling.
- Gates: Ruff clean, format clean, mypy clean (157 files), `IFTYEDITS_REQUIRE_FFMPEG=1 uv run
  pytest -q`: 1196 passed, 1 skipped (pre-existing real-model skip). 55 new tests.
- Not validated: any real Claude or Ollama call. No API key is configured and Ollama is not
  installed, so only stub-server and fake-model tests ran.

Next: owner adds `ANTHROPIC_API_KEY` to `.env`, then one controlled real call (see validation doc).

## Audit and stabilization (2026-11-22)

See docs/FULL_PROJECT_AUDIT.md, UI_AUDIT.md, END_TO_END_TESTING.md, GTA6_CLIPPING_EXPERIMENT.md.
Work committed locally on `phase/06-publishing-ai-providers`; GitHub push blocked (403, account
lacks write access). Added Claude/local connection tests and clearer statuses. One real Short
produced from a local file. No live AI call. Phase 6 code is complete; closing it still needs a live
provider check and a push.

## Phase 7 — Optional YouTube integration (2026-11-22)

Branch `phase/07-youtube-integration`. See docs/YOUTUBE.md. Implemented: OAuth (loopback + PKCE),
protected token file, channel lookup, resumable upload with resume and cancel, error/quota
classification, approval bound to a fingerprint, background job `upload_youtube`, migration 0010,
Upload package → YouTube tab, Settings → YouTube card, manual export unchanged.
Verified: 59 service/adapter tests and 4 UI tests against a local stub; browser check of the Settings
and YouTube tab (unconfigured and connected-but-not-ready states).
Not verified: any call to the real Google/YouTube API (no OAuth client file), the full approve and
upload flow in a browser, shadcn/ui (not compatible with Streamlit; not adopted).

### Phase 7 final QA pass (2026-11-22)

Browser-tested at desktop, tablet (768) and mobile (375) against the local stub (`scripts/dev_youtube_stub.py`):
Settings connect (state + PKCE accepted, token file 0600 in a 0700 dir), checklist confirm, exact
details screen, typed approval gating, progress to completion, mid-upload cancel, quota failure then
retry, duplicate guard, file changed after the draft (refused, nothing sent), channel changed after
the draft (refused, nothing sent). Mobile: all 9 pages no horizontal overflow, no exceptions.
Fixes found by that testing: the Upload package page jumped back to its first tab after any button
press (tabs now keep their selection); cancelling showed "Failed" and lost the retry button (now
"Cancelled by you" with a restart button); finished uploads showed fewer bytes than the file size;
client file / API hosts are now limited to Google or loopback. Added a five-step upload tracker and a
plain "what to do next" sentence. Console: the only 404s are Streamlit's `/<page>/_stcore/health` and
`host-config` probes on deep links (it retries at the root and gets 200); connection-refused entries
appear only while the server restarts. Neither is an app fault.
Still unverified: the real Google OAuth consent screen, token expiry in Testing mode, real quota
numbers, real upload. Phase 7 acceptance is met locally; real-Google confirmation is the open blocker.

## Startup safety and speech model (2026-11-27)

`iftyedits ui` no longer starts a worker when the port is taken (D35); `--start-worker` added.
`.env.example` uses the `small` speech model; existing transcripts are kept, and a new `small`
transcript becomes current only when a transcription actually runs. Claude support already existed
(Phase 6.10); it still needs `ANTHROPIC_API_KEY` and has not been tried against the real API.
Verified with unit tests and a start/stop check using real processes on scratch data.

## Release readiness pass (2026-11-27)

Verified on this Mac: full suite with FFmpeg 1305 passed, 1 skipped; the real-model test passed with
`tiny` and `small`; a clean clone installed from the lock file; import to captioned 1080x1920 export
ran on self-made speech with the source unchanged; missing FFmpeg, missing model, low disk and
corrupt media were refused with clear messages; OSV reported no known vulnerabilities for the 68
locked packages. Real Google: sign-in, channel read and token refresh worked; no upload yet.
Added `docs/RELEASE_CHECKLIST.md` and corrected worker hints in the UI. Open items are listed there.

## Face-aware cropping (2026-11-27, branch `feat/face-framing`)

The crop now follows faces when the YuNet model is installed (`iftyedits models download yunet`),
jumps at scene cuts and falls back to picture detail when a clip shows few faces (D36). The model
(227 KB, MIT) was downloaded with the owner's approval and matched its pinned SHA-256.

Verified on this Mac: full suite with FFmpeg 1328 passed, 1 skipped; Ruff, format and mypy clean;
**Auto-frame** ran in the browser on scratch data. Real-media check on one 15-minute gameplay
commentary video (scratch copy, `small` model): five Shorts exported in about 14 minutes while
the machine was heavily loaded by other work. Face framing applied to two of the five and kept
people in frame noticeably better on sampled frames; the other three showed too few faces and kept
detail framing. Existing Shorts keep their crop until **Auto-frame** is pressed.

Not verified: podcast, webcam, sports, slides, noisy and non-English footage; speaker switching in
a two-person shot. Not built: speaker detection, split-screen layouts, analytics (Phase 8, left
out of this round by the owner). The macOS CI failure on the Phase 7 pull request (two editor
page tests needed `ffprobe`) was fixed on that branch on 2026-11-27.

## Simpler interface and analytics (2026-11-27, branch `feat/face-framing`)

**Interface.** Everyday pages come first in the sidebar, housekeeping sits under **More**, and
details (workflow tracker, paths, filters, technical stream data) are folded into expanders.

**Analytics (Phase 8, D37).** New Analytics page and `iftyedits analytics` command; migration
`0011_analytics`; optional second Google permission for watch time and retention. Tests use a local
stub of Google's endpoints. Real Google analytics has not been tried: it needs the YouTube
Analytics API enabled and the owner's consent. Traffic sources and ranking tuning are not built.

Browser check on a scratch copy with the local Google stub (2026-11-27): all nine pages loaded
with no error boxes; at 375 px the Dashboard, Clip Editor, Finished Shorts and Analytics pages
did not scroll sideways; connect, follow a video, refresh, allow detailed analytics and refresh
again worked. The only console errors seen were 404s for Streamlit's `/<page>/_stcore/*` probes
on deep links, after which the root addresses answered. Two layout faults were fixed: the
details label overflowing Finished Shorts cards and a full-width video preview in the editor.

Real library: one GTA 6 Short (project 3) was re-framed with hand-set keyframes per scene,
lightly brightened, loudness-normalised and exported (render 9). Nothing was uploaded; the
rights record, checklist, audience and approval remain the owner's to complete. The automatic
face framing gave a good first position for that clip, but it missed two scene changes that have
no stored scene cut, so the keyframes were corrected by hand.

## Interface polish, batch export and traffic sources (2026-11-27, branch `feat/ui-polish`)

**Interface (D38).** Dashboard shows running work with progress bars. Videos are named by title
instead of file name or id. Finished Shorts shows one card per Short with a picture, opens the
preview over the page and keeps older versions behind a switch. Review candidates opens on a video
that has a transcript and can start a missing transcription itself. The upload package says which
tab to open next. Streamlit's Deploy button is hidden.

**Batch export.** **Export favourites** queues one export per favourite clip; one failure does not
stop the others.

**Traffic sources.** With detailed analytics allowed, a refresh also stores where views came from
(migration `0012_traffic_sources`).

Verified on this Mac: full suite with FFmpeg 1395 passed, 1 skipped; Ruff, format and mypy clean.
Browser check on scratch data with seeded analytics: the main screens worked, and at 375 px no
page scrolled sideways or showed an error box. Not verified: real Google analytics or traffic
sources, a real upload, a real AI model. Not built: ranking tuning from performance data and
speaker detection.

Applied to the owner's checkout on 2026-11-28 with the queue idle; database backed up to
`data/db/backups/` and migrated to version 12.

## Hindi captions and caption style (2026-11-28)

**Fault.** Hindi captions rendered as empty boxes on the three Shorts exported from a Hindi video.

**Fix (D39).** Devanagari text uses a Devanagari system font and Raqm shaping. FriBiDi 1.0.18 was
installed with Homebrew (owner approved); `iftyedits` restarts itself once so Python can load it.
Without it, captioned Hindi renders are refused with instructions.

**Second fault found.** One-click production lost the chosen caption style whenever automatic
framing saved the crop. Fixed with a regression test.

The three Shorts were exported again in the chosen Boxed style; one frame of each shows correct
Hindi letters. Earlier exports were kept. Full suite with FFmpeg and shaping: 1405 passed, 1
skipped. Not verified: the caption wording (speech recognition with `small` makes mistakes, so
proofread before upload), other Indic scripts (still not supported) and right-to-left word order.

## Roman captions for Hindi and Urdu (2026-11-28)

The owner asked for English letters only. Hindi and Urdu speech is now shown in Roman letters
(D40). The three Shorts were exported again; their caption text has no Hindi or Urdu characters,
and one frame of each was checked. Full suite with FFmpeg and shaping: 1422 passed, 1 skipped.
Not done: better recognition. The `small` model mishears many words in this video; a larger or
Hinglish model needs the owner's approval to download. Urdu detection was tested with a fake
engine only.

### `large-v3-turbo` trial (2026-11-28)

Downloaded with the owner's approval and verified. The full 29.5-minute video transcribed in about
20 minutes. Compared on the three Short ranges: some sentences read better, but it found about half
the words in two clips, kept one caption on screen for 17 seconds and invented a few foreign
characters. Other settings on those ranges did not give a clearly better result. The `small`
transcript was made current again and the Shorts exported from it; the turbo transcript is kept
(Transcripts, **Version**). Added: removal of broken and non-Latin characters from Hindi
transcripts. Full suite before the last line-wrap change: 1424 passed, 1 skipped.

## Caption freeze fix and clean install (2026-11-28)

A word reported as very long can no longer keep a caption on screen past 6.5 seconds. Full suite
with FFmpeg and shaping: 1425 passed, 1 skipped. A fresh clone of commit `4bce302` installed with
`uv sync --locked` and passed `iftyedits check` (schema 12). Still open: owner-approved real upload,
real Google analytics, a real AI provider run, real-media review, better Hindi recognition, merge of
the pull requests.

## One-screen upload (2026-11-28)

Added the **Upload** page, **Upload to YouTube** on gallery cards, drafted upload text and
`approve_shown` (D41). Checkbox sentences now wrap instead of being cut off. Checked in a browser
against a local stub of Google on scratch data: one approval, worker upload, shown as private;
375 px without sideways scrolling. **Not verified with real Google**: no real upload was made.

## Whole-picture layout (2026-11-28)

Fixed Shorts of gaming videos showing only the creator's face (D42): new *whole picture* layout in
rendering, one-click production, Clip Editor and `produce --layout`. Full suite with FFmpeg and
shaping: 1526 passed, 1 skipped; Ruff, format and mypy clean. On the real GTA video the face camera
box was found for all three Shorts and they were exported again; earlier exports are kept. Not
verified: other creators' layouts, a camera that moves or changes size during a clip.

## Split layout and English captions (2026-11-28)

After owner feedback on D42 (D43): face camera on top and game below filling the screen, camera
shown once; local English translation for captions, in one-click production, the Clip Editor and
`produce --caption-language`. The three GTA Shorts were exported again; earlier exports are kept.
Translation quality was only read on those three clips and contains mistakes. Not verified: other
creators' layouts, a camera that moves during a clip.

## Enlarged face camera kept out of the game panel (2026-11-28)

Fixed the strip of the face camera at the right edge of the game panel when the camera is enlarged
(D44). Full suite with FFmpeg and shaping: 1716 passed, 1 skipped; Ruff, format and mypy clean.
The three GTA Shorts were exported again; they decode without errors and frames sampled three
times per second showed no camera in the game panel. Earlier exports are kept. Not verified: other
creators' layouts, a camera that moves to another place.

## IftyClips: long streams, Claude, simpler screens (2026-11-28)

Added best-parts download for long videos (D45), Claude ranking, subtitles and upload text (D46),
and the Home page, four-page sidebar and YouTube-like Upload page (D47). Full suite with FFmpeg and
shaping: 1755 passed, 1 skipped; Ruff, format and mypy clean. Home, Upload and the sidebar were
checked in a browser at desktop width, Home and the sidebar at 375 px. **Not verified:** the real
Claude API (no key), a real section download and join from YouTube, and a real upload.

## Free Gemini option (2026-11-28)

Gemini can be connected through `.env` (D48). **Not verified** against Google's live service.
A live trial on sample text succeeded with `gemini-3.6-flash` (D49). Not tried on a real video.

## Toast errors and option previews (2026-11-28)

Errors are now notifications and Home previews layouts and subtitle styles (D50). Checked in a
browser at desktop width and 375 px. The first real best-parts download of a long stream was seen
running; its result was not checked yet.

## Delete videos and Shorts (2026-11-28)

Videos (some, all, or chosen by link) and single Shorts can be moved to the Trash from Home and My
Shorts (D51). Checked in a browser on a throwaway library, at desktop width (a video by link) and
375 px (one Short); deletion was not run on the real library.

## Build-up, speaker camera, shorter editor, coloured toasts (2026-11-28)

Clips get a build-up and a complete ending and stronger upload text (D52). The talking person's
camera goes on top with the whole game beside it underneath, and Automatic is the default view
(D53). The editor is shorter and toasts are coloured by kind (D54). `IftyClips.command` starts the
app with a double-click.

Face search and speaker choice were run on the 14 clips of one real two-streamer video: the main
streamer was chosen in 13, and the one clip with a moving camera shows the whole picture. Editor,
Upload page and a red toast were checked in a browser on the real library. Full suite with FFmpeg:
1722 passed, 1 skipped (fewer than before because the split position setting and its test cases were removed); Ruff, format and mypy clean. **Not verified:** the new prompts and scene request against a real model, a new real
production end to end, other videos' camera layouts, and a real upload.

## Chosen moments, no second download, better picks (2026-11-28)

Home takes moments by time or by words said, for a new link or a stored video; a failed download
continues; a busy AI is asked again and a run without AI picks says so (D55).

Full suite with FFmpeg: 1776 passed, 1 skipped; Ruff, format and mypy clean. In a browser on the
real library, searching "mandy sink" listed the scenes with YouTube times, **Use** filled them and
a missing permission tick was refused. The same request was rendered by the real worker on a copy
of the library with AI off: one 90 s 1080x1920 Short with speaker, game and captions.
**Not verified:** fetching a section or resuming a download from real YouTube, the waits against
the real AI service, the replay graph on a real video, and the moment box's final button on the
real library.

## Fallback AI models (2026-11-29)

The free daily limit of `gemini-3.6-flash` (20 requests) had stopped AI upload text. Fallback
models and a reset-time message were added (D56).

Full suite with FFmpeg: 1793 passed, 1 skipped; Ruff, format and mypy clean. Against the real service the used-up model was passed over and `gemini-3.5-flash-lite` wrote
upload text for 7 Shorts. **Not verified:** the daily limits of the two lite models, the second
fallback, and the quality of the lite text (not reviewed by the owner).

## A different view for part of a Short (2026-11-29)

The Short editor can show a chosen stretch with another left-to-right position or as the whole
picture (D57).

Full suite with FFmpeg: 1818 passed, 1 skipped; Ruff, format and mypy clean. Rendered frames matched the expected view for all three usual
views on generated video. One 12-second render of a real video showed both kinds of change
(VideoToolbox, no captions). Checked in a browser: adding and moving a change on the real
library without saving. **Not verified:** the owner's own export of a changed Short.

## Thumbnails with the upload (2026-11-29)

The Upload page can make a thumbnail from a prompt, with suggestions, and send it with the upload
(D58): a free design drawn on this computer, or a paid Gemini picture when an image key is set.
Migration `0013`.

Full suite with FFmpeg: 1876 passed, 1 skipped; Ruff, format and mypy clean. The image model and
`thumbnails.set` were tested against local stand-ins only. **Not verified:** a paid Gemini picture
(no key with billing), setting a thumbnail on the real channel (including whether it is verified),
and the owner's judgement of the designs.

## Live editor preview (2026-11-29)

The owner reported that view changes did not show in the preview and that the preview video sat
under the export. The preview now follows the edited stretch, has a heading naming the view, shows
the yellow box for every cut view, comes first on a phone, and stays on screen when the controls
are longer than it. **Preview video** is listed above **Your Short**, and an out-of-date video says
so. Also fixed: opening the database from the app and the worker at once could report a failed
migration ("duplicate column name") although it had been applied.

Full suite with FFmpeg: 1879 passed, 1 skipped; Ruff, format and mypy clean. Checked in a browser on the real
library without saving (desktop and 375 px). Sliders update on release, not while dragging.

## Side-by-side videos and time frame slider (2026-11-29)

The preview video and the exported Short are shown side by side, also on a narrow window. Each view
change has a two-ended **Time frame** slider beside its seconds, and the preview shows the end that
was moved.

The live preview also has **Play video**: it renders a preview of the unsaved settings and a new
one after each change, cancelling the one made for older settings. Fixed on the way: a model answer
with every subtitle line empty was saved as the translation, so the video had no captions; it now
falls back to the translation on this Mac, and such a saved file is translated again.

Full suite with FFmpeg: 1885 passed, 1 skipped; Ruff, format and mypy clean. Checked in a browser on the real
library without saving (desktop; side-by-side videos also at 375 px).

## Shorter Upload page and own thumbnails (2026-11-29)

The Upload page now asks only what YouTube asks; the rights questions and review boxes are replaced
by one sentence beside **Approve and upload** (D59). An outdated export can be redone there. The
thumbnail box takes the owner's own picture by file choice, drag or paste.

Full suite with FFmpeg: 1899 passed, 1 skipped; Ruff, format and mypy clean. Checked in a browser
on the real library: pasting a picture adds and selects it (the test picture was deleted
afterwards), **Export it now** made a current export, and **Approve and upload** became available.
It was not pressed; no real upload or thumbnail has been sent. Choosing a file through the upload
button was tested only with Streamlit's test runner.

## Public uploads (2026-11-29)

The owner can choose **Public** for an upload; Private stays preselected (D60).

Uploads can be limited to one channel with `IFTYEDITS_YOUTUBE_CHANNEL_ID` (D61): the first upload
went to another channel than the owner's.

Reconnecting or disconnecting now makes the Upload page read the channel again.

Full suite with FFmpeg: 1906 passed, 1 skipped; Ruff, format and mypy clean. After the channel
cache fix, one test was added and the 133 upload and YouTube tests passed. The channel block was
seen working in the browser. No Public upload and no upload to the IftyEdits channel has been made:
the sign-in still points to another channel.

## No length limits and wider moment picking (2026-11-29)

Length and size limits are off by default, long videos give up to 48 parts chosen from the replay
graph and loudness, and the AI judges up to 120 moments in two requests (D62). Tested with fake
downloaders and models only: no real long stream has been produced since this change.

Full suite with FFmpeg: 1923 passed, 1 skipped and 1 failed, a test that expected a 99 h video to
be refused by default. It now sets the limit, and one test checks the video is accepted without
it. Its file and the highlight tests then passed (66); the full suite was not repeated.

## Stricter picking, joined Shorts, reach and What to Clip (2026-11-29)

Stricter AI scoring with a final round and a score floor; Shorts joined from several moments
(D63). New Analytics tabs **Reach** and **Best upload time**, the previous page as **Videos**, a
new **What to Clip** page and migration `0014_reach_research.sql` (D64).

Reach, upload time and research are tested with a fake client only; no real YouTube refresh or
search has been verified. Joining is tested with FFmpeg on generated media; no real AI picking run
has been made since the change.

## TikTok view on Upload (2026-11-29)

The Upload page prepares a Short for posting on TikTok by hand (D65). Tested with Streamlit's test
runner; no real TikTok post has been made.

## Remote access with Tailscale (2026-12-04)

Tailscale Serve gives the dashboard a private address (D66). Checked from the Mac: the page, health
check, script files tried and the live connection answered through the private address, and a
connection from another website's origin was refused. The built-in browser blocked the files, so
the page was not seen rendered there. The owner reported that the address opens on their phone;
making or uploading a Short from the phone has not been tried.

## Gemini watching and scheduled publishing (2026-12-04)

**Let Gemini watch this clip** (D67) and the **Schedule** page (D68), with migration
`0015_schedule.sql`. Real check: `gemini-3.6-flash` watched two exported Shorts from the running app
and the new text appeared on the Schedule page. The page read the real channel. Scheduling is
tested against the local YouTube stub only: no real scheduled upload has been made.
