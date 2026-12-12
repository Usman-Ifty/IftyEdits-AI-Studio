# AI models and cost audit

Timing and memory figures below are **estimates from general knowledge, not measurements on your Mac**, except where marked. Benchmark before relying on them.

## What exists
| Component | Default | Notes |
|---|---|---|
| Transcription | faster-whisper `small`, CPU int8 | Local, free. mlx-whisper was a planned alternative; not present in `pyproject.toml`. |
| LLM writing and ranking | `ollama` mode at `127.0.0.1:11434`, model name empty | Nothing runs until a model is named. Ollama was never installed in any audit. Claude support is code-only: never called for real. |
| Gemini free tier | Via the OpenAI-compatible address | The project notes recorded a limit of **20 requests a day** for one model on 2026-11-28, with fallback models and retries. Free-tier content may be used by Google to improve products and read by reviewers. |
| Gemini "watch clips" | Optional | Unverified in practice. |
| Thumbnails | Local Pillow render; optional paid Gemini image model | The paid one is opt-in per press. |
| Face detection | YuNet ONNX on CPU | Local, MIT model. |

## Free-first options per task

| Task | Best free | Open-source/local | Limits and hardware | Cost |
|---|---|---|---|---|
| Transcription | faster-whisper small/medium | same; `large-v3` for Hindi/Urdu | 1-3 GB RAM for small/medium, 3-6 GB large int8; roughly real-time or faster on M1 Max for small (estimate); large several times slower | $0 |
| Semantic understanding, clip judging | Gemini free tier (20/day observed, so about 2 videos a day) | Ollama with a 7-14B instruct model (about 5-10 GB RAM), or a small embedding model (100-500 MB) | Local 7B on M1 Max: usable speed, quality below frontier models (estimate) | $0 local |
| Titles, descriptions | same LLM | same | trivial load | $0 |
| Captions (Roman Urdu/Hindi) | Whisper then `romanize.py` | an LLM transliteration pass for quality | weakest part of the stack | $0 |
| Thumbnail concepts | LLM text | local template render (exists) | | $0 |
| Thumbnail images | none good and free | local Stable Diffusion variants are heavy on Mac; use stills from the video | | paid if Gemini image |
| Trend analysis | arithmetic over API data | same | quota-bound | $0 |

## Recurring cost
Core product: **$0** if you accept the Gemini free limits or a local Ollama model. Avoid paid keys unless you want better ranking. Paid items are explicit: Claude API (billing separate from a chat subscription), Gemini image generation. Your machine's electricity and time are the real cost.

## Risks
- Free-tier quotas can make daily automation unreliable: 20 requests a day cannot rank many videos plus write metadata. Plan batching or a local model.
- Free-tier privacy: do not send private transcripts.
- Model names (`gemini-3.6-flash` etc.) change; they are pinned in `.env`, so expect breakage.
