# YouTube API verification

## What the integration uses

| Item | Fact | Where |
|---|---|---|
| Scopes | `youtube.upload`, `youtube.readonly`; `yt-analytics.readonly` only when you press Allow detailed analytics | `core/youtube.py::SCOPES`, `core/analytics.py` |
| Sign-in | Browser OAuth with PKCE and a state check, token file `0600` outside the repo, refresh handled, failure asks you to reconnect | tests in `tests/unit/test_youtube.py` |
| Channel | Read with `channels.list mine=true`; an upload to a different channel than approved is refused | `wrong_channel` |
| Upload | Resumable `videos.insert`, approval tied to a fingerprint of file hash, text, visibility, audience, channel | `adapters/youtube.py::upload` |
| Credentials in transit | Only HTTPS Google hosts (or localhost stubs) | `trusted_endpoint` |

## Post-upload verification (new)

After the upload returns an id the studio calls `videos.list part=snippet,status,processingDetails` and
compares: visibility with the approval, channel id, `uploadStatus` (`failed`, `rejected`, `deleted`),
`rejectionReason`/`failureReason`, `processingStatus`, and made-for-kids. The result is saved as JSON in
`youtube_uploads.verification` and shown on the upload card. A mismatch shows as an error; a video
YouTube does not return shows "state is unknown". The upload row stays `uploaded` because the file is on
YouTube; the verification says whether it is what you approved.

Limits: `processingStatus` can still be `processing` right after upload; the studio does not wait.
Tested against a local stub only.

## Data API versus Analytics API

| Needed | Source | Available here |
|---|---|---|
| Visibility, upload status, processing, channel, views, likes, comments | Data API `videos.list` | yes |
| Views per day, traffic sources (incl. Shorts feed), watch time, average view duration, subscribers gained | Analytics API reports | yes, after Allow detailed analytics |
| Average percentage viewed | Analytics API | read by the existing per-video report; confirm per video |
| **Shown in feed, viewed vs swiped away** | YouTube Studio only | **Not available through this integration.** |
| Copyright claims, limited ads, restrictions | YouTube Studio only | **Not available through this integration.** |
| "Shadowban" or "pushed" flag | does not exist | never reported; reach is inferred from traffic-source shares and says so |

## Not verified

Real sign-in worked in an earlier session (`docs/YOUTUBE.md`). A real upload, real read-back and real
analytics refresh have **not** been run in this audit. They need your Google authorization.
