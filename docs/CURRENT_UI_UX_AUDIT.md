# Current UI/UX audit (2026-12-12)

**Method.** The app was launched locally on an empty database. All 13 pages (7 main, 6 hidden under "Show all tools")
were opened in headless Chromium at 1440x900 and 390x844. Screenshots were read for Home, My Shorts, Analytics and
Settings; the other pages were checked for rendering errors, horizontal scroll and text content only.
**An empty database means no data-filled state, video preview, or editor was seen.** Those parts below come from source.

Result of the automated pass: no page showed a traceback, and none scrolled horizontally at 390 px.

## What is good
Dark theme with one accent colour, consistent hero banner per page, material icons, tabs for sub-areas, useful empty
states ("No Shorts yet. Open Home to produce some") and a live caption preview on drawn sample art. It is a coherent
design, not a default Streamlit page. It is not a "professional SaaS" look: it is still Streamlit's sidebar, tabs and
forms.

## Navigation problems
- 7 items in the main sidebar plus 6 hidden behind a toggle. Hidden pages are reachable by URL, so "hidden" is cosmetic.
- The product is named **IftyClips** in the sidebar and **IftyEdits AI Studio** everywhere else.
- A task is split across pages: make (Home) > review (My Shorts, Clip Editor) > prepare text (Publish, hidden) > approve
  (Upload) > time it (Schedule) > measure (Analytics). Upload and Schedule each rebuild the same details form.
- "Dashboard" (hidden `overview.py`) and "Home" are two start pages.

## Page inventory

| Page | Purpose | Backed by | Verdict |
|---|---|---|---|
| Home (510 lines) | Paste a link, choose layout/subtitles/count, produce Shorts | `production.py`, job queue, `url_ingest` | Implemented. One screen, 4 decisions before the button. Needs the permission tick on every link. |
| My Shorts (208) | Gallery of exports, production runs | `exports`, `shorts` storage | Implemented. Empty state fine. |
| Upload (624) | One-screen YouTube approval | `quick_upload`, `youtube_upload` | Implemented, stub-tested only. Long page; now six quality ticks plus the details. TikTok view inside. |
| Schedule (292) | Pick Shorts and publish times | `quick_upload.submit` with `publish_at` | Partial: a one-off picker, not a daily queue. |
| Analytics (5 tabs) | Reach, best time, videos, Zero Views Doctor, 14-day experiment | Analytics API, stored reports | Implemented against stubs. Shows "not set up" without a connection. |
| What to Clip (125) | YouTube search for most-viewed videos on a topic | `research.py`, `search.list` | Partial: one search, 100 a day, no trends, no scoring. |
| Settings (355) | Storage, processing, AI, YouTube, diagnostics | `config`, `ai_settings` | Mostly read-only: "change values with environment variables, then restart". |
| Dashboard / Import / My Videos / Clip Editor / Queue / Guides (hidden) | Source library, editor, jobs, help | various | Implemented. The editor is 1,074 lines and the most complex view. |

## Cross-cutting findings
1. **Settings cannot change settings.** The hero says to edit `.env` and restart. For a non-technical owner this is the
   largest usability gap.
2. **Terminology:** "Production runs", "Tools", "What to Clip", "Package", "Readiness", "Moments you definitely want"
   mix three vocabularies (video editor, publisher, analyst).
3. **Step count** to publish one Short from a link: paste, tick permission, choose layout, Get Shorts, wait, open My Shorts,
   open the Short, Upload, answer audience, tick six checks, Approve, wait for worker = about 12 actions across 4 pages.
4. **No cross-page state of "today":** nothing says "2 Shorts are due today" or "your queue is empty".
5. **Responsive:** no overflow at phone width, but the editor, tables and the two-column Upload form were not verified at 390 px with data.
6. **Loading and errors:** `notify.error_once`, spinners and toasts exist. Failure text is plain language, which is good.
7. **Accessibility:** not tested (no keyboard or contrast audit run).
8. **Worker dependency:** uploads, renders and downloads need the background worker. The UI only says so in captions.
