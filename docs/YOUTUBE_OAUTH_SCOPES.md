# YouTube OAuth scopes and actions (as built, 2026-12-12)

No scope beyond the three below is requested, and none will be added without your written approval after this list is updated.

| Scope | Requested | Lets the app | Used for |
|---|---|---|---|
| `https://www.googleapis.com/auth/youtube.upload` | at Connect | `videos.insert` (upload), `thumbnails.set` | Uploading an approved Short and its thumbnail |
| `https://www.googleapis.com/auth/youtube.readonly` | at Connect | read channel, uploads list, `videos.list`, search | Showing which channel receives uploads, reading back the uploaded video, What to Clip search |
| `https://www.googleapis.com/auth/yt-analytics.readonly` | only when you press **Allow detailed analytics** | read your channel's Analytics reports | Reach, traffic sources, per-video numbers (read only) |

Source: `core/youtube.py::SCOPES`, `core/analytics.py::ANALYTICS_SCOPE`.

## Actions the app can take with them
Upload a video (as the visibility you approved), set its thumbnail, read your channel and videos, read analytics. It cannot delete, edit or change the visibility of an existing video, schedule on its own, or touch comments, playlists or account settings. Note `youtube.upload` itself would permit more; the limits are in the app's code, not in the scope.

## Safeguards
- Every upload needs your approval of the exact details plus the six quality ticks.
- `IFTYEDITS_YOUTUBE_PRIVATE_ONLY=true` refuses any upload that is not Private or has a publish time, at approval and again in the worker.
- Tokens are stored at `~/.config/iftyedits/youtube_token.json` (mode `0600`, outside the repo). **Disconnect** deletes the file and asks Google to revoke.
- Credentials are sent only to HTTPS Google hosts.

## Google Cloud side (you do this)
Create a Desktop-app OAuth client, add yourself as a test user, enable YouTube Data API v3 and YouTube Analytics API, save the JSON outside the repo and set `IFTYEDITS_YOUTUBE_CLIENT_SECRETS`. The app stays in "Testing" mode with refresh tokens that expire after 7 days (Google's rule for unverified Testing apps, as far as I know); you may need to reconnect.
