# Comprehensive audit — IftyEdits AI Studio

Date: 2026-12-12. Branch `claude/zen-dirac-t6si07` at `100b47d`.
Audit only: no code, test, branch or commit was changed. The one file added is this report.

**How to read it.** Every statement is either *verified* (a command or file reading is named), or
*not verified here* (needs your Mac, footage or Google sign-in). I did not run the app against
real footage, a real model or a real channel, so "works" below means "covered by automated tests
with fakes or generated media", never "proven on real content".

Verification run for this audit: `pytest --collect-only` (2114 tests in 111 files), file and line
counts, `grep` for specific patterns, and reading the code paths named. The full suite was last
run on `85853d3`+`100b47d` before the final test edit: 2107 passed, 5 skipped, 1 deselected, then
the one failure (a hard-coded schema number) was fixed and its file re-run. It was not re-run in full after that fix.

---

> **Status update (after the fixes; see `docs/CRITICAL_FIXES_REPORT.md`, `docs/VALIDATION_REPORT.md`
> and `docs/FINAL_PRECOMMIT_REPORT.md`).** Everything below describes the code at commit `100b47d`
> and is kept as the original audit. Since then, with automated tests only (nothing run on real
> media, Ollama, YouTube or your Mac):
>
> | Finding | Now |
> |---|---|
> | B1 queue stops with the app | Partly addressed: the planner has its own thread, the worker records last run, last clean run and last error, and `iftyedits service` writes a launchd agent. `iftyedits ui` still stops the worker it started itself, and the agent is untested on macOS |
> | B2 cancelled render stuck | Fixed (item fails with a note; Retry requests a new render) |
> | B3 expiry vs review date | Fixed in the queue, in approval and in manual upload |
> | B4 review skipped | Fixed: audio and picture results are saved per export, shared by the Daily and Upload pages, and both Approve (Daily) and the upload plan refuse an export without them |
> | B5 age bias | Fixed (views per day, 2-day minimum age) |
> | B6 planning blocked | Fixed (separate thread and database connection) |
> | B7 UTC "today" | Fixed for the queue, the Daily page, the upload limit, rights expiry and the analytics tracker (`IFTYEDITS_TIMEZONE`); report windows in `core/reach.py` keep their own fixed zone |
> | B8 Plan Now silent | Fixed (it says why nothing was proposed) |
> | B11 `filelock` | Constrained to `>=4.3.0` in `pyproject.toml`; still not imported directly; CI now runs `pip-audit` |
> | B9, B10, B12 | Unchanged (settings still apply after a restart) |
>
> Open limitations: no real-world validation of any kind (see the runbook), and the launchd agent
> needs checking on your Mac.

## 1. Current architecture

A local, single-user Python 3.12 application (uv, Hatchling, Ruff, strict mypy, pytest).

| Layer | Size | Role |
|---|---|---|
| `core` | 38 files, ~10.3k lines | Domain rules, scoring, rights, readiness, doctor. No I/O. |
| `storage` | 16 files + 18 migrations, ~3.5k | SQLite (WAL, foreign keys, busy timeout), repositories, vault |
| `adapters` | 24 files, ~5.4k | FFmpeg/ffprobe, faster-whisper, yt-dlp, YouTube API, face detection, audio/picture review, LLM routers |
| `services` | 28 files, ~8.8k | Use cases: ingest, transcription, clip analysis, shorts, production, publishing, YouTube upload, analytics, daily queue, settings editor |
| `pipeline` | 3 files, ~1.4k | SQLite job queue + `Worker` (heartbeat, stale recovery, daily tick) |
| `ui` | 18 files, ~2.3k | Formatting and small Streamlit panels |
| `app` | `Home.py` + 25 view scripts, ~6.6k | Streamlit pages |

**Data flow.** Pages validate input and enqueue jobs or read repositories. A separate `Worker`
process claims jobs from the `jobs` table and runs them. Media never passes through a page request.

**Database (34 tables).** videos/streams/sources, jobs/workers/artifacts/processing stages,
transcripts (+segments, +words), clip analyses/signals/candidates/decisions, short projects and
renders, video URLs, publish metadata/safety reviews/rights (+history)/readiness/events, AI
settings and usage, YouTube uploads, tracked videos/snapshots/channel reports/research runs,
experiment entries, **daily_queue**, **app_settings**.

