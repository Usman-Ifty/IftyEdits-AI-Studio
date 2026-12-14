#!/usr/bin/env bash
# Stop (if running) and start the IftyEdits dashboard again.
set -euo pipefail
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
"$dir/stop.sh"
exec "$dir/start.sh" "$@"
