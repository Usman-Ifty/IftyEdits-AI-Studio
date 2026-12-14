# Validation report: critical fixes

> **Update:** the two consistency gaps found below (Upload page quality checks kept only in the
> browser session, and a UTC day for the upload limit and analytics) were closed afterwards. The
> sections marked *(resolved)* describe what was found; `docs/FINAL_PRECOMMIT_REPORT.md` has the
> current state and the final test counts. Counts in section 4 are from this earlier run.

Linux container, Python 3.12, no Mac, no real footage, no Ollama, no Google sign-in.
Nothing was committed or pushed. `CHATGPT_BRIEFING.md` is untouched.

## Defects found by this audit (and fixed)

1. **The launch agent could not find ffmpeg.** launchd starts jobs with a bare `PATH`
   (`/usr/bin:/bin:/usr/sbin:/sbin`), so a worker started by it would not find Homebrew's
   `ffmpeg`/`ffprobe` (the settings default to the bare names). The plist now sets
   `PATH=/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`.
   Test: `test_launchd_agent_can_find_homebrew_tools`.
2. **Manual upload ignored an expired permission.** Only the daily queue checked the expiry date.
   `quick_upload._rights` now uses the same rule (new `rights.expiry_problem`): expired and
   invalid dates block the upload plan. Tests: two new cases in
   `test_a_problem_in_the_saved_rights_still_blocks`.

## 1. Worker

Generated plist (`iftyedits service print`, checked in this container):

| Key | Value | Verdict |
|---|---|---|
| ProgramArguments | `<venv>/bin/python3 -m iftyedits.cli worker` | Same command `iftyedits ui` uses to spawn its worker. The path is the interpreter that ran `service install`, so run it with `uv run` from the project folder. |
| WorkingDirectory | the project folder (`IFTYEDITS_HOME`) | OK |
| EnvironmentVariables | `IFTYEDITS_HOME`, `PATH` (see defect 1) | `.env` is read from `IFTYEDITS_HOME`, so settings load. |
| StandardOutPath / StandardErrorPath | `<home>/data/logs/worker.out.log` / `worker.err.log` | The app logs to stderr, so look at `worker.err.log`. `service install` creates the folder. |
| RunAtLoad / KeepAlive | true / true | Starts at login and is restarted if it exits, even after a clean exit. Restarts are throttled to 30 s. |

Run for real in this container (Linux, not launchd):
- A standalone `iftyedits worker` stayed alive after `iftyedits ui` (started while it ran, it printed no second worker) was stopped with SIGTERM. **Closing the UI leaves a standalone worker running.** Plain `iftyedits ui` with no worker running still starts its own worker and stops it when the UI stops.
- `SIGTERM` stopped the worker cleanly ("Worker stopping; any running job was returned to the queue").
- The worker wrote `worker.last_tick` and `worker.last_success` to the database.

Not verified: launchd itself (load, login start, restart after a crash, the log files appearing).

## 2. Critical fixes (tests)

| Check | Result |
|---|---|
| Rights: valid, expired, expiry day, malformed (core and queue) | passed (`test_rights_expiry_is_judged_against_today_not_the_review_date`) |
| Rights: manual upload expired / invalid date | passed (new) |
| Render states succeeded, failed, cancelled, unknown through the queue service | passed (`test_every_render_state_ends_in_a_sensible_queue_state`, new) |
| Cancelled then Retry requests a fresh render | passed |
| Approval with no check, one check, both checks | passed (`test_approval_needs_saved_audio_and_picture_checks`) |
| Saved checks survive closing and reopening the database, and approval then works | passed (new) |

## 3. Consistency findings

- **Daily vs Upload quality review differ.** *(resolved: both pages now read and save the same stored results, and the upload plan refuses an export without them)* Daily saves results in the database and gates Approve on
  them. The Upload page's "Check the audio / picture" buttons keep results in the browser session
  only (lost on reload or restart) and do not read the Daily results. Upload's own rules (its
  quality ticks and your confirmation) still apply. *Open gap, not changed.*
- **Rights gate paths.**
  - Daily queue planning and approval: full gate (confirmed status, evidence, expiry).
  - Manual upload: checks status, source, evidence, credit and now expiry, but still accepts
    unverified or Creative Commons records after you confirm them (earlier design).
  - `iftyedits produce`, `fetch` and the Create pages make clips with no rights gate; they do not
    upload. The only upload path is the Upload page, which has the checks above, needs your
    approval, and is limited by `IFTYEDITS_YOUTUBE_PRIVATE_ONLY`.
  - No path uploads without approval.
- **Time zone.** *(resolved: the upload limit, the manual-upload expiry check and the analytics tracker now use `IFTYEDITS_TIMEZONE`)* Queue planning, "today" on the Daily page and approval's rights check all use
  `IFTYEDITS_TIMEZONE` (tests: `test_the_queue_day_uses_the_timezone`). Not consistent elsewhere:
  the upload limit counts from 00:00 UTC, the analytics "today" and rights expiry in manual upload
  use UTC. So around midnight the two can disagree by a day. *Left as is.*
- **Health and errors.** `last_tick`, `last_success`, `last_error` and the event log are written by
  the worker's planner and read by the page (tests: health markers, event trimming, page test with
  no toast). Verified live: the markers appear after the worker starts. `last_tick` only advances
  every `daily_interval_s` (60 s), so a stale "Last check" of more than a few minutes means the
  worker is not running.
- **Two workers.** `iftyedits ui` does not start a worker when one is active, so the agent and the
  UI do not double up. Two separately started workers would both plan; duplicates are prevented by
  the unique `(video, clip)` key, but this was not stress-tested.

## 4. Checks run

- `uv run ruff check .`: all checks passed
- `uv run ruff format --check .`: 320 files already formatted
- `uv run mypy`: no issues in 279 source files
- `uv run pytest` (deselecting `test_vault_copy_is_read_only`, which fails only as root):
  **2138 passed, 5 skipped, 1 deselected**. Skips need a real model or a Devanagari font.
- Targeted: `tests/unit/test_daily_queue.py` and `tests/unit/test_quick_upload.py`: 72 passed.
- Failures: none.

## Tested only with mocks or generated data

Render states (rows set by hand, fake renderer), quality reviews (fake reviewers; the real
FFmpeg reviewers have their own earlier tests on generated clips), the plist (parsed as a file),
the worker thread (real threads and SQLite, no real renders), Streamlit pages (`AppTest`), the
timezone (fixed timestamps).

## Still needs your Mac

launchd behaviour, real renders and cancellation, quality review of a real export, your time
zone at local midnight, CI on GitHub (the `pip-audit` step has only run locally), Ollama, real
upload and analytics.

## Commands to run on your Mac

From the project folder:

```bash
uv sync --locked
uv run iftyedits service print
uv run iftyedits service install
launchctl load ~/Library/LaunchAgents/com.iftyedits.worker.plist
launchctl list | grep iftyedits
tail -f data/logs/worker.err.log
```

Check it is working: open the Daily page and look for a fresh "Last check". Kill it to test the
restart (it should come back within about 30 s):

```bash
pkill -f "iftyedits.cli worker"
```

Stop and uninstall (unload first, then remove the file):

```bash
launchctl unload ~/Library/LaunchAgents/com.iftyedits.worker.plist
uv run iftyedits service uninstall
```

Confirm the UI does not own the worker:

```bash
uv run iftyedits ui
```

Close it (Ctrl+C); `launchctl list | grep iftyedits` should still show the worker.

## Blockers before committing

None from tests. Run the Mac commands above before calling the worker reliable.
