"""Guides & Help: what the studio does and how to use it, as it works today."""

from __future__ import annotations

from contextlib import closing

import streamlit as st

from iftyedits.config import Settings
from iftyedits.core.shorts import MAX_CLIP_S, MIN_CLIP_S
from iftyedits.core.sources import PERMISSION_NOTICE
from iftyedits.services.journey import latest_progress
from iftyedits.storage.db import open_database
from iftyedits.ui import theme

settings = Settings.from_env()

st.markdown(
    theme.hero(
        "Guides & Help",
        "Turn a long video into several vertical Shorts. Everything runs on this computer.",
    ),
    unsafe_allow_html=True,
)

with closing(open_database(settings.db_path)) as conn:
    flags, name = latest_progress(conn)
st.markdown("**Your progress**" + (f" · latest video: {name}" if name else ""))
st.markdown(theme.journey(flags), unsafe_allow_html=True)

st.subheader("The fast way")
st.markdown(
    theme.steps(
        [
            "Open Home and paste a YouTube link. For a video file on this Mac, switch on "
            "Show all tools and open Import.",
            "Press Get Shorts. One job downloads or copies the video, prepares the "
            "audio, transcribes the speech, finds the best moments and renders each one.",
            "Watch the stages on Processing Queue. You can cancel at any time; "
            "finished Shorts are kept.",
            "Open My Shorts to see every finished MP4 and where it is saved.",
            "Gaming or reaction video with a face camera? The camera goes on top and the "
            "game below, filling the screen. Captions are translated into English. Options "
            "changes the picture layout and caption language.",
            "Want to change one? Open it in the Clip Editor (Edit Short) to trim, change the "
            "layout or captions and export again.",
            "Prefer to choose the moments yourself? Tick Review the picks before rendering; "
            "the studio lists what it would make and renders nothing until you run it again.",
        ]
    ),
    unsafe_allow_html=True,
)

st.subheader("Step by step")
with st.expander("1. Get a video in"):
    st.markdown(
        "- **YouTube link:** paste a normal watch, `youtu.be` or Shorts link. Playlists, "
        "channels and live streams are not accepted.\n"
        "- **Local file:** type a path on this Mac. The file is copied into a protected, "
        "read-only vault; your original is never changed.\n"
        "- The same video is only stored once, even if you add it again."
    )
    st.info(PERMISSION_NOTICE)
with st.expander("2. Prepare and transcribe"):
    st.markdown(
        "Preparation extracts 16 kHz audio, a 720p proxy and a thumbnail. Transcription "
        "uses a speech model that runs locally. **The first run downloads the model** "
        "(My Videos > Transcripts shows sizes). Videos without speech produce no suggestions."
    )
with st.expander("3. Review clip suggestions"):
    st.markdown(
        "Clip Editor > Review candidates ranks moments by score and shows **why** each "
        "scored as it did: "
        "hook, context, payoff, pacing and more. A score describes how well a moment "
        "stands on its own; it is **not** a prediction of views. Favourite or reject "
        "suggestions; rejected ones are skipped by automatic production."
    )
with st.expander("4. Edit a Short"):
    st.markdown(
        f"Open a suggestion with Edit as a Short. Length must be {MIN_CLIP_S:.0f} to "
        f"{MAX_CLIP_S:.0f} seconds. **Framing** has a crop slider and *Auto-frame*. "
        "Auto-frame looks at frames across the clip. With the face model installed "
        "(`iftyedits models download yunet`) it follows faces; otherwise it picks the "
        "busiest part of the picture. It pans slowly and jumps only at scene cuts. It "
        "never identifies anyone and can miss, so check the crop guide. "
        "The mode shown above the slider tells you whether the crop is *Auto-follow* or "
        "*Manual*: moving the slider or the trim by hand switches to manual, and automatic "
        "production never overrides a crop you set. **Captions** has presets (Clean creator, "
        "Bold punchy, Cinematic, High contrast mobile and more), size, colours, position, "
        "optional key-word colouring and per-line text corrections. Make a quick preview "
        "before the full export."
    )
with st.expander("5. Export and find your files"):
    st.markdown(
        "Each Short is its own 1080x1920 MP4 with audio, checked after rendering. "
        "Existing files are never overwritten; a new version gets a new name."
    )
    st.code(f"{settings.exports_dir}/shorts/<video-name>-v<id>/", language="text")

with st.expander("6. Upload and see how it performs (optional)"):
    st.markdown(
        "With YouTube connected (Settings), **Upload** shows one screen per Short: title, "
        "description, your own or a made thumbnail, made for kids, visibility, and the exact "
        "details. Pressing **Approve and upload** also confirms that you watched the video and "
        "may use its source. It is sent as Private unless you choose Unlisted or Public. "
        "Clip Editor > Upload package has the rights record and safety review. "
        "**Analytics** then shows views and likes when you press Refresh numbers, and watch "
        "time if you allow detailed analytics. It only reads from YouTube."
    )

with st.expander("What the scores mean"):
    st.markdown(
        "Each suggestion gets 0 to 100 from thirteen parts: hook, completeness, context, "
        "payoff, pacing, speech clarity, content density, emotion, energy and others. "
        "**75+ strong, 55+ promising, 35+ mixed, below weak.** The score says how well a "
        "moment stands alone; it cannot predict views, and it does not judge rights or "
        "platform rules. Open a suggestion in the Clip Editor to see every part, the "
        "strengths and the weaknesses."
    )
with st.expander("When something fails"):
    st.markdown(
        "- A failed Short does not stop the others; the Processing Queue shows which ones failed "
        "and why in plain words.\n"
        "- Press **Retry** on a failed or cancelled job. Finished stages are reused, so only "
        "the missing work runs.\n"
        "- If the app or the worker was closed mid-job, start it again: interrupted jobs are "
        "recovered and no original is ever changed.\n"
        "- Exports are never overwritten; a repeat export gets a new file name."
    )

st.subheader("Good to know")
st.markdown(
    "- **Formats:** " + ", ".join(settings.video_extensions) + "\n"
    "- **Needs:** FFmpeg and FFprobe installed (`uv run iftyedits check` verifies them).\n"
    "- **Your data:** videos, database and exports stay under "
    f"`{settings.data_dir}`. Nothing is uploaded unless you approve that upload yourself "
    "(optional AI writing may send transcript text to the provider you set up).\n"
    "- **Rights:** you are responsible for having permission to reuse a video; the "
    "studio cannot judge copyright, fair use or platform rules.\n"
    "- **Common problems:** *no worker running* means start `uv run iftyedits worker` "
    "(`iftyedits ui` starts one with a new dashboard; add `--start-worker` if the "
    "dashboard is already running); *private or age-restricted video* cannot "
    "be fetched; *no suggestions* usually means little speech or a very low minimum "
    "score setting."
)
