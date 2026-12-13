# Final pre-commit report

Branch `claude/zen-dirac-t6si07`, base `100b47d`. **Nothing is committed or pushed.**
`CHATGPT_BRIEFING.md` is untouched and untracked. All results below come from this Linux container
with fakes and generated data; none comes from real footage, Ollama, YouTube or your Mac.

## What changed in this last step

**Shared, persistent quality checks**
- One source of truth: `QualityReviewService` + the `quality_reviews` table (migration 0020).
  Results are stored per export, so a new export needs new checks and results survive restarts.
- The Upload page's "Check the audio / picture" buttons now run and save through that service and
  show the stored result (previously browser-session only). The Daily page reads the same rows.
- Gates: Daily approval refuses an item without both saved checks. The upload plan
  (`QuickUploadService.plan`, which `submit` re-checks) refuses an export without them, so neither
  Approve nor an upload can skip them. A measured problem (quiet audio, soft picture) is saved and
  shown but does not block; it is your decision after watching.
- The panels (`ui/audio_panel.py`, `ui/picture_panel.py`) now take `load` and `run` callables and
  no longer measure or store anything themselves.

**One calendar day (`IFTYEDITS_TIMEZONE`)**
- New `core/clock.py`: `local_today`, `day_start_utc`, `timezone_problem`.
- Now used by: queue planning, the Daily page, Daily approval, the upload daily limit (counts from
  local midnight), the manual-upload rights-expiry check, and the analytics tracker's "today".
  Rights expiry is judged against the current date in that zone; the expiry day itself is valid.
- An unknown zone no longer stops the app. Settings load, days fall back to UTC, and the Daily and
  Settings pages show: "The time zone “…” is not known, so days are counted in UTC instead."
  Saving an unknown name in Settings is refused.
- Not changed: report windows in `core/reach.py` keep their own fixed zone.

**Documentation:** `docs/COMPREHENSIVE_AUDIT.md` got a status table at the top (the body stays as
the original audit); `docs/VALIDATION_REPORT.md`, `docs/BUILD_STATUS.md` and
`docs/CRITICAL_FIXES_REPORT.md` were brought in line. Both audit and validation reports are meant
to be committed.

**An accident I fixed:** while editing `app/views/upload.py` a bad edit of mine bloated it to about
300,000 lines. I restored it with `git checkout -- app/views/upload.py` (it had no other changes)
and redid the edit; the current diff is small and correct.

## Tests and checks

Each commit state was built in its own scratch copy of the repository and checked there, so every
commit passes on its own. Full suite = `pytest` with `test_vault_copy_is_read_only` deselected (it
fails only when run as root); the repo-hygiene tests were run separately in a git-initialised copy
because they need a git repository.

| State | Ruff | Format | mypy | pytest |
|---|---|---|---|---|
| Commit 1 | pass | pass | pass (278 files) | 2110 passed + 19 hygiene passed, 5 skipped |
| Commit 2 (= final code) | pass | pass | pass (281 files) | 2135 passed + 19 hygiene passed, 5 skipped |
| Commit 3 (docs only) | pass | pass | pass | same code as commit 2 |

The 5 skips need a real model or a Devanagari font.

- Schema version is now 20: migration `0019_system_events` (commit 1) and `0020_quality_reviews`
  (commit 2). Two tests assert the version (19 in commit 1, 20 in commit 2).
- Existing tests changed on purpose: the schema-version assertions, the audio panel test (new panel
  interface), and fixtures that build an export now also save its checks (otherwise the new upload
  gate would correctly block them).
- New regression tests: `tests/unit/test_clock.py`; the checks-gate and day-boundary tests in
  `test_quick_upload.py`; `test_ui_upload.py`; and the queue, rights, worker and launchd tests in
  `test_daily_queue.py`.

## git status and diff review

- Secrets: a scan of added lines for keys, tokens, passwords and private-key headers found nothing.
- Generated files: no databases, media, `.env` or `data/` content is tracked or modified (`data/`
  contents are git-ignored apart from `.gitkeep`). `uv.lock` changes by three lines (the
  `filelock>=4.3.0` constraint; revision stays 5).
- Unrelated changes: none. `CHATGPT_BRIEFING.md` stays untracked and unstaged.

## Remaining limitations

- Nothing here is proven on a Mac: launchd agent behaviour (load, login start, restart), real
  renders and cancellation, real quality reviews, time-zone behaviour at your local midnight, CI on
  GitHub (`pip-audit` has only run locally).
- Plain `iftyedits ui` still stops the worker it started; use `iftyedits worker` or the agent for
  an unattended queue.
- Manual upload still accepts unverified or Creative Commons rights after your confirmation (only
  the automatic queue is strict). `produce`, `fetch` and Create have no rights gate but cannot
  upload.
- Quality checks measure; they do not replace watching and listening.
- Settings (including the time zone) apply after restarting the app and the worker.
- Findings B9, B10 and B12 of the audit are unchanged.

## Commits

1. `fix(daily): make the worker and rights checks reliable` (worker reliability and rights
   validation): planner thread, worker health and persistent event log (migration 0019), cancelled
   and unknown render states, Plan Now reasons, per-day performance boost, launchd agent generator
   (`iftyedits service`), permission expiry judged against today (queue, approval, manual upload),
   `filelock` constraint and a CI `pip-audit` step.
2. `feat(quality): share saved audio and picture checks across Daily and Upload and use one time zone`
   (migration 0020): `QualityReviewService`, Upload and Daily panels reading and saving the same
   results, approval and upload refusing unchecked exports, `core/clock.py` and
   `IFTYEDITS_TIMEZONE` for the queue day, Daily page, upload limit, rights expiry and analytics.
3. `docs: add audit, validation and critical-fix reports and update build status`.

Each commit ends with the attribution lines for this session. `CHATGPT_BRIEFING.md` is never staged.
