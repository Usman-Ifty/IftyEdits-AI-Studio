# AI providers

The studio can use a model for four things:

- rank the suggested moments of a video for your channel (score, title and reason);
- write the English subtitles from the transcript (if this fails, the local translation is used);
- write titles, description, hashtags and tags, aimed at YouTube search;
- give the advisory content review.

This is optional: without one you write the upload text yourself, moments are ranked by the
studio's own score and subtitles are translated on this Mac. Describe your channel in
`IFTYEDITS_CHANNEL_PROFILE` so picks and text suit it. A score or good upload text cannot
promise views.

## Choose a provider (Settings → AI writing and review)

| Mode | What happens |
|---|---|
| Local model only (default) | Only the model at `IFTYEDITS_LLM_BASE_URL` is used: Ollama on this Mac, or an online service such as Gemini. No request goes to Anthropic. |
| Claude only | Only Claude is used. If it fails you get the error; nothing else is tried. |
| Hybrid | Claude first. If Claude cannot answer (no key, outage, rate limit, limit reached), the local model is used and the result says so. Choosing Hybrid is your permission for this. |

Every generated result and review shows the provider and model that wrote it, for example
`claude:claude-opus-5-5` or `ollama:llama3`. The choice is saved in the local database and
survives restarts. If nothing is configured the studio says what is missing and keeps your data.

## Set up Claude

1. Create an API key at console.anthropic.com and add API billing. A Claude chat subscription is
   not API access.
2. Put the key in `.env` (never in Git): `ANTHROPIC_API_KEY=...`. Do not paste it into chat or the
   terminal output. The key is never shown in the app, logged or stored in SQLite.
3. Optionally set `IFTYEDITS_CLAUDE_MODEL` (default `claude-opus-5-5`).
4. Add `IFTYEDITS_AI_PROVIDER=claude` to `.env`, restart the app, and check Settings → AI
   writing and review. A choice saved there overrides `.env`, as does a saved reply limit.

For `claude-opus-5-5` and `claude-sonnet-5-5` at `api.anthropic.com`, the studio asks Anthropic
to answer a declined request with its default fallback model (beta
`server-side-fallback-2026-07-01`). A request that is still declined is reported as an error.

Privacy: Claude is an online service. Transcript text, the video title and your channel
description are sent to Anthropic when clips are made, subtitles are written, metadata is
generated or a review is run. Audio and video are not sent. Use Local mode for anything private.

## Set up Google Gemini (free tier)

Gemini is reached through its OpenAI-compatible address, so it uses the "local model" settings.

1. Create a key at <https://aistudio.google.com/apikey> and restrict it to the Gemini API.
   Google's terms require you to be 18 or older.
2. Add to `.env` (never in Git, never in chat):

   ```
   IFTYEDITS_AI_PROVIDER=ollama
   IFTYEDITS_LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
   IFTYEDITS_LLM_MODEL=gemini-3.6-flash
   IFTYEDITS_LLM_API_KEY=your-key
   IFTYEDITS_LLM_FALLBACK_MODELS=gemini-3.5-flash-lite,gemini-3.1-flash-lite
   ```

3. Restart the app. In Settings → AI writing and review the model shows as **Online model**.
   A provider choice saved there overrides `.env`.

Privacy: on the free tier Google's terms (effective 2026-03-23) say submitted content and replies
are used to improve its products and may be read by human reviewers. Different terms apply in the
EEA, the UK and Switzerland. Rate limits are shown in Google AI Studio and can change; on
2026-11-28 the free tier answered `gemini-3.6-flash` with a limit of 20 requests a day.

A request answered with 429 or 503 is retried up to `IFTYEDITS_AI_MAX_RETRIES` times, waiting
20 s and then 40 s (or what the service asks, at most 60 s). A 429 that names a per-day limit is
not retried; the message says when the limit resets.

