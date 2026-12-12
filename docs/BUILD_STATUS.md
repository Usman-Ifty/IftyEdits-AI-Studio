# Build status (2026-12-12)

An honest checklist against the "finish the product" instruction. "Tested" means automated tests
with mocks or generated data. Nothing marked tested here has been run against real footage, a real
Ollama model, a real YouTube channel or real analytics: see `docs/REAL_VALIDATION_RUNBOOK.md`.

## Done in this pass

| Item | State | Evidence |
|---|---|---|
| Navigation: Today, Discover, Create, Publish, Insights, Settings | Done. Every earlier page is still reachable; the "Show all tools" toggle is gone | `tests/unit/test_ui_phase5.py` |
| Audio review in the Upload workflow ("Check the audio" beside the export) | Done; measures only, wording says to listen | `tests/unit/test_audio_panel.py` |
| Discover: audience split (English/global vs Urdu/Hindi), age, speed vs median, rights label, content gaps | Done. Audience is read from wording; gaps and speed are labelled estimates | `tests/unit/test_research_audience.py` |
| Analytics: per-audience totals | Done (title-wording based) | same file |
| Clip selection evaluation (hit rate, clean start/end) with a blind-cutting control | Done on 4 hand-labelled *synthetic* examples | `tests/unit/test_clip_eval.py`, `tests/clip_eval_data.py` |

Measured baseline on the four examples: hit rate 1.00, clean start 1.00, clean end 1.00. Blind
30-second cutting: hit rate 0.75, clean start 0.70. Four scripted examples cannot show that
selection improved on real videos. Label real transcripts and add them to `tests/clip_eval_data.py`.

## Not built (and why)

| Item | Status |
|---|---|
| Premium dark SaaS restyle | Not done. The existing theme is unchanged; only navigation moved |
| Daily queue of 1-2 Shorts, background scheduler | Not built. The worker runs jobs but nothing schedules a daily run |
| Rights-first source flow (own / permission / verified CC records with attribution) | Not built; only the licence label in Discover exists |
| Embedding-based topic understanding, speaker-aware framing, burned-in subtitle detection | Not built |
| Thumbnail upload, playlist assignment | Not verified; check `docs/YOUTUBE_AUTOMATION_AUDIT.md` |
| Editable Settings that save and validate | Not built beyond what Settings already did |
| Performance feedback loop into recommendations | Not built beyond the existing favourite/reject prior |
| Real analytics by audience from YouTube country/language reports | Not built |

## Needs your Mac or accounts

1. Real clips, Ollama benchmark, private upload and analytics refresh: `docs/REAL_VALIDATION_RUNBOOK.md`.
2. Keep `IFTYEDITS_YOUTUBE_PRIVATE_ONLY=true` for every test upload.
3. Push: the earlier 403 means GitHub access has to be reconnected before `git push`.
