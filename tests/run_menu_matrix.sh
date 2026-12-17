#!/bin/sh
# Headless top-bar menu matrix (headless Chrome + CDP). Needs the webui
# service running (default http://127.0.0.1:8082) and google-chrome.
# Runs on ANY scene: it only clicks the menus. Use a scratch instance for
# the destructive set (New / Revert / Save As / Batch Rename / Quit).
#
#   sh tests/run_menu_matrix.sh                 # non-destructive
#   WEBUI_URL=http://127.0.0.1:8083 sh tests/run_menu_matrix.sh --destructive
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$ROOT/tests/menu_matrix.py" --base "${WEBUI_URL:-http://127.0.0.1:8082}" "$@"
