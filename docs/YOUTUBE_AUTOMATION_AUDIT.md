# YouTube automation audit

Reuses `docs/YOUTUBE_API_VERIFICATION.md` (2026-12-08). **Nothing here was run against Google.** Upload, read-back,
scheduling and analytics have only been exercised against a local stub; real sign-in and a channel read worked once per the project notes.

## Feature state

| Feature | State | Notes |
|---|---|---|
| OAuth (PKCE, state check, 0600 token outside repo, refresh) | Implemented, stub-tested | Scopes: upload, readonly; analytics only on opt-in. |
| Channel check before upload | Implemented | Refuses a different channel than approved. |
| Resumable upload with resume | Implemented | |
| Metadata (title, description, tags, category, kids flag) | Implemented | |
| Thumbnails | Implemented | Needs a verified channel; failure is reported, upload is kept. |
| Privacy and `publishAt` scheduling | Implemented | YouTube holds the video private and publishes it later, so scheduling **does not need the app running**. The studio never schedules without approval. |
| Processing status and post-upload verification | Added 2026-12-08, stub-tested | Reads back visibility, channel, upload and processing status. |
| Playlists | **Not implemented** (only the uploads playlist is read) | Needs `playlistItems.insert`, 50 units each. |
| Daily queue (1-2 Shorts a day) | **Not implemented** | Schedule page picks Shorts and times by hand. No cadence setting, no "fill tomorrow". |
| Daily topic recommendations | **Not implemented** | |
| Automatic analytics collection | **Not implemented** | Refresh is a button. |
| Performance comparison | Partial | `compare()` groups by length bucket and attributes. |

## API limits that matter
- Default quota 10,000 units a day. `search.list` costs 100, so about 100 searches a day (confirmed by Google's quota pages, [calculator](https://developers.google.com/youtube/v3/determine_quota_cost)).
- `videos.insert` cost is contradictory in Google's own pages: 1,600 per the calculator, about 1 per project notes, 100 per the overview ([sources](https://developers.google.com/youtube/v3/determine_quota_cost)). Check the Cloud console quota page.
- **Private lock.** Google's `videos.insert` reference says videos from API projects created after 28 July 2020 and not audited are restricted to private ([reference](https://developers.google.com/youtube/v3/docs/videos/insert)). The repo's notes believe a November 2026 revision reversed this. **The two disagree; the only safe test is one real upload and a read-back.** If the lock applies, a compliance audit is needed ([audit guide](https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits)), and API uploads of Shorts would sit private with 0 views.
- Analytics API: views, engaged views, watch time, `averageViewDuration`, `averageViewPercentage`, subscribers, traffic sources are documented ([metrics](https://developers.google.com/youtube/analytics/metrics)). I could not confirm in this audit whether the retention curve (`audienceRetention`) or per-video shares are usable here. "Viewed vs swiped away" and Shorts-feed impressions are Studio-only per the code's own notes.

## Can it support the target?
One or two scheduled Shorts a day: yes, mechanically (publishAt), once the private-lock question is settled. A persistent queue and automatic analytics need a scheduler (see architecture audit).
