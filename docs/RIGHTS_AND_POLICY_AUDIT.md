# Rights and policy audit

Not legal advice. Nothing here makes a clip "safe".

## What the rights checklist can and cannot do
`core/rights.py` records a status per source video: original, permission, licence, Creative Commons, public domain, requested,
unknown, restricted. Statuses that claim you may use the material need written evidence text, and "restricted" blocks the
readiness gate. **It verifies nothing.** It checks that you filled the fields. It cannot confirm that a licence is real, that the
uploader owns the footage, or that music inside the video is cleared.
The Home page has an "I have permission to use this video" tick; the same applies: a promise, not a check.

## Where the product pushes toward risk
1. **"Paste a YouTube link" plus yt-dlp.** Downloading a public video is not permission to edit or republish it. The Home tick is the only guard. YouTube's terms generally also restrict downloading outside its own features; that part I did not re-read for this audit and it needs your decision.
2. **"What to Clip" ranks other people's popular videos.** It warns about reuse, but the whole workflow (find a popular video, clip it) is the high-risk pattern.
3. **Creative Commons filter** only means the uploader ticked the licence. YouTube's CC licence covers only the uploader's own content, and uploaders sometimes tick it on others' footage; the code says to check ownership.
4. **Music, game audio, third-party footage inside a source** are invisible to the studio.

## YouTube policy facts checked
- YouTube's monetization policy was renamed from "repetitious" to "inauthentic content" on 15 July 2025 and described as a clarification. Reaction, clip compilations and commentary stay eligible only with significant original commentary, modification or educational or entertainment value; enforcement can remove monetization from the whole channel ([coverage](https://www.engadget.com/entertainment/youtube/never-fear-reaction-videos-are-still-allowed-under-youtubes-new-inauthentic-content-policy-222401009.html), [YouTube help](https://support.google.com/youtube/answer/1311392)). A July 2026 article reports further rewording ([Tubefilter](https://www.tubefilter.com/2026-07-13/youtube-inauthentic-content-monetization-policy-update/)). Read the live help page before relying on this.
- Reused-content review is separate from copyright claims. A clip can pass Content ID and still be limited as unoriginal.
- **Shorts requirements** (length limit, vertical or square) were not re-verified in this audit. The code's length defaults came from earlier phases.

## Recommendations
- Make source type a **required, first-class field before download**: own footage / permission with proof / CC with channel check / third-party commentary. Default for a pasted third-party link: "commentary required".
- For third-party sources, require a commentary or transformation field and show the original link and credit in the description by default.
- Keep "restricted" as a hard block; add a block for unknown music.
- Never describe any state as "cleared" in the UI; use "you confirmed".
- Build discovery around Creative Commons, own channel archives, permission requests and public-domain sources, not around "what is popular".
