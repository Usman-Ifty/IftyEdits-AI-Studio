# Build status (2026-12-12)

An honest checklist. "Tested" means automated tests with mocks or generated data. Nothing here
has been run against real footage, a real Ollama model, a real YouTube channel or real
analytics: see `docs/REAL_VALIDATION_RUNBOOK.md` for the commands to run on your Mac.

## Built and tested

| Area | What exists | Evidence |
|---|---|---|
| Navigation | Today, Discover, Create, Publish, Insights, Settings, always expanded; every earlier page reachable | `test_ui_phase5.py`, screenshots at 1440 and 390 px, no overflow |
| Daily queue | Off by default. The worker plans 1 or 2 Shorts a day, renders them, retries failed renders 3 times, reports errors, never proposes a suggestion twice, survives restarts. Page: Daily Queue (settings, preview, approve, reject, retry) | `test_daily_queue.py` |
| Rights gate | The queue only uses sources whose rights you confirmed as own, permission or licence with evidence. Creative Commons, unknown, requested, restricted and expired are skipped. Approval re-checks | `test_daily_queue.py` |
| Approval | Nothing uploads, schedules or publishes from the queue. Approving marks a Short for the Upload page, which still needs the quality ticks and your confirmation. `IFTYEDITS_YOUTUBE_PRIVATE_ONLY` is untouched | `test_youtube.py`, `test_daily_queue.py` |
| Audio and picture review | "Check the audio" and "Check the picture" on Upload. Picture review reports softness, darkness, flatness and text-like bands that may be burned-in subtitles | `test_audio_panel.py`, `test_visual_review.py`, FFmpeg test |
| Discover | Audience split (English/global vs Urdu/Hindi, read from title wording), age, speed vs the search median, licence label, content gaps; measured and estimated are labelled | `test_research_audience.py`, populated-page test |
| Analytics | Per-audience totals (from title wording) | `test_research_audience.py` |
| Settings | New "Edit settings" tab saves a whitelist of values to `.env`, validated by the same model, atomic write; turning private-only off needs a confirmation box | `test_settings_editor.py`, page test |
| Feedback loop | The queue nudges a clip type's score (at most 8 points) from the real views of your own Shorts, only with 3+ per type and 3+ others to compare | `test_daily_queue.py` |
| Clip evaluation | `iftyedits eval-clips labels.json` scores stored suggestions against spans you labelled; the test set has 4 scripted examples plus a blind-cutting control | `test_clip_eval.py`, `test_cli_clips.py` |

## Limits you should know

- **Clip quality is unproven on real video.** The built-in evaluation uses 4 scripted
  transcripts I wrote (hit rate 1.00 against 0.75 for blind cutting). Label real transcripts and run
  `eval-clips` before believing any improvement.
- **Meaning-based selection** is the existing signal and scoring engine plus the optional AI
  re-ranking. No embedding model was added; it needs a download this container cannot make.
- **Picture thresholds** (softness, text bands) were tuned on generated pictures only.
- **Speaker-aware framing** was already in the editor (face detection); not changed.
- **Audience** in Discover and Analytics comes from title wording, not from viewers.
  YouTube's viewer-country and language reports are not read.
- **Manual uploads** still accept an unverified rights record after you confirm it, as designed
  earlier. Only the automatic queue refuses unverified sources.
- **Settings** apply after restarting the app and worker.
- **Thumbnail and playlist upload**: not built or verified.
- The planner uses UTC dates for "today".

## Needs your Mac, footage or Google sign-in

1. `uv run iftyedits worker` must be running for the queue to prepare anything.
2. Real clips, Ollama benchmark, private upload and analytics refresh: `docs/REAL_VALIDATION_RUNBOOK.md`.
3. Keep `IFTYEDITS_YOUTUBE_PRIVATE_ONLY=true` for every test upload.