**Job kinds.** import_file, process_video, transcribe_video, download_model, analyze_clips,
render_short, fetch_url, produce_video, upload_youtube, watch_clip. The daily queue is *not* a job
kind: the worker calls it as a timed tick (every 60 s, only between jobs).

**Authentication.** There is none, by design. Streamlit binds to `127.0.0.1`
(`.streamlit/config.toml`, `cli.py:88`). YouTube OAuth uses PKCE with the token file written
`0600` in a `0700` folder (`adapters/youtube.py:136-152`). Nothing protects the app if someone
exposes the port; the CLI has `--address` handling but no authentication layer.

**Frontend.** Streamlit with a dark theme from `.streamlit/config.toml` plus a stylesheet in
`ui/theme.py`. Navigation (`app/Home.py`) is now six groups: Today (Today, Daily Queue), Discover,
Create (Import, My Videos, Clip Editor, My Shorts, Processing Queue), Publish (Upload, Schedule),
Insights (Analytics, Dashboard), Settings (Settings, Guides & Help), expanded.

**Starting the app.** `iftyedits ui` starts Streamlit **and** a worker as child processes and stops
both on exit (`cli.py:899-967`). `iftyedits worker` runs a worker alone.

---

## 2. Feature inventory

Legend: **T** = covered by automated tests (fakes or generated media); **R** = real-world
verified; none are R unless stated.

| Area | Feature | State |
|---|---|---|
| Import | Local file/folder import, SHA-256 vault, duplicate detection, read-only vault copy, reconcile | T |
| Import | YouTube URL fetch via yt-dlp | T (mocked downloader) |
| Prepare | ffprobe metadata, audio extraction, proxies | T, FFmpeg tests |
| Transcribe | faster-whisper, model download, word timestamps, search, exports | T (fake engine); real model test skipped by default |
| Clips | Signals (speech, loudness, scenes), candidates, scoring (hook, context, narrative, payoff, pacing, clarity, density…), ranking, favorites/rejects prior, yt-dlp most-replayed | T |
| Clips | AI re-rank / watch clip (Gemini, Claude, local OpenAI-compatible) | T (mocked) |
| Clips | Clip evaluation (`eval-clips`, scripted examples) | T; no real labelled data |
| Editing | Short editor: range, crop/layout, face-aware path, speaker split, captions (presets, translation, Hindi/Urdu shaping needs Raqm), preview, export (VideoToolbox/libx264) | T |
| Review | Audio review, picture review (softness, darkness, flatness, text-like bands) on Upload | T; thresholds tuned on generated images only |
| Publish | Upload package: metadata, thumbnails, content safety review, rights record, readiness | T |
| Upload | Quick upload, OAuth, resumable upload, read-back verification, private-only guard, six QC ticks, schedule via `publishAt` | T with a fake Google; **no real upload ever made** |
| Daily queue | Plan 1–2/day from rights-cleared sources, render, retry 3×, approve/reject/retry, performance nudge | T (fake ShortService) |
| Discover | YouTube search research, audience split, speed vs median, rights label, gaps | T; needs API quota |
| Insights | Analytics refresh, reach, best time, per-video, Zero Views Doctor, 14-day experiment, per-audience totals | T |
| Settings | Storage/processing views, **Edit settings** (whitelist → `.env`), AI panel, YouTube connection, diagnostics | T |
| Safety | Move-to-Trash delete (D51), path checks, staging cleanup | T |

---

## 3. Working versus incomplete

**Working (as far as automated tests can show):** import, vault integrity, job queue and recovery,
clip analysis, the editor and renders, readiness and rights records, upload with read-back (fake
Google), Zero Views Doctor, experiment log, daily queue logic, settings editor, new review panels.

**Incomplete or unproven:**
1. Nothing has been run on real footage, real Whisper models, a real Ollama model, a real YouTube
   channel or real analytics. Everything above is mock-level evidence.
2. Zero-views cause is unknown; the "private lock for unaudited API projects" hypothesis is
   untested (conflicting official wording).
