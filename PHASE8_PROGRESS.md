# Phase 8 progress record

Repo reality: only the foundation (config, originals vault, errors, check_env) pre-existed.
Everything else was built in Phase 8. Nothing is committed or pushed (user rule).

## Repo-state audit (loop 2, iteration 1)
- `.env.example`: byte-identical to HEAD (`git diff HEAD` clean). The initial `git status`
  showed it unmodified before the earlier accidental overwrite, so no user edits were lost.
- Untracked `.claude/` is user config; untouched. No CHATGPT_BRIEFING.md exists in this checkout.
- `test_vault_copy_is_read_only`: the 0444 mode assertion PASSES; only the following
  `open("ab") raises PermissionError` fails because root bypasses file permissions. Test left
  unchanged (not weakened); passes for non-root users (the user's Mac). Cannot be verified here.

## Working and tested (real FFmpeg, synthetic media)
- Pipeline `services/pipeline/runner.py`: vault import -> probe -> transcribe (cached JSON by
  SHA-256, so retry resumes) -> scene cuts (FFmpeg scene score) -> discover -> SQLite;
  progress callback + cancellation checkpoints; `render_candidate` uses user-edited bounds,
  renders, runs quality checks, stores the report. Test: tests/integration/test_pipeline.py.
- Renderer `services/editing/render.py`: trim, pause removal from word timestamps
  (`timeline.py`), 9:16 focus crop, Pillow word-highlight captions via overlay (no libass),
  safe-area placement, loudnorm, fades. Test verifies highlighted pixels in the output frame.
- Quality engine, scoring, boundaries, selection, benchmark metrics, grounding (earlier loop).
- DB schema v3 (migrations v1->v3 tested on a v1 database): renders table, original_path.
- faster-whisper installed (1.2.1) and adapter written.

## Loop 2 iteration 2 additions (all tested)
- OpenCV Haar face detector (opencv-python-headless 4.x; 5.x dropped CascadeClassifier),
  `framing.py` focus-from-faces, wired into `render_candidate` for face_aware presets and into
  a real framing quality check (PASS/FAIL when faces were seen in source, else UNVERIFIED).
  Face detection verified with stub detectors + a face-free synthetic video; NOT verified on a
  real face video.
- `export.py`: accepted + rendered clips only, exclusive-create copy into exports/.
- `app/Home.py` Streamlit dashboard wired to pipeline; AppTest smoke test + real server
  health check (HTTP 200 on 127.0.0.1). Full upload->analyse path needs Whisper weights.

## Blockers
- Whisper weights come from huggingface.co, blocked by this sandbox's network. The real
  transcription path has NOT been run; it is tested with a fake Transcriber only.
  User action: run on the Mac, model downloads to `models/`.
- Not testable here: Apple Silicon performance, real media, root-vs-non-root permission test.

## Loop 2 iteration 3 additions (all tested)
- Background music with sidechain ducking through the real FFmpeg graph (`render_edit(music=)`,
  `render_candidate(music=)`, dashboard path field). Test: silent source + looped music => audible.
- BUG FIXED (regression test added): ffmpeg `silencedetect` prints no end marker for silence
  running to EOF, so fully silent clips were NOT detected and the audio check would have passed.
  `_intervals` now closes open intervals at the media duration (also black/freeze detectors).
- Benchmark: schema v4 `runs` table (analysis seconds), `evaluate_configs` (precision@k over
  judged candidates, mean rating, time), `scripts/benchmark.py`, dashboard table.

## Test evidence (this sandbox, Linux, root)
ruff check / ruff format --check / mypy --strict clean; pytest: 96 passed, 1 failed
(`test_vault_copy_is_read_only`, root bypass of file permissions only; mode assertion passes).

## Phase 8B (this session) - implemented AND tested (real FFmpeg / real pixels / AppTest)
- Dynamic face tracking + active speaker (`services/editing/tracking.py`, `adapters/faces.py`):
  per-person tracks, mouth-motion vs transcript speech, hysteresis, diarization prior, hold on
  uncertainty, speed-limited pan keyframes -> piecewise `crop x(t)` in the render graph.
  Evidence: synthetic two-"face" video where only one mouth region animates at a time; the
  dynamic render shows the active region (pixel variance ~210 vs 0 for the static crop) at both
  ends of the clip; no speech => camera settles on one face and never jumps.
- Two-person stacked layout (`vstack`): top/bottom halves show left/right speaker at the right
  times (variance > 60 active vs < 10 inactive).
- Zoom shots / jump-cut zoom changes (`zoom.py`, `scale eval=frame` + centre crop): output size
  stays 1080x1920; splits only at kept-segment joints or sentence ends.
- Diarization (`adapters/diarization.py`): `assign_speakers`, pyannote 3.x/4.x output parsing,
  token/package/licence-unavailable paths -> `ProviderUnavailableError`; wired into
  `analyze_video(diarizer=)` (labels persisted in the cached transcript). pyannote itself is NOT
  installed and was never run (needs torch + HF token + accepted terms).
- Cancellation: `services/pipeline/jobs.py` (thread job, progress, cancel, restart) +
  per-segment cancel inside the faster-whisper adapter + dashboard Cancel button (AppTest clicks
  it and the job ends CANCELLED). Resume test: cancel mid-transcription, import kept, no
  half-saved candidates, rerun completes.
- Benchmark persistence, schema v5 (v1->v5 migrations tested incl. a v4 upgrade): evaluations
  table (reference start/end, caption reference, framing rating), original automatic bounds kept
  in `auto_start/auto_end`, render seconds; `evaluate_configs` reports boundary error, caption
  WER, framing rating, timings; metrics are None without user data.
- Bugs found by the new tests and fixed: (1) one Haar false positive in 36 frames made the
  framing check FAIL on a face-free clip -> only persistent tracks count as face evidence;
  (2) no-speech multi-face clips had no camera subject -> settle on the most-present face;
  (3) duplicate first pan keyframe (divide-by-zero risk) removed.
- Root permission test: `test_vault_copy_is_read_only` UNCHANGED. Root cause confirmed: root
  ignores mode bits, so only the final `open("ab")` assertion fails (0444 assertion passes).
  Added `test_originals_unprivileged.py`: forks, drops to uid 65534, proves reads work and
  appends raise PermissionError on a vault copy, and bytes are unchanged. Passes here.

## Test evidence (Linux sandbox, root)
ruff check, ruff format --check, mypy --strict clean; pytest: 126 passed, 1 failed
(`test_vault_copy_is_read_only`, root-only, see above), nothing skipped.

## Blockers / NOT verified
- Whisper weights blocked (huggingface.co) -> real transcription never run end to end.
- Real faces: Haar was only exercised with stub detectors on synthetic video, so face
  detection quality, tracking on real footage, and speaker-switch accuracy are UNVERIFIED.
- pyannote diarization UNVERIFIED (not installed). Apple Silicon (MPS, VideoToolbox, timing)
  UNVERIFIED. No OpusClip comparison exists; no parity claim.
- `.env.example` untouched by request; `IFTYEDITS_HF_TOKEN` documented in README only.

## Remaining
1. Verify on the user's Mac with real footage: Whisper run, Haar/tracking quality, stack layout
   on a real podcast, speaker-switch accuracy, performance on M1 Max.
2. Optional: pyannote end to end, better detector than Haar (profile/small faces), 3+ people.
3. Cancel inside a running FFmpeg render; multi-video benchmark view.
