#!/bin/bash
# Double-click this file in Finder to start IftyClips and open it in the browser.
# Keep the window open while you work. Close it, or press Control-C, to stop the app.

cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
PORT=8501
URL="http://127.0.0.1:$PORT"

if ! command -v uv >/dev/null 2>&1; then
    echo "uv is not installed. Install it with: brew install uv"
    read -r -p "Press Return to close."
    exit 1
fi

# Open the browser once the dashboard answers (at once if it is already running).
(
    for _ in $(seq 1 90); do
        if curl -sf --max-time 2 "$URL/_stcore/health" >/dev/null 2>&1; then
            open "$URL"
            break
        fi
        sleep 1
    done
) &
OPENER=$!

echo "Starting IftyClips at $URL"
uv run iftyedits ui --port "$PORT"
STATUS=$?

if [ "$STATUS" -eq 0 ]; then
    wait "$OPENER" # already running: let the browser open before this script ends
else
    kill "$OPENER" 2>/dev/null
    read -r -p "IftyClips stopped with an error (see above). Press Return to close."
fi
exit "$STATUS"
