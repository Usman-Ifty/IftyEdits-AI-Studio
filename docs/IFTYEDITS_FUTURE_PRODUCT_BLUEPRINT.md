# Future product blueprint (proposal, not a decision)

## Principle
Keep the working engine; change how it is organised and what feeds it. Do not rebuild. Free-first; every paid step opt-in.

## Recommended navigation: five workspaces instead of 7 + 6
| Workspace | Replaces | Contains |
|---|---|---|
| **Today** | Home, Dashboard, Schedule (partly) | Today's queue (due, uploading, failed), next scheduled Shorts, worker status, one "needs your attention" list, quick paste-a-link. |
| **Discover** | What to Clip | Daily ideas, niches, saved searches, source rights chip on every idea, "send to Create". |
| **Create** | Home form, My Videos, Clip Editor, My Shorts, Import | Source > candidates > editor > preview > quality check, as one flow with a stepper. |
| **Publish** | Upload, Schedule, Publish (hidden) | Queue calendar, details form once, approvals, playlist, verification result. |
| **Insights** | Analytics, Zero Views Doctor, experiment | Channel health, per-Short results, learning notes. |
| Settings (utility, bottom) | Settings | Editable settings, accounts, AI, storage, diagnostics. |
"Today" is the default; Guides become inline help.

## Architecture changes (in order)
1. **Worker scheduler** with a `schedules` table: daily research, analytics refresh, queue fill. (medium)
2. **Editable settings** stored in SQLite (`ai_settings` already shows the pattern). (small)
3. **Evaluation set and clip-quality harness**; **burned-in text detection**; **LLM judge filter**; **local embeddings** for topic boundaries. (medium to large)
4. **Source-rights first flow**: source type before download. (small)
5. **Feature record per published Short** + analytics snapshots at fixed ages. (medium)
6. **Playlists**; **daily cadence setting**. (small)
7. **Discover**: `mostPopular` charts + saved searches + growth snapshots; Google Trends if the alpha is granted. (medium)

## Design system (for the later UI prompt)
- Keep the dark near-black navy base and a single indigo accent already in use; add a light theme only if wanted.
- Semantic colours: success, warning, danger, info; never colour alone for status (icon + text).
- Type: one sans family, 4 sizes (page title, section, body, caption), numbers in tabular figures.
- Spacing: 8 px grid; page max width about 1100; cards with one border style.
- Components: status chip, queue row, source card with rights chip, clip card with score parts, stepper, empty state with one primary action, toast + inline error, confirm dialog for risky actions.
- Video preview: 9:16 player with caption safe-area overlay toggle, jump to hook, audio meter; side-by-side candidates.
- Analytics: lead with one verdict sentence and its evidence, then charts; always show sample size; label unavailable metrics.
- Responsive: single column under 768 px, bottom tab bar for 5 workspaces.
- Streamlit limits: custom navigation, drag-drop queues and a calendar are awkward. Decide in the UI phase whether to stay on Streamlit with custom components, or move the front end to FastAPI plus a web UI (the architecture rules already reserve `api/`).

## Not promised
Views, growth, or "viral" outcomes.
