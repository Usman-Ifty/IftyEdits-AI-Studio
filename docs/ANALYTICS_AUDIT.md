# Analytics audit

**Real vs mocked.** No metric in the app is hard-coded. All come from YouTube responses parsed in `core/analytics.py` and `core/reach.py`.
Verified only against a **local stub**; the real API was not called in this audit. The only mock is the test stub.

| Metric | In the app | Official API? |
|---|---|---|
| Views, likes, comments | Yes (Data API `videos.list`) | Yes |
| Engaged views, watch time, subscribers gained, daily series | Yes (Analytics API) | Yes |
| Average view duration, average percentage viewed | Yes, per video | Yes ([metrics](https://developers.google.com/youtube/analytics/metrics)) |
| Traffic sources, Shorts-feed share | Yes, channel and per video | Yes |
| Shares | Field exists in storage (`shares`) | Listed in Google's metrics; not verified end to end |
| Retention curve | **No** | Possibly via the retention report; not confirmed here |
| Viewed vs swiped away, feed impressions | **No** | Studio only, per the code's own notes |
| Revenue | No | Needs a monetization scope; out of scope |

Reach is a rule over traffic-source shares: `pushed` when 50% or more of views come from Shorts feed, subscriber or related sources. It says it is not an official flag.

## Linking performance to its source, moment, hook, style
Partial. `tracked_videos` carry `project_id`, category, caption config and duration, so views can be compared by caption style and length bucket (`compare`, minimum group size). Not linked: source video, transcript text, hook type, selected span, rights status.

## Proposed feedback system
1. Store at publish time a **feature record** per Short: source id, topic, span, hook text and hook type, scores by component, duration, caption preset, framing mode, language, post time.
2. Snapshot analytics at 1, 3, 7 and 28 days; keep each snapshot.
3. Show comparisons with sample size and an explicit "not causal" note. With one creator and tens of Shorts, most differences will be noise.
4. Use performance as a **weak ranking prior** only after about 30 Shorts, as a small bounded bonus like the existing favorite bonus, never as a rewrite of the score.
5. Keep human approvals and rejections as the main training signal.
Complexity: medium.
