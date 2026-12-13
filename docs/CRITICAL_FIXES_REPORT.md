# Critical fixes report

Scope: the critical issues of `docs/COMPREHENSIVE_AUDIT.md`. Nothing was committed or pushed.
`CHATGPT_BRIEFING.md` is untouched. No UI redesign was started.

## Fixed

| Item | Problem | Fix | Regression tests |
|---|---|---|---|
| B1 worker | Planning ran only between jobs, so a long render stopped it; nothing showed whether the worker had run; `iftyedits ui` stops its worker | Planning runs in its own thread with its own SQLite connection and renderer. Each pass saves `worker.last_tick`, `worker.last_success` and `worker.last_error`; errors also go to a persistent `system_events` log. The Daily page shows last check, last clean run and last problem. `iftyedits service print/install/uninstall` writes a launchd agent (run at login, keep alive); it never runs `launchctl` | `test_worker_planner_thread_runs_without_the_ui_and_records_its_heartbeat`, `test_health_markers_*`, `test_events_are_trimmed_and_persistent`, `test_launchd_plist_*`, `test_daily_page_keeps_worker_problems_visible_without_a_toast` |
| B2 cancelled renders | A cancelled render left the item in Preparing forever | Cancelled and unknown render states fail the item at once with a clear note; Retry asks for a fresh render | `test_cancelled_render_is_not_left_preparing_and_can_be_retried`, `test_unknown_render_state_fails_instead_of_hanging` |
| B3 rights expiry | Expiry was compared with the review date | Expiry is compared with today (in the configured zone). The expiry day itself is valid; bad dates are refused. Applies to the queue and to approval | `test_rights_expiry_is_judged_against_today_not_the_review_date`, `test_expired_permission_is_not_proposed_and_blocks_approval` |
| B4 quality gate | Approval did not require audio and picture checks | New `quality_reviews` table (migration 0020). Finished items are checked by the worker; approval is refused until both results are saved. The page shows what is missing, offers "Run quality checks" and disables Approve. A check that cannot run saves nothing and shows the error. Measured problems are saved and shown, not hidden | `test_approval_needs_saved_audio_and_picture_checks`, `test_ready_items_are_reviewed_automatically_and_results_are_saved`, `test_a_check_that_cannot_run_*`, `test_daily_page_blocks_approval_until_quality_checks_are_saved` |
| P2 age bias | Lifetime views favoured old videos | Boost uses views per day; videos under 2 days old are not rated | `test_video_age_does_not_decide_the_performance_boost` |
| P2 time zone | "Today" was the UTC date | `IFTYEDITS_TIMEZONE` (validated IANA name, editable in Settings) | `test_local_today_*`, `test_the_queue_day_uses_the_timezone`, `test_settings_page_saves_the_timezone_*` |
| P2 Plan Now messages | "Proposed 0; skipped 0" explained nothing | Reasons: queue off, target met, no usable source (with the first rights reason), score below minimum (with the best score) | `test_plan_now_explains_why_nothing_was_proposed` |
| P2 long jobs | Planning waited for jobs | See B1 | see B1 |
| P2 errors | Errors were toasts only | Persistent events and last-error line | see B1 |
| P2 dependencies/CI | `filelock` was only transitive; no security scan | `constraint-dependencies = ["filelock>=4.3.0"]` (lock records the constraint, lock revision kept at 5); CI step runs `pip-audit` on the locked runtime dependencies. Run locally: no known vulnerabilities | CI step (not run on GitHub) |

## Not complete

- Unattended operation is **not proven**. The launch agent is generated and tested as a file only.
  Plain `iftyedits ui` still stops its worker when it closes; use `iftyedits worker` or the agent.
- Quality checks are now shared with the Upload page (see `docs/FINAL_PRECOMMIT_REPORT.md`); they still do not replace the confirmation you give on Upload.
- yt-dlp stays at `>=2025.1.1` (not pinned further).
- Manual uploads still accept unverified rights after your confirmation, by earlier design.

## Tests performed

See the final counts appended below (ruff, format, mypy, full pytest). The tests use fakes and
generated data; none used real footage, Ollama or YouTube.

## Needs real Mac validation

1. `iftyedits service install`, then `launchctl load ~/Library/LaunchAgents/com.iftyedits.worker.plist`; close the app, reboot or kill the worker and confirm the Daily page shows a fresh "Last check".
2. Cancel a real render and confirm the item shows Failed with the cancel note, then Retry.
3. Run the quality checks on a real exported Short and review the saved results.
4. Set your time zone and confirm the day changes at local midnight.
5. Confirm the CI audit step passes on GitHub.

### Final results (this container, Linux)

- `uv run ruff check .`: all checks passed
- `uv run ruff format --check .`: 320 files already formatted
- `uv run mypy`: no issues in 279 source files
- `uv run pytest` (with `tests/unit/test_originals.py::test_vault_copy_is_read_only` deselected because it fails only when run as root): **2130 passed, 5 skipped, 1 deselected** (8 min 24 s). The 5 skips need a real model or a Devanagari font.
- `pip-audit` on the locked runtime dependencies: no known vulnerabilities.
- Schema-version assertions in two tests were intentionally raised from 18 to 19 (new migration).
