#!/usr/bin/env bash
# Stop the IftyEdits instance that start.sh (or the LaunchAgent) started.
# Only the process recorded in data/run/studio.pid, and only if its command line is
# `iftyedits ui`, is signalled. Nothing is ever stopped just because it uses the port.
set -euo pipefail
# shellcheck source=scripts/studio_common.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/scripts/studio_common.sh"

if studio_agent_loaded; then
    studio_say "The LaunchAgent is loaded and would restart the app; unloading it for this login."
    studio_say "(It starts again at next login. Remove it for good: scripts/launchagent.sh uninstall)"
    launchctl bootout "gui/$(id -u)/$STUDIO_AGENT_LABEL" || true
fi

if ! pid="$(studio_recorded_pid)"; then
    if studio_healthy; then
        studio_say "A dashboard answers on port $STUDIO_PORT but was not started by start.sh;"
        studio_say "left running. Stop it where it was started (e.g. close its Terminal window)."
    else
        studio_say "IftyEdits is not running."
    fi
    exit 0
fi

studio_say "Stopping IftyEdits (pid $pid)..."
kill -TERM "$pid" 2>/dev/null || true
for _ in $(seq 1 60); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
done
if kill -0 "$pid" 2>/dev/null; then
    studio_say "Still running after 60 s; forcing pid $pid."
    kill -KILL "$pid" 2>/dev/null || true
fi
rm -f "$STUDIO_PID_FILE"
studio_say "Stopped."
