# Security audit (updated 2026-12-12)

Scope: code reading, greps, `ruff` bandit rules, `pip-audit`. No penetration test, no real-account test.

| Area | Finding |
|---|---|
| Subprocess | Argument lists everywhere; no `shell=True`, `os.system`, `eval`, `exec`, `pickle` in `src`, `app`, `scripts`. Timeouts on ffmpeg, ffprobe, yt-dlp, audio review. |
| OAuth | PKCE, state check, token file `0600` outside the repo, refreshed and revocable (Disconnect asks Google to revoke). Refresh failure does not leak the token (tested). |
| Network | `trusted_endpoint` only sends credentials to HTTPS Google hosts or localhost stubs. |
| API keys | `SecretStr` in config, `.env` ignored, not logged or stored in SQLite per docs. Not re-grepped for every log call. |
| File imports | No browser upload widget: paths are typed and resolved; vault copies are `0444`; output paths pass `assert_safe_output_path`. |
| yt-dlp | Subprocess, no cookies, size limit, hard timeouts, cancel watcher. **Policy risk is larger than technical risk** (see rights audit). Needs regular `yt-dlp` updates. |
| Database | SQLite local file; parameterised queries; `noqa: S608` on column-list f-strings built from constants only. |
| Uploads | Fingerprinted approval, channel recheck, now six required quality ticks and a read-back of YouTube's record. |
| Streamlit exposure | Defaults to `127.0.0.1`. If someone passes `--server.address 0.0.0.0` there is **no login**; anyone on the network could use the studio, including the upload button. Not guarded in code. |
| Dependencies | `pip-audit` (2026-12-08): **30 advisories, all in `filelock 4.2.12`**, fixed in 4.3.0; transitive via `faster-whisper > huggingface-hub`. **Fixed 2026-12-12:** locked at `filelock 4.3.0` (the minimal fixed version; 4.5.2 was also available but was released the same day), `pip-audit` reports no known vulnerabilities, full suite run. `yt-dlp` was current at lock time. |
| Privacy | Claude and free-tier Gemini receive transcripts; documented in `AI_PROVIDERS.md`. Free Gemini may use content for product improvement. |
| Logging | `logging` only; Streamlit error toasts show messages. Full-content leak review not done. |
| Not reviewed | Every view for XSS (`unsafe_allow_html` is used for theme HTML; inputs rendered through it were not traced), Windows paths, macOS Trash code in `services/deletion.py`. |

Priority fixes: (1) done; (2) add a startup refusal or warning when bound to a non-loopback address; (3) trace every `unsafe_allow_html` call for user-controlled text.
