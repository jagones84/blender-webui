# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender MCP bridge launcher (official Blender Lab `blender_mcp`).

Starts a dedicated, persistent headless Blender instance that serves the
official MCP add-on (installed in the Blender user config from the pristine
third-parties clone, tag pinned in config/mcp_bridge.yaml) on a loopback
TCP socket. An external MCP client then talks stdio to `blender-mcp`
(from the same clone) which relays to this add-on socket.

Isolation contract: this process opens ONLY the shadow scene copy under
data/mcp_shadow/ (gitignored runtime data). The live WebUI scene and the
blender-webui.service process are never touched.

Run by blender-webui-mcp.service (systemd --user). All machine-specific
values live in config/mcp_bridge.yaml.
"""

__all__ = ("main",)

import os
import shutil
import sys

import yaml

_REPO_ROOT = os.environ.get(
    "WEBUI_ROOT",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")),
)
_DEFAULT_CONFIG = os.environ.get(
    "BLENDER_WEBUI_MCP_CONFIG",
    os.path.join(_REPO_ROOT, "config", "mcp_bridge.yaml"),
)


def _load_config(path):
    with open(path, "r", encoding="utf-8") as handle:
        cfg = yaml.safe_load(handle)
    required = ("blender_bin", "host", "port", "shadow_dir",
                "seed_scene", "shadow_scene")
    missing = [key for key in required if key not in cfg]
    if missing:
        raise SystemExit("mcp_bridge.yaml: missing keys: %s" % ", ".join(missing))
    if cfg["host"] not in ("127.0.0.1", "localhost"):
        raise SystemExit("mcp_bridge: host must be loopback, got %r" % cfg["host"])
    return cfg


def _prepare_shadow_scene(cfg):
    os.makedirs(cfg["shadow_dir"], exist_ok=True)
    if not os.path.exists(cfg["shadow_scene"]):
        shutil.copyfile(cfg["seed_scene"], cfg["shadow_scene"])
        print("mcp_bridge: shadow scene created from seed: %s"
              % cfg["shadow_scene"], flush=True)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    config_path = argv[0] if argv else _DEFAULT_CONFIG
    cfg = _load_config(config_path)
    _prepare_shadow_scene(cfg)

    cmd = [
        cfg["blender_bin"],
        "--online-mode",
        "--background",
        cfg["shadow_scene"],
        "--command", "blender_mcp",
        "--host", str(cfg["host"]),
        "--port", str(cfg["port"]),
    ]
    env = dict(os.environ)
    env["BLENDER_MCP_HOST"] = str(cfg["host"])
    env["BLENDER_MCP_PORT"] = str(cfg["port"])
    env["BLENDER_PATH"] = cfg["blender_bin"]
    print("mcp_bridge: exec: %s" % " ".join(cmd), flush=True)
    os.execve(cmd[0], cmd, env)


if __name__ == "__main__":
    main()
