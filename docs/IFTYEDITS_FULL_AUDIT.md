# IftyEdits full audit (2026-12-08)

Scope: branch `feat/face-framing` (62 commits ahead of `main`), checked on Linux as root.
Nothing was run against a real YouTube channel. Earlier audits (`FULL_PROJECT_AUDIT.md`,
`UI_AUDIT.md`) were reused, not repeated.

## Baseline before changes

| Check | Result |
|---|---|
| `ruff check`, `ruff format --check`, `mypy --strict` | pass |
| `pytest` | 2026 passed, 5 skipped, 1 deselected |
| Deselected | `test_vault_copy_is_read_only`: root can write a `0444` file, so it cannot pass as root |
| Skipped | real-model transcription (needs `IFTYEDITS_RUN_MODEL_TESTS=1`), 4 Hindi text-shaping tests (need Raqm/FriBiDi) |
| App | `streamlit run app/Home.py` returns HTTP 200 and `ok` on `/_stcore/health` |

## Prioritized issues

| # | Sev | Where | Problem and evidence | Status |
|---|---|---|---|---|
| 1 | P0 | `services/youtube_upload.py::run_upload` | After `client.upload` returned an id the record was marked `uploaded` and the UI said "Uploaded as private/public" from what was **sent**, never from what YouTube **holds**. A silent mismatch (visibility, channel, rejected upload) would look like success. | Fixed: the video is read back and compared, result stored in `youtube_uploads.verification` and shown |
| 2 | P0 | Upload and Schedule pages | One click "stood for" every review item, so no per-item human check of hook, start, captions, framing or audio existed. | Fixed: six ticks required, enforced in `QuickUploadService.submit` |
| 3 | P1 | Analytics | Nothing explained zero views or listed what the API cannot show. | Added Zero Views Doctor |
| 4 | P1 | Export | Audio was only judged by hand (GTA 6 notes: "audio was not listened to"). | Added measured audio review (`core/audio_review.py`); not yet shown in the UI |
| 5 | P1 | Dependencies | `filelock 4.2.12` has 30 advisories, fixed in 4.3.0. It is pulled in by `huggingface-hub` through `faster-whisper`. | Open: needs your approval to upgrade |
| 6 | P2 | `docs/PROGRESS.md` | Phases 4 to 9 are "IN PROGRESS"; nothing is merged to `main`; earlier push returned 403. | Open |
| 7 | P2 | Real-world validation | No real Claude call, no real upload, no real analytics call ever ran. | Open: needs your account |
| 8 | P2 | `tests/unit/test_originals.py` | One test cannot pass as root. | Open, not a product bug |

## Already implemented, not duplicated

Clip start and end scoring (`core/candidates.py::_Timeline.start_quality`, dangling replies, boilerplate),
hook scoring (`core/scoring.py::_hook`, weight 0.16), context scoring (`_context`), caption safe area
(`core/shorts.py` `SAFE_TOP/BOTTOM/SIDE`, `adapters/caption_render.py`, tests in
`test_caption_matrix.py`), face framing (`test_face_framing.py`, `test_reframing_matrix.py`),
rights gate and readiness checklist (`core/readiness.py`). These are scored by wording rules and were
**never validated against real viewer retention**.

## Not verified

Quality of the hook or clip start on real footage, audio by ear, upload and analytics against Google,
whether YouTube restricts or limits any video.
