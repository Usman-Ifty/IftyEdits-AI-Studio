# Real validation runbook (run on your Mac)

**Why this exists.** The 2026-12-12 cloud session had no footage of yours, no Ollama (`127.0.0.1:11434` unreachable), no Google credentials, and its network blocked `ollama.com` and `huggingface.co`. So real media, real AI, a real private upload and real analytics are **not yet tested**. The product is **not production-ready** until all four below pass.

## 0. Setup
```bash
git pull   # after you approve and I push, or work from this checkout
uv sync --locked
uv run iftyedits check
cp .env.example .env   # then edit
```
Put in `.env`: `IFTYEDITS_YOUTUBE_CLIENT_SECRETS=...`, `IFTYEDITS_YOUTUBE_CHANNEL_ID=<your UC id>`, `IFTYEDITS_YOUTUBE_PRIVATE_ONLY=true`.

## 1. Real media (your own footage only)
```bash
uv run iftyedits import "/path/to/your-footage.mp4"
uv run iftyedits ui            # Home: paste nothing; use My Videos or the CLI
uv run iftyedits produce <video-id> --clips 3
```
Record per clip: starts at a complete thought? hook in 2 s? caption mistakes? cropped on-screen text? audio level (My Shorts shows the export). Use three source types: English talk, Urdu/Hindi talk, gameplay. Save notes in `docs/REAL_MEDIA_RESULTS.md`.

## 2. Local AI (Ollama)
```bash
ollama pull qwen2.5:7b-instruct && ollama pull llama3.1:8b
```
In `.env`: `IFTYEDITS_AI_PROVIDER=ollama`, `IFTYEDITS_LLM_MODEL=<model>`. For each model, on the same 3 clips, time one metadata generation and one clip-rank call, and note memory use (Activity Monitor). Pick the default from the results, not from this document. Keep Gemini as an optional fallback only (free tier: about 20 requests a day when last seen; Google may use free-tier content to improve products).

## 3. One private upload
1. Use a 10-30 s clip from your own footage. Mark rights **Original content**.
2. Upload page: Private, not scheduled. Tick the six checks. Approve.
3. Expected: the card shows "Checked with YouTube: reports private, upload uploaded, processing ...". An error means the read-back disagreed; **copy the message to me**.
4. In YouTube Studio confirm: private, correct channel, correct title. Do not publish.
5. Anything not private-only is refused by design while `IFTYEDITS_YOUTUBE_PRIVATE_ONLY=true`.

## 4. Real analytics
Settings > YouTube > Connect; Analytics > Videos > **Allow detailed analytics**; Reach > Refresh. A private video may show no numbers: that is expected, not a fault. Check the Zero Views Doctor tab lists your private video as "not public" (confirmed).

## Pass criteria
Media: at least 2 of 3 clips per source type usable without editing. AI: both models answer; one chosen with timings. Upload: read-back says private and matches. Analytics: refresh completes without error. Report the four results and I will update the audit.
