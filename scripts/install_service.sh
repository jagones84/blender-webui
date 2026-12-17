#!/bin/sh
# Install/update the blender-webui systemd --user unit and (re)start it.
# Tailscale Serve is configured separately, see release/tailscale-serve.md.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$HOME/.config/systemd/user"
BLENDER_BIN="${BLENDER_BIN:-$(ls -d "$HOME"/opt/blender*/blender 2>/dev/null | head -1)}"
if [ -z "$BLENDER_BIN" ]; then
  echo "ERRORE: eseguibile Blender non trovato in $HOME/opt. Imposta BLENDER_BIN=/percorso/blender e riprova." >&2
  exit 1
fi
sed -e "s|__WEBUI_ROOT__|$ROOT|g" -e "s|__BLENDER_BIN__|$BLENDER_BIN|g" \
  "$ROOT/release/blender-webui.service" > "$HOME/.config/systemd/user/blender-webui.service"
systemctl --user daemon-reload
systemctl --user enable --now blender-webui.service
systemctl --user --no-pager status blender-webui.service | head -5
echo "OK: blender-webui on 127.0.0.1:8082 (tailnet HTTPS :8447 via Tailscale Serve)"
