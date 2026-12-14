# Trend research audit

**Current state:** "What to Clip" runs one `search.list` for the most viewed videos on typed words since a date, then
groups creators and shared title words (`core/research.py`). No scheduling, no niches, no history, no scoring. It does not
invent search volume (its own docstring says so).

## Sources

| Source | Gives | Access | Free limits | Allowed to automate? | Verdict |
|---|---|---|---|---|---|
| YouTube Data API `search.list`, `videos.list`, `channels.list` | Titles, views, likes, comments, publish time, licence flag, channel | Official, API key or OAuth | 10,000 units/day; search 100 units | Yes, within the API Terms | **Core source.** |
| `videos.list chart=mostPopular` (per region and category) | Currently popular videos | Official | 1 unit per call | Yes | **Best free trending signal, not yet used.** Cheap. |
| YouTube Analytics API | Your own channel only | OAuth | Quota separate | Yes | Own data only. |
| Google Trends | Relative interest over time | Website has no API. An official **alpha** API was announced July 2025, by application, rolling access, no "Trending Now" ([Google](https://developers.google.com/search/apis/trends)). I did not find its current status. | Alpha | Only via the official API | Apply for access; do not scrape. |
| YouTube Studio "Trends"/Inspiration | Channel-specific ideas | Studio UI only, no API | n/a | No | Manual reference. |
| vidIQ | Keyword scores | No public documented API found; an MCP server needing an account exists ([listing](https://vidiq.com/es/mcp/)); paid tiers | Account | Terms unchecked | Do not depend on it. |
| TubeBuddy | Keyword tools | API terms not confirmed | n/a | Unchecked | Do not depend on it. |
| yt-dlp "most replayed" heatmap | Per-video replay curve | Via yt-dlp on a given video | n/a | Subject to YouTube terms | Already used; per video, not for discovery. |
| Reddit, RSS, game news feeds | Topic buzz | Official APIs or RSS vary | varies | Check each terms | Possible free extras; unverified. |

## Which metrics can be measured
- Measured from the API: views, age, likes, comments, channel, duration, licence, title/tags. Views per day is computed.
- Only estimable: demand (from Trends relative values), growth (views/day vs earlier results), competition (count of strong results), engagement (likes/views).
- **Not obtainable free and officially:** search volume, true competition scores, hourly views, audience demand.
- Source rights: licence flag only marks Creative Commons. It cannot say who owns the footage.

## Proposed score (labelled as an estimate)
`opportunity = freshness x growth x engagement x shorts_fit`, minus `rights_risk` and `production_difficulty`. Each factor shown with its raw numbers; weights set by you; never shown as "demand". Store daily snapshots in SQLite so growth is real, not guessed.

## Build plan
1. Daily job: `mostPopular` for chosen regions/categories (1 unit per call, as far as I know; check the quota calculator) plus up to 20 searches (2,000 units).
2. Save snapshots; compute growth between days.
3. Optional Google Trends alpha if granted.
Complexity: medium (needs the scheduler).
