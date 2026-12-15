#!/bin/sh
# Install/update the blender-webui systemd --user unit and (re)start it.
# Tailscale Serve is configured separately, see release/tailscale-serve.md.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$HOME/.config/systemd/user"
cp "$ROOT/release/blender-webui.service" "$HOME/.config/systemd/user/blender-webui.service"
systemctl --user daemon-reload
systemctl --user enable --now blender-webui.service
systemctl --user --no-pager status blender-webui.service | head -5
echo "OK: blender-webui on 127.0.0.1:8082 (tailnet HTTPS :8447 via Tailscale Serve)"
