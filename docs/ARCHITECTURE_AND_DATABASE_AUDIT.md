# Architecture and database audit

## State
Modular monolith, layers kept (`core`, `storage`, `adapters`, `services`, `pipeline`, `ui`, `app`). About 31k lines of source. `ruff`, `mypy --strict` clean; 2061 tests pass (2026-12-08).
SQLite with 17 numbered migrations and `PRAGMA user_version`. 33 tables, grouped: videos and streams; jobs, stages and artifacts;
transcripts (segments, words); clip analyses, signals, candidates, decisions; short projects and renders; URLs; publish metadata,
safety reviews, rights, readiness; AI settings and usage; YouTube uploads; tracked videos and snapshots; channel reports; research
runs; experiment log.

## Jobs and background work
`jobs` table with status, progress, attempts, heartbeat, worker id, cancel request. A separate worker process (`iftyedits worker`, or `ui --start-worker`) claims jobs; stale running jobs are requeued. Job kinds: import, process, transcribe, download model, analyze, render, fetch URL, produce, upload to YouTube, watch clip.

| Need | Verdict |
|---|---|
| Long transcription, rendering | Handled as jobs; resumable at job level. |
| Failed tasks, retries | `attempts` counted; retry is manual or via requeue. No automatic backoff policy was verified. |
| Duplicate prevention | Hash-based for videos; "upload the same file twice" needs an explicit tick. |
| Crash recovery | Heartbeat and requeue exist; reconcile for imports. |
| **Scheduled research, analytics refresh, daily queue fill** | **Not supported.** No scheduler, cron or timer exists. Everything runs when a person presses a button. |
| Publishing queue | Only through YouTube's `publishAt`, which survives the app being closed once the upload finished. The upload itself needs the worker. |
| Independence from Streamlit | The worker is separate, but nothing triggers it on a schedule. |

## Recommendation
Add a small **scheduler loop to the worker** (not a new service): a `schedules` table (kind, cadence, next_run, last_status) that enqueues jobs like `research_daily`, `analytics_refresh`, `queue_fill`. Needs idempotency keys per day, retries with backoff, and a "last ran" panel. Complexity: medium. APScheduler or a 100-line loop; the loop is enough. For unattended use on macOS, run the worker as a launchd agent.
Do not move to Postgres, Celery or Docker: no evidence of need for one creator.

## Risks
- Single SQLite writer; fine for one user. Long transactions would show as "database is locked".
- 2,000+ line views (`editor.py` 1,074) are hard to change; consolidating workspaces should extract shared forms first.
- `signals.py` docstring still says faces and speakers are not analysed; the code now does. Stale docs.
