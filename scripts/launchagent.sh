#!/usr/bin/env bash
# Optional macOS LaunchAgent: start the IftyEdits dashboard at login and restart it after a crash.
# Nothing is installed or loaded until you run `install`.
#
#   scripts/launchagent.sh install    write the plist and load it (starts the app now)
#   scripts/launchagent.sh status     show whether it is installed / loaded / healthy
#   scripts/launchagent.sh logs       follow data/logs/studio.launchd.log
#   scripts/launchagent.sh unload     stop it for this login (it returns at next login)
#   scripts/launchagent.sh uninstall  unload and delete the plist
#   scripts/launchagent.sh print      show the plist that `install` would write
set -euo pipefail
# shellcheck source=scripts/studio_common.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/studio_common.sh"

PLIST="$HOME/Library/LaunchAgents/$STUDIO_AGENT_LABEL.plist"
DOMAIN="gui/$(id -u)"
AGENT_LOG="$STUDIO_LOG_DIR/studio.launchd.log"

xml_escape() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' <<<"$1"; }

render_plist() {
    local root path_env
    root="$(xml_escape "$STUDIO_ROOT")"
    path_env="$(xml_escape "$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin")"
    cat <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$STUDIO_AGENT_LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$root/start.sh</string>
        <string>--foreground</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$root</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$path_env</string>
        <key>IFTYEDITS_PORT</key>
        <string>$STUDIO_PORT</string>
    </dict>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key>
        <false/>
    </dict>
    <key>ThrottleInterval</key>
    <integer>30</integer>
    <key>StandardOutPath</key>
    <string>$root/data/logs/studio.launchd.log</string>
    <key>StandardErrorPath</key>
    <string>$root/data/logs/studio.launchd.log</string>
</dict>
</plist>
PLISTEOF
}

need_macos() {
    [ "$(uname -s)" = "Darwin" ] && command -v launchctl >/dev/null 2>&1 ||
        studio_die "launchctl is only available on macOS"
}

case "${1:-}" in
    print) render_plist ;;
    install)
        need_macos
        if studio_port_busy && ! studio_agent_loaded; then
            studio_say "note: port $STUDIO_PORT is already in use; if that is a manual instance,"
            studio_say "      run ./stop.sh first, or the agent will report 'already running' and exit."
        fi
        mkdir -p "$HOME/Library/LaunchAgents" "$STUDIO_LOG_DIR" "$STUDIO_RUN_DIR"
        render_plist >"$PLIST"
        plutil -lint "$PLIST" >/dev/null || studio_die "generated plist is invalid: $PLIST"
        studio_agent_loaded && launchctl bootout "$DOMAIN/$STUDIO_AGENT_LABEL" || true
        launchctl bootstrap "$DOMAIN" "$PLIST"
        studio_say "Installed and loaded $STUDIO_AGENT_LABEL ($PLIST)"
        studio_say "Dashboard: $STUDIO_URL   Logs: scripts/launchagent.sh logs"
        ;;
    status)
        [ -f "$PLIST" ] && studio_say "plist:   installed ($PLIST)" || studio_say "plist:   not installed"
        if studio_agent_loaded; then studio_say "agent:   loaded"; else studio_say "agent:   not loaded"; fi
        if studio_healthy; then studio_say "app:     healthy at $STUDIO_URL"; else studio_say "app:     not answering at $STUDIO_URL"; fi
        ;;
    logs)
        mkdir -p "$STUDIO_LOG_DIR"
        touch "$AGENT_LOG"
        exec tail -n 50 -f "$AGENT_LOG"
        ;;
    unload)
        need_macos
        if studio_agent_loaded; then
            launchctl bootout "$DOMAIN/$STUDIO_AGENT_LABEL"
            studio_say "Unloaded. It starts again at next login (uninstall to prevent that)."
        else
            studio_say "Not loaded."
        fi
        ;;
    uninstall)
        need_macos
        studio_agent_loaded && launchctl bootout "$DOMAIN/$STUDIO_AGENT_LABEL" || true
        rm -f "$PLIST"
        studio_say "Uninstalled $STUDIO_AGENT_LABEL."
        ;;
    *) sed -n '2,11p' "${BASH_SOURCE[0]}"; exit 2 ;;
esac
