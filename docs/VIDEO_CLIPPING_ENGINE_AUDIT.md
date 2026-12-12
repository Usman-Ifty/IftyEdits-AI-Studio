# Video clipping engine audit

**Evidence base:** source of `core/signals.py`, `candidates.py`, `scoring.py`, `adapters/faces.py`, `speaker.py`,
`services/clip_analysis.py`, `production.py`; the earlier GTA 6 experiment (`docs/GTA6_CLIPPING_EXPERIMENT.md`);
passing unit tests. **No real-footage evaluation was run in this audit**, so every claim about quality below is
about design, not measured output.

## Pipeline as built
import (hash-checked copy) > proxy + 16 kHz audio > faster-whisper words > sentences rebuilt from word times >
signals (13 transcript cues, silence and loudness peaks, scene cuts) > candidate drafts around anchor signals > score
(weighted components: hook 0.16, context, narrative, payoff, clarity, pacing, quality, coherence, density, with penalties)
> rank (favorites, rejections, category bias) > YuNet face detection and mouth-motion speaker pick > 9:16 crop > Python
caption overlay > FFmpeg render. Optional: an LLM re-ranks, and Gemini can "watch" a small copy of a clip.

## Why clips come out bad: root causes

| Symptom | Cause in this code |
|---|---|
| Starts mid-thought | Start is chosen from sentence boundaries and wording (`start_quality`: connector words, pronoun opener, pause before). It never checks **meaning**. A sentence that begins "So, the thing is" passes; a sentence needing the previous one passes if it has a fresh noun. |
| Weak hooks | The hook score is a **lexicon** (`hook_strength`) plus question detection. It rewards hook wording, not whether the first 2 s are interesting. English-only for wording cues; Hindi/Urdu/Roman Urdu get fewer signals. |
| Lacks context | Context is estimated from pronouns and pauses, not from "does a viewer need earlier material". |
| Ends abruptly | `end_quality` favours terminal punctuation and pauses; word timing errors move it. |
| Wrong captions | Whisper small-class on Hindi/Urdu is the weak point, then rule-based romanization (`romanize.py`). |
| Crops existing subtitles | The crop is a face/centre window. Nothing detects burned-in text. |
| Irrelevant visuals | Scene cuts are the only visual event signal. No object, action or game-event detection. |
| Poor pacing / dead air | Silence is a signal and captions skip it, but nothing trims inner silence or filler. |
| Incomplete story | Story arc = presence of story words and several sentences. |

## Capability check

| Capability | State |
|---|---|
| A. Context-aware selection | Partial, heuristic (above). |
| B. Semantic understanding of conversations | **Not implemented locally.** No embeddings. Only the optional LLM re-rank reads the transcript. |
| C. Story arc detection | Partial (wording and length). |
| D. Multiple candidates | Implemented, with near-duplicate merge and a shorter alternative per anchor. |
| E. Visual event detection | Scene cuts only. Gemini "watch" exists but is unverified. |
| F. Hook quality scoring | Implemented, lexical. |
| G. Completeness scoring | Implemented as start/end/payoff scores, heuristic. |
| H. Audio quality checks | Loudness peaks and silence in analysis; measured export review added 2026-12-08 but not shown in any page. |
| I. Automatic rejection of poor candidates | Penalties and a quality floor exist; not validated. |
| J. Learning from approval | Partial: favorite and rejected spans and category bias feed ranking. No learning from analytics. |
| Speaker diarization | **None.** Mouth-motion picks the talking face on a camera; audio-only speakers are not separated. |
| Heatmap ("most replayed") | The yt-dlp heatmap is read and used for link downloads (`services/highlights.py`): the only real audience signal in the pipeline. |

## Recommendations (not "raise the weights")
1. **Build an evaluation set first**: 10 hand-labelled long videos, each with 5 good and 5 bad clip spans. Report precision at 5. Without it every change is a guess.
2. **Add a local semantic layer**: sentence embeddings (e.g. a small multilingual model, about 100-500 MB, CPU) to detect topic boundaries and to ask "is this span self-contained". Free and offline. Medium effort.
3. **LLM judge as a filter, not a source**: for the top 15 candidates, one prompt (free Gemini tier or local Ollama) returning start-ok, hook-ok, complete-ok with a quoted reason. Keep the deterministic score as a fallback.
4. **Detect burned-in text** (OpenCV edge/text-region heuristic or a small OCR) and choose "fit whole picture" when found.
5. **Use the heatmap** and, later, own analytics as features.
6. **Show the measured audio review** and block export on "no audio".
Complexity: items 1 and 6 small, 3 and 4 medium, 2 large.
