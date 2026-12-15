#!/bin/sh
# Headless end-to-end suite for the Blender Web UI (visual, CDP-driven).
# Needs: the webui service running (default http://127.0.0.1:8082) and
# google-chrome installed. Screenshots + per-test results go to $E2E_SHOTS
# (default /tmp/bw-e2e-shots). Exit code 0 only if every test passes.
# This is intentionally NOT part of scripts/check.sh: it is slow (several
# minutes) and drives a real browser; run it after any frontend change.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$ROOT/tests/e2e_headless.py" --base "${WEBUI_URL:-http://127.0.0.1:8082}"
