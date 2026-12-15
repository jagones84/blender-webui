#!/usr/bin/env python3
"""Smoke tests for blender-webui.

Layout tests always run. API tests run against a live backend
($WEBUI_URL, default http://127.0.0.1:8082) and are skipped when no
backend answers, so the suite also passes on a bare checkout.
"""
import json
import os
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.environ.get("WEBUI_URL", "http://127.0.0.1:8082")


def get(path, timeout=180):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return r.status, r.read()


def backend_up():
    try:
        get("/api/history", timeout=5)
        return True
    except Exception:
        return False


class LayoutTest(unittest.TestCase):
    def test_tracked_layout(self):
        for rel in ("source/backend/server.py", "source/backend/blender_op.py",
                    "source/frontend/index.html", "source/frontend/manifest.webmanifest",
                    "release/blender-webui.service", "examples/osprey.blend",
                    "data/.gitkeep", "outputs/.gitkeep", "scripts/install_service.sh"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, rel)), rel)

    def test_v3_viewport_contract(self):
        with open(os.path.join(ROOT, "source/frontend/index.html")) as f:
            html = f.read()
        # mobile: viewport is the base layer, full screen; panels are drawers
        self.assertIn("100dvh", html)
        self.assertIn("aside.open", html)
        # orbit around the touched point: pointerdown raycast moves the target
        self.assertIn("desiredTarget", html)
        self.assertIn("intersectObject", html)
        # initial target = real bounding-box centre of the loaded model
        self.assertIn("getBoundingSphere", html)
        # unlimited zoom + damping stay
        self.assertIn("controls.minDistance=0", html)
        self.assertIn("controls.maxDistance=Infinity", html)
        self.assertIn("controls.enableDamping=true", html)
        # real inline SVG icons, no emoji tool icons in the rail
        self.assertIn("const IC=", html)

    def test_gitignore_covers_runtime(self):
        with open(os.path.join(ROOT, ".gitignore")) as f:
            gi = f.read()
        for pat in ("/data/*", "/outputs/*", "__pycache__", ".env"):
            self.assertIn(pat, gi)


@unittest.skipUnless(backend_up(), "no live backend on %s" % BASE)
class ApiSmokeTest(unittest.TestCase):
    def test_index_served(self):
        status, body = get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Blender", body)

    def test_state_and_outliner(self):
        status, body = get("/api/state")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data.get("ok"))
        objects = data["state"]["objects"]
        self.assertGreater(len(objects), 0)
        names = {o["name"] for o in objects}
        self.assertIn("Fuselage", names)  # default example scene: the Osprey

    def test_scenes_listed(self):
        status, body = get("/api/scenes")
        self.assertEqual(status, 200)
        self.assertIn("osprey.blend", json.loads(body)["scenes"])


if __name__ == "__main__":
    unittest.main()