3. Thumbnail upload and playlist assignment: not implemented/verified.
4. Viewer country/language reports from YouTube Analytics are not read; "audience" is guessed
   from title wording (`core/research.py::audience`).
5. No embedding-based meaning model; "meaning-based" selection is rule scoring plus optional LLM re-rank.
6. No keep-alive for the worker (see B1).
7. Discover covers search results only: no trending lists, no topic demand figures. Google Trends
   is not integrated.
8. The "rights-first source flow" is a record per video, not a workflow: nothing captures how a
   source was obtained, and manual uploads accept unverified rights after your confirmation.
9. `docs/USER_GUIDE.md` and `README.md` still describe "Show all tools", "What to Clip" and "Home".

---

## 4. Critical bugs and risks

Severity: **High** can mislead the owner or break a core promise; **Medium** wrong in some cases;
**Low** polish. All were found by reading code; the first two I confirmed against the code lines cited.

### High

**B1. The daily queue stops when you close the app.** `iftyedits ui` spawns the worker as a child
and kills it on exit (`cli.py:899-967`). The queue only plans inside the worker loop
(`pipeline/worker.py:328`). So "continues when Streamlit is closed" is true only if you run
`iftyedits worker` yourself and keep it alive; there is no launchd/systemd installer, no restart on
crash, no "last tick" or "last error" shown. The page says so in a caption, but a user who reads the
feature as "automatic" will see nothing happen on days the app was closed.

**B2. A cancelled render leaves a queue item stuck forever.** `storage/shorts.py:300-306` can set a
render to `cancelled`. `core/daily.next_status` handles only `succeeded` and `failed`; any other
value returns "still proposed, same attempts". Cancel the export (or the job) and the item sits at
"Preparing" indefinitely: it never retries, never fails, never reports. The user can reject it, but
nothing tells them it is stuck.

**B3. Permission expiry is not checked against today.** `core/rights.py:195` compares
`expires_on < reviewed_on`. Permission granted until 2026-12-31 and reviewed 2026-12-01 is treated
as valid in 2027, so the "expired" rule never fires for time passing. This is the rights gate on
which automatic production depends.

**B4. Nothing stops an automatically prepared Short from skipping review.** Queue items reach
"Ready" after export alone. The audio/picture checks and the six QC ticks live only on the Upload
page and are optional there for the *audio/picture* panels (only the ticks gate approval). Approving a
queue item does not require having looked at the video.

### Medium

**B5. Performance nudge is biased by age.** `DailyQueueService.boosts` uses lifetime views
(`TrackedVideo.views`). Older Shorts have more views, so a clip type that happened to be published
earlier looks better. No normalisation by age or by language/audience. The 3-per-type guard limits
but does not remove this.

**B6. Planning is blocked while a long job runs.** The tick runs only between jobs. A multi-hour
transcription means no planning and no render follow-up in that window.

**B7. "Today" is a UTC date.** A Short proposed at 23:30 UTC and another at 00:30 UTC count as
different days; for Pakistan/India (UTC+5) the boundary falls at 05:00 local.

**B8. "Plan now" does nothing when the queue is off.** `tick()` plans only when enabled; the page
still says "Proposed 0; skipped 0", with no hint that the toggle is off.

**B9. Audience guess can be wrong in both directions.** Roman-script titles need two marker words;
Urdu/Hindi written in English with fewer markers, or English titles with words such as "par",
"ka", "ke", "se", "ne", "tha" (common in names/slang), are misread. Per-audience analytics inherit this.

**B10. Settings edits only reach the next restart,** and `read_env` does not understand
`export KEY=...` lines or inline comments; such a line would be duplicated rather than replaced.
Settings page values shown are the *running* ones, so after saving it still shows the old numbers until restart.

**B11. `filelock` is not a declared dependency** (only a transitive pin in `uv.lock`). A future
`uv lock --upgrade` or a resolver change can drop back to a vulnerable version. CI does not run
`pip-audit`.

**B12. Unbounded reads.** `cli.py:189,416,451` call `list_recent(limit=1_000_000)`; the daily
planner loads every candidate of every analysed video each minute (`_picks`). Fine for tens of
videos; not for thousands.

### Low

