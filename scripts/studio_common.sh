#!/usr/bin/env bash
# Shared helpers for start.sh, stop.sh, restart.sh and scripts/launchagent.sh (source, don't run).

STUDIO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

STUDIO_HOST="127.0.0.1"
STUDIO_PORT="${IFTYEDITS_PORT:-8501}"
STUDIO_URL="http://$STUDIO_HOST:$STUDIO_PORT"
STUDIO_RUN_DIR="$STUDIO_ROOT/data/run"
STUDIO_LOG_DIR="$STUDIO_ROOT/data/logs"
STUDIO_PID_FILE="$STUDIO_RUN_DIR/studio.pid"
STUDIO_LOG="$STUDIO_LOG_DIR/studio.log"
STUDIO_AGENT_LABEL="com.iftyedits.studio"

studio_say() { printf '%s\n' "$*"; }
studio_die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# True when something accepts TCP connections on the dashboard port.
studio_port_busy() {
    python3 - "$STUDIO_HOST" "$STUDIO_PORT" <<'PY'
import socket, sys
s = socket.socket()
s.settimeout(1)
sys.exit(0 if s.connect_ex((sys.argv[1], int(sys.argv[2]))) == 0 else 1)
PY
}

# True when the IftyEdits dashboard (Streamlit health endpoint) answers on the port.
studio_healthy() {
    [ "$(curl -sf --noproxy '*' --max-time 2 "$STUDIO_URL/_stcore/health" 2>/dev/null)" = "ok" ]
}

# True when the PID is alive and its command line is `iftyedits ... ui`, i.e. ours.
studio_pid_is_ours() {
    local pid="$1" cmd
    [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null || return 1
    cmd="$(ps -p "$pid" -o command= 2>/dev/null)" || return 1
    case "$cmd" in
        *iftyedits*" ui"*) return 0 ;;
        *) return 1 ;;
    esac
}

# Prints the recorded PID when it still belongs to our process; removes a stale file otherwise.
studio_recorded_pid() {
    local pid
    [ -f "$STUDIO_PID_FILE" ] || return 1
    pid="$(tr -dc '0-9' <"$STUDIO_PID_FILE")"
    if studio_pid_is_ours "$pid"; then
        printf '%s\n' "$pid"
        return 0
    fi
    rm -f "$STUDIO_PID_FILE"
    return 1
}

studio_agent_loaded() {
    command -v launchctl >/dev/null 2>&1 &&
        launchctl print "gui/$(id -u)/$STUDIO_AGENT_LABEL" >/dev/null 2>&1
}
