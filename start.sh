#!/usr/bin/env bash
# Start the IftyEdits dashboard (and worker) in the background; safe to run repeatedly.
#
#   ./start.sh              start in the background, wait until healthy
#   ./start.sh --foreground run in this terminal / under launchd (used by the LaunchAgent)
#   ./start.sh --sync       run `uv sync --locked` first (after pulling new dependencies)
# Port: IFTYEDITS_PORT (default 8501). Logs: data/logs/studio.log.
set -euo pipefail
# shellcheck source=scripts/studio_common.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/scripts/studio_common.sh"
cd "$STUDIO_ROOT"

foreground=0
sync=0
for arg in "$@"; do
    case "$arg" in
        --foreground) foreground=1 ;;
        --sync) sync=1 ;;
        -h | --help) sed -n '2,7p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) studio_die "unknown option: $arg" ;;
    esac
done

command -v uv >/dev/null 2>&1 || studio_die "uv is not installed. Install it with: brew install uv"
command -v curl >/dev/null 2>&1 || studio_die "curl is required"
[ -f "$STUDIO_ROOT/app/Home.py" ] || studio_die "app/Home.py not found in $STUDIO_ROOT"

if studio_healthy; then
    if pid="$(studio_recorded_pid)"; then
        studio_say "IftyEdits is already running (pid $pid) at $STUDIO_URL"
    else
        studio_say "IftyEdits is already running at $STUDIO_URL (not started by start.sh; left untouched)"
    fi
    exit 0
fi
if studio_port_busy; then
    studio_die "port $STUDIO_PORT is in use by something that is not the IftyEdits dashboard. \
Nothing was started or stopped. Free the port, or set IFTYEDITS_PORT to another one."
fi

mkdir -p "$STUDIO_RUN_DIR" "$STUDIO_LOG_DIR"

# Sync only when asked or when the environment does not exist yet.
if [ "$sync" -eq 1 ] || [ ! -x "$STUDIO_ROOT/.venv/bin/python" ]; then
    studio_say "Syncing the environment (uv sync --locked)..."
    uv sync --locked || studio_die "uv sync failed; fix the error above and retry"
fi

cmd=(uv run --no-sync iftyedits ui --port "$STUDIO_PORT")

if [ "$foreground" -eq 1 ]; then
    echo "$$" >"$STUDIO_PID_FILE"
    exec "${cmd[@]}"
fi

{ printf '\n=== %s start.sh: %s ===\n' "$(date '+%Y-%m-%d %H:%M:%S')" "${cmd[*]}"; } >>"$STUDIO_LOG"
nohup "${cmd[@]}" >>"$STUDIO_LOG" 2>&1 </dev/null &
pid=$!
echo "$pid" >"$STUDIO_PID_FILE"
disown "$pid" 2>/dev/null || true

for _ in $(seq 1 90); do
    if studio_healthy; then
        studio_say "IftyEdits is running (pid $pid) at $STUDIO_URL"
        studio_say "Logs: $STUDIO_LOG   Stop: ./stop.sh"
        exit 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
        rm -f "$STUDIO_PID_FILE"
        printf 'error: IftyEdits exited during startup. Last log lines:\n' >&2
        tail -n 20 "$STUDIO_LOG" >&2
        exit 1
    fi
    sleep 1
done
printf 'error: no healthy dashboard after 90 s (pid %s still running). See %s\n' "$pid" "$STUDIO_LOG" >&2
exit 1