With `IFTYEDITS_LLM_FALLBACK_MODELS` set, a model that is out of its daily limit, still rate
limited or busy (HTTP 500, 502, 503, 504) is passed over and the next one is asked. A model whose
day is used up is not asked again until its reset (or the app restarts). A wrong key or an
unusable answer from the first model does not switch. Each model has its own limit; those of the
lite models have not been checked. Lite models are smaller, so their titles may be weaker.

If no model answers, clips keep the studio's own ranking and subtitles are translated on this
Mac. Results are labelled with the model that answered, for example
`ollama:gemini-3.5-flash-lite`.
Tried against the live service on 2026-11-28 with made-up sample text: `gemini-3.6-flash` and
`gemini-3.5-flash-lite` wrote subtitles, ranked clips and drafted upload text; `gemini-3.8-flash`
answered 503 or timed out. Quality on a real video has not been judged.

## Paid Gemini thumbnail pictures

Optional, and separate from the writing model above. Gemini image models are not part of the free
tier: on 2026-11-29 the free key was answered 429 with a limit of 0 for three image models.

1. In Google AI Studio, create a key in a project with billing turned on. This costs money.
2. Add `IFTYEDITS_IMAGE_API_KEY=your-key` to `.env` and restart.

Each press of **Draw with Gemini (paid)** on the Upload page makes one request to
`IFTYEDITS_IMAGE_MODEL` (default `gemini-nano-banana-2.1`); nothing is retried and no other action
uses this key. The request holds one frame of the Short, your prompt, the headline and the title.
Check the current price on Google's pricing page. These requests are not counted in Settings usage.
The client follows <https://ai.google.dev/gemini-api/docs/image-generation> and has been tested
only against a local stand-in, never against a paid key.

The free thumbnail needs no image key. It asks the writing model for a headline and look, sending
the title, your prompt and the transcript of the Short, and counts as `thumbnail` in usage.

## Set up the local model (Ollama)

Install Ollama yourself and pull a model; the studio never installs or downloads one. Then set
`IFTYEDITS_LLM_MODEL` (and `IFTYEDITS_LLM_BASE_URL` if it is not the default
`http://127.0.0.1:11434/v1`) in `.env` and restart. "Check local connection" in Settings tests
that the endpoint answers; it sends no prompt.

## Status vs. test (Settings)

Four states are kept apart: key/model **configured**, endpoint **reachable** ("Check local
connection", also lists installed models), a **live answer** ("Test Claude" / "Test local model",
one tiny synthetic request, no project data; the Claude test uses a few real tokens), and
**unavailable** (the reason is shown). Pills say "not tested" until you run a test.

## Requests made while producing Shorts

Besides ranking moments, writing subtitles and upload text, each production sends one
`clip-scenes` request: the transcript around the chosen moments, to ask where each scene starts
and ends. It counts toward usage and limits.

## Usage and limits

Settings shows this month's requests and tokens per provider, an estimated Claude cost, and the
latest requests (no prompt text is stored).

- Token counts are what the provider reported. A missing count stays unknown.
- Cost is estimated only when you set `IFTYEDITS_CLAUDE_PRICE_INPUT_PER_MTOK` and
  `IFTYEDITS_CLAUDE_PRICE_OUTPUT_PER_MTOK`; otherwise it shows "unknown". Prices are never guessed.
- Monthly USD budget and monthly token limit (0 = none). A warning appears at 80%. With "Stop Claude
  requests when the limit is reached" on, further Claude calls are blocked before they are sent.
  A USD limit without prices cannot be checked; with the hard stop on, Claude stays blocked until
  prices are set or the limit is removed. A token limit works without prices.
- "Largest reply per request" caps the output tokens asked for.
- Local model requests are recorded but are never counted as an Anthropic charge.

## Limitations

- The Claude client was tested against a local stub of the Messages API and was not run against
  the live service in this project.
- Usage counts only requests made by this studio, on this computer; it is not your Anthropic
  invoice. Check console.anthropic.com for the authoritative bill.
- Calendar months are UTC.
- A Claude answer that is invalid or cut off is reported, not retried on the local model.