- Stale wording: pages still say "on Home" (`schedule.py:208`, `settings.py:328`, `upload.py:306`,
  `editor.py:108`), docs and docstrings say "What to Clip".
- Page URLs do not match titles (Discover = `/research`, Daily Queue = `/daily`, Today = `/`).
- 24 broad `except Exception` sites; the worker's is intentional, others were not individually reviewed.
- `daily_queue` rows keep FK to `videos`; the confirmed delete (D51) path was not checked for
  leaving orphaned queue rows. **Not verified.**

---

## 5. UI/UX problems

Based on code reading and desktop (1440 px) and mobile (390 px) screenshots of Daily Queue,
Discover, Settings and Today on an **empty** database. Populated layouts of the new pages were only
checked through AppTest, not visually.

1. **Two places to do almost the same thing.** `home.py` (Today) is a 510-line production console;
   `daily.py` is a second, separate entry to "get Shorts". There is no single "what should I do
   today" view: no counts, no next action, no worker status on Today.
2. **Navigation is grouped but not simplified.** Thirteen pages remain; Create holds five, several
   of them wrapper pages (My Videos = Library + Transcripts; Clip Editor = Clips + Short editor +
   Upload package). Users meet "Upload package" (in Clip Editor) and "Upload" (Publish) with
   overlapping content (metadata, rights, readiness).
3. **Each section header is also a one-item group** (Today, Discover) so the sidebar repeats a word
   as heading and page.
4. **Errors are toasts only** (`ui/notify.py`): they disappear, can be missed on mobile, and cannot
   be re-read. Daily queue errors do show inline, but Settings validation errors are toasts.
5. **Jargon and hidden state:** "Rights status … not cleared for automatic use" appears nowhere
   in the Upload flow; a user cannot see on the Daily Queue *why* each source was skipped (only a count).
6. **Discover is a search form plus tables,** not a research workflow: no saved topics, no history
   of searches, no way to carry a result into Rights/Import, and results with a Creative Commons
   label look actionable though they are not cleared.
7. **Insights is read-only text and tables;** the only chart is a bar chart in Discover. No trend
   over time for the channel's own numbers.
8. **Settings** mixes read-only tables with a form; labels such as "Edit settings" do not say that a
   restart is needed until after saving.
9. **Mobile:** pages render without horizontal scroll (checked on four pages), but the 4-up gallery,
   dataframes and the editor were not checked at 390 px.
10. **Accessibility:** custom HTML pills and toasts rely on colour; no keyboard or screen-reader
    review was done. **Not verified.**

---

## 6. Backend / frontend integration

Verified by test or code reading unless stated.

| Connection | Status |
|---|---|
| Daily Queue page ↔ `DailyQueueService` | Connected. "Plan now" calls the service from the Streamlit process with a real `ShortService`; the worker does the same on a timer. Both paths are safe against duplicates (unique index). |
| Daily Queue ↔ Upload | Approving sets `approved` and a button opens Upload with the project. Upload does not read queue state; the two do not stay in sync (an uploaded Short is not marked on the queue). |
| Daily Queue ↔ worker status | Page shows live workers from `workers` table; no last-tick time, no error history from ticks (errors are only logged). |
| Discover ↔ `ResearchService` | Connected; needs YouTube sign-in and quota. Audience/gap columns computed on read, not stored. |
| Settings editor ↔ runtime | Writes `.env`; running processes do not see it until restart. The Settings page's other tabs read the running values. |
| Rights gate ↔ queue | Connected (`rights.cleared_problem`). Manual upload path uses a looser check by design. |
| Audio/picture panels ↔ Upload | Connected; results are kept in session state only: not stored, not part of readiness, not shown on the queue. |
| Performance nudge ↔ analytics | Connected through `tracked_videos`; depends on the owner refreshing analytics. |
| `eval-clips` ↔ UI | CLI only; no page. |
| Analytics per-audience ↔ stored data | Computed from titles at render time; not stored. |

No decorative buttons were found in the pages reviewed; every visible action calls a service.
Unverified: every control on `editor.py` (1074 lines), `home.py` and `publish.py`.

---

## 7. Review of the recent changes

