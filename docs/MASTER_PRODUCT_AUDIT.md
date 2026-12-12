# Master product audit (2026-12-12)

**Branch** `claude/zen-dirac-t6si07` (= `feat/face-framing` 8d04286 plus uncommitted work from 2026-12-08: upload read-back,
Zero Views Doctor, quality gate, audio review, experiment log). Nothing is merged to `main`, nothing pushed.
**Inspection depth, honestly:** I read the navigation, research, rights, signals/candidates/scoring cores, the YouTube upload
and analytics paths, config, job queue, migrations list, existing docs and grep results, and rendered all 13 pages on an empty
database. I did **not** read all ~31,000 lines, did not run the app with real media, and never called Google, Claude, Gemini or
Ollama. Quality claims are therefore design claims.
Detail documents: UI/UX, clipping engine, YouTube, trends, rights, AI/cost, analytics, architecture, security, blueprint.

## 1. Overall health
**Engineering: good. Product: a solid single-creator clip-and-publish tool that is unproven on real data and is not yet a research, scheduling and learning platform.**
Lint, types and 2061 tests pass; layering is respected; originals are protected. What is missing is validation: no real upload, no real analytics, no real LLM, no measured clip quality.

## 2. Feature classification

| Feature | Class |
|---|---|
| Local file import, hashing, vault, library | Fully implemented |
| Link import via yt-dlp, heatmap | Implemented; real network unverified |
| Transcription (faster-whisper, word times) | Implemented; Hindi/Urdu quality unverified |
| Roman Urdu / Hindi captions | Partial (rule-based romanization; Hindi shaping tests skipped on this machine) |
| Signals, candidates, scoring, ranking | Implemented, heuristic, **unvalidated** |
| Learning from favorites/rejections | Partial |
| LLM ranking and metadata (Claude/Gemini/Ollama) | Implemented in code; **unverified** (never run for real) |
| Gemini clip watching | Unverified |
| Face framing, mouth-motion speaker pick | Implemented, tested on synthetic media; no diarization |
| Caption rendering and safe area | Implemented |
| Thumbnails (local) / Gemini images (paid) | Implemented / opt-in, unverified |
| Metadata, rights checklist, safety review | Implemented; the rights check verifies nothing by itself |
| Upload, scheduling via `publishAt` | Implemented; **stub-tested only** |
| Post-upload verification | Added, stub-tested |
| Analytics, Zero Views Doctor, experiment log | Implemented; stub-tested |
| Trend research | **Partial** (one search) |
| Daily topic recommendations, daily queue, playlists | **Not implemented** |
| Scheduled/background automation | **Not implemented** |
| Learning from analytics | **Not implemented** |
| Semantic (embedding) understanding | **Not implemented** |
| Mocked or placeholder UI | None found; the Settings page is mostly read-only |
| Broken | None observed; the one failing test is root-only |

## 3-8 Summary of the findings
- **UI:** coherent but 7+6 pages split one workflow; Settings cannot edit; naming inconsistent; about 12 actions to publish one Short.
- **Clipping:** rule-based; no meaning-level understanding, no burned-in-text detection, no evaluation set. Biggest lever: build the evaluation set and an LLM/embedding filter.
- **YouTube:** the private-lock for unaudited API projects is the top unresolved risk and conflicts between Google's page and the repo's notes. Playlists and a daily queue are missing.
- **Trends:** the free official sources give relative and observed numbers, not search volume. Google Trends API is alpha by application.
- **Rights:** the product's headline workflow (clip popular third-party videos) is the policy risk. The checklist is a record, not a check.
- **AI:** everything can be $0 using local Whisper plus a local or free-tier LLM, at the price of a 20-requests-a-day free tier (as last observed) or lower quality.

## 10-11 Future architecture and navigation
See `IFTYEDITS_FUTURE_PRODUCT_BLUEPRINT.md`: Today, Discover, Create, Publish, Insights, plus Settings; a worker scheduler.

## 12-13 Roadmap and complexity

| # | Work | Size |
|---|---|---|
| 1 | One real upload and read-back; settle the private-lock question | small, needs you |
| 2 | Clip evaluation set + metrics | small-medium |
| 3 | Editable settings | small |
| 4 | Source-rights-first flow | small |
| 5 | Worker scheduler + queue cadence + playlists | medium |
| 6 | LLM judge filter, burned-in text detection, embeddings | medium-large |
| 7 | Discover (mostPopular, snapshots, Trends alpha) | medium |
| 8 | Feature records + snapshot analytics + bounded prior | medium |
| 9 | UI restructure into workspaces | large |

## 14 Decisions and credentials needed
1. Authorize one real upload test (Google sign-in) and allow analytics.
2. Is clipping third-party videos in scope, or only own/permission/CC sources?
3. Stay on Streamlit for the redesign, or add a web front end?
4. Which free LLM path: local Ollama (which model) or Gemini free tier?
5. Apply for the Google Trends API alpha?
6. Approve upgrading `filelock`, and commit/push of the pending work.

## 15 Next steps for the UI phase
Decide items 3 and 2 first; take the page inventory and workspace map from the blueprint; extract the shared details form (Upload and Schedule duplicate it); make Settings editable; then build Today and Create before the others.
