# Shorts quality guidelines

Before every upload the Upload page requires six ticks (`core/readiness.py::QC_CHECKS`). The button stays
off until all are ticked, and `QuickUploadService.submit` refuses without them.

1. The hook makes sense and is not misleading.
2. The clip starts at the beginning of a thought.
3. A new viewer has enough context.
4. Captions are readable and inside the safe area (top 10%, bottom 20%, 6% sides).
5. Framing keeps the face and any on-screen text in view.
6. You listened with sound on.

Existing automatic help (wording rules, not proof): clip start and end scoring, hook score, context
score, caption safe area, face framing. Measured audio review (`core/audio_review.py`) flags: no audio
track, mean level under -35 dB, peak at or above -0.5 dB, over 25% silence, first 1 s silent. It cannot say
the audio sounds good: listen to it.

Known gap: when the source already has burned-in subtitles, the 9:16 crop can cut them. Check frame 1.