**Daily queue.** Sound structure (pure rules in `core/daily.py`, repository, service, worker tick).
Strengths: off by default, unique `(video_id, candidate_key)`, rights re-check at approval, retries
capped, no upload path. Problems: B1, B2, B4, B6, B7, B8; plus the planner picks at most one Short
per video per run and ignores `favorite` decisions; it does not read language or audience, so the
"separate English / Urdu-Hindi" goal is not reflected in what is produced.

**Discover.** Clearly labels estimates, never invents volume. Problems: B9, no persistence of the
audience grouping, no export or "send to Import", relies on 100-searches/day quota, and the search
only returns videos (no topic-level trend data).

**Settings editor.** Whitelist, validation by the real model, atomic write, 0600 mode, and a guard
on private-only are good. Problems: B10; the whitelist excludes anything about the daily queue
(those live in `app_settings` on the Daily page, so there are two places to configure behaviour);
no audit trail of changes.

**Feedback loop.** Conservative (cap 8 points, minimum samples) and documented. Problems: B5; it
learns only from views, not from watch percentage, audience or follower gain; it is not applied to
the manual Clips page ranking.

**Upload changes.** Read-back verification, private-only guard (enforced both when approving and on
the worker side, `youtube_upload.py:276-279, 505-507`) and QC ticks are well covered by tests with a
fake Google. Risk: none of it has touched the real API, so the key claim (Private lock vs publish) is open.

---

## 8. Tests

2114 tests in 111 files; CI runs lint, format, mypy and unit tests on macOS, FFmpeg/Streamlit tests on Linux.

**Strong:** vault safety, job queue state machine, scoring determinism, rights, readiness, upload
read-back, schema migrations, most pages via AppTest.

**Gaps (verified by name search and reading):**
- `ui/picture_panel.py`, `ui/notify.py`, `ui/delete_panel.py`, `adapters/preview_art.py`: no test references.
- Pages referenced by only one test file: `daily.py`, `analytics_*`, `schedule.py`, `join.py`,
  `my_videos.py`, `getting_started.py` — mostly "runs without exception" checks.
- Worker timing: no test runs `Worker.run` with the daily interval, so the periodic tick is covered
  only by a direct `daily_tick()` call.
- No test for B1 (process lifetime), B2 (cancelled render), B3 (expiry vs today), B7 (day boundary).
- The daily queue uses a **fake** `ShortService`; the real `open_project` / `request_render` path
  was exercised only by older tests, not through the queue.
- No end-to-end test of discovery → rights → import → clip → edit → upload → analytics.
- Populated-state UI tests exist for Discover, Daily Queue and Settings only; none for Insights
  with data, Upload with a queue item, or mobile layout.
- No coverage measurement is configured; no performance, load or concurrency (two workers) test.
- Real-model transcription is skipped unless `IFTYEDITS_RUN_MODEL_TESTS=1`; Hindi shaping tests skip without Raqm.
- Clip evaluation rests on four scripted examples.

---

## 9. Performance, security, reliability

**Performance**
- Planner and `eval-clips` read all candidates; `list_recent(limit=1_000_000)` in three CLI paths (B12).
- `st.dataframe` of all history rows without paging on large libraries (not measured).
- Picture review spawns up to six FFmpeg processes per click; audio review decodes the whole file; both block the page request (60–120 s timeouts), contrary to the rule that long media work should be a job.
- Unmeasured: transcription, render and analysis speed on your hardware.

**Security**
- Local-only by binding; no authentication. Do not expose the port. (CLAUDE.md rule honoured.)
- OAuth token permissions are tight; secrets are not in Git (scan of 55 files at commit time was clean; the `.env` file is gitignored).
- The settings editor cannot write secrets or paths. `CHATGPT_BRIEFING.md` is an untracked scratch file in the repo root; keep it out of commits.
- Dependency hygiene: B11; yt-dlp is `>=` unpinned in `pyproject.toml` (locked in `uv.lock`), and it changes often.
- HTML rendering uses escaping helpers (`escape_markdown`, theme escapes); not re-audited here.

**Reliability**
- Good: WAL, heartbeats, stale-job recovery, orphan stage failing, render reconciliation, partial-file cleanup.
- Gaps: B1, B2, B6; no alerting when the worker is down; no log viewer in the UI; daily tick errors reach logs only; no backup/export of the database.

