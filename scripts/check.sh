#!/bin/sh
# Local verification gate (superpowers verification-before-completion):
# smoke tests + secret scan. The API smoke test needs the service running
# (scripts/install_service.sh) or any instance on $WEBUI_URL.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
python3 -m unittest discover -s tests -v
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks detect --source . --no-banner
else
  echo "WARN: gitleaks not found, secret scan skipped"
fi
echo "CHECK OK"