---

## 10. Recommended improvements

1. **Make the worker durable.** Provide a launchd job (`iftyedits worker install`), restart on crash, and show "last tick", "last error" and "worker down since" on Today and Daily Queue.
2. **Fix correctness bugs** B2 (treat `cancelled` as failed with a clear message), B3 (compare `expires_on` with today), B7 (use the owner's timezone), B8 (tell the user the queue is off).
3. **Close the review gap:** persist audio/picture review results, show them on queue items, and require them (plus the QC ticks) before a queue item can be approved.
4. **One production path.** Make Today the single place: today's queue, worker health, next action. Move the link-paste console into Create; merge "Upload package" and "Upload" into one Publish flow.
5. **Real validation first** (your Mac): real clips, label 20+ real clips with `eval-clips`, Ollama benchmark, one private upload and read-back, analytics refresh. Decide the model default and the private-lock question from evidence.
6. **Language/audience done properly:** read YouTube Analytics country/language reports; store the audience on a project instead of inferring it from titles; plan separate daily slots per audience.
7. **Smarter feedback loop:** normalise by age, include watch percentage, use `favorite`, apply to manual ranking, show the effect per clip.
8. **Rights workflow:** capture source type/where obtained at import, show per-source skip reasons on the queue, allow attaching a licence screenshot or note, and expire permissions.
9. **Move media checks into jobs** (audio/picture review) and store results.
10. **Testing:** add tests for B1–B3/B7, a worker-loop test with an injected clock, a queue test against the real `ShortService`, populated-state UI tests for Insights and Upload, a two-worker test, `pytest-cov` in CI, and `pip-audit` in CI.
11. **Dependencies:** declare `filelock` (minimum patched version) explicitly; pin or bound yt-dlp; add Renovate/Dependabot-style review.
12. **Docs:** update `USER_GUIDE.md`, README and page wording to the six-section navigation.
13. **Tech debt:** split `services/shorts.py` (1163), `app/views/editor.py` (1074), `core/shorts.py` (1030), `core/signals.py` (982); consolidate the four analytics tabs and duplicated table-building code in `ui/`; review the 24 broad `except` blocks.
14. **Authentication** if the app is ever reachable beyond localhost: a local password or reverse proxy with auth, and a startup warning when bound to a non-loopback address.

---

## 11. Prioritised roadmap

| # | Item | Why now | Needs you? |
|---|---|---|---|
| P0-1 | Real validation run (runbook) and label real clips | Everything else rests on unproven assumptions | Yes: Mac, footage, Google sign-in |
| P0-2 | Fix B2, B3, B7, B8 with tests | Small, certain, protect rights and queue trust | No |
| P0-3 | Worker durability + health display (B1) | The headline "automatic" feature does not run unattended | No (service install on Mac later) |
| P1-1 | Persist audio/picture results; gate queue approval on review (B4) | Closes the publish-without-looking path | No |
| P1-2 | Today as the single hub; merge Upload package + Upload | Largest usability problem | No |
| P1-3 | Audience from YouTube reports; per-audience daily slots; fix B9 | Core product requirement | Needs analytics access to verify |
| P1-4 | Feedback loop v2 (age-normalised, retention-aware) (B5) | Avoid learning from a biased signal | No |
| P2-1 | Discover v2: saved topics, history, "send to Import", Trends when available | Research workflow | Trends needs approval |
| P2-2 | Rights workflow (provenance, expiry, attachments) | Safer scaling | No |
| P2-3 | Test additions and CI (`pytest-cov`, `pip-audit`) | Guard the above | No |
| P3-1 | Decompose the largest modules; docs refresh; accessibility pass | Maintainability | No |
| P3-2 | Optional authentication/remote access | Only if you expose the app | Decision |

---

## 12. Open questions for you

1. Should the queue require the audio/picture review before approval? (Recommended: yes.)
2. Which time zone defines "today" for the queue?
3. Should manual uploads keep accepting unverified rights after you confirm them, or follow the queue's stricter rule?
4. Do you want a launchd service installed for the worker on your Mac?
