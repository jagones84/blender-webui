#!/usr/bin/env python3
"""Smoke tests for blender-webui.

Layout tests always run. API tests run against a live backend
($WEBUI_URL, default http://127.0.0.1:8082) and are skipped when no
backend answers, so the suite also passes on a bare checkout.
"""
import base64
import json
import os
import shutil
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



class BusyLockContractTest(unittest.TestCase):
    """Regression contract (merge of the three worker branches + lock fix):
    reads must not freeze behind the global bpy lock, and the frontend
    busy state must not disable every button on the page."""

    def test_state_endpoint_serves_cache_while_bpy_busy(self):
        src = open(os.path.join(ROOT, "source", "backend", "server.py")).read()
        self.assertIn("STATE_CACHE", src)
        self.assertIn("LOCK.acquire(blocking=False)", src)
        self.assertIn('"stale": True', src)

    def test_frontend_busy_does_not_disable_all_buttons(self):
        html = open(os.path.join(ROOT, "source", "frontend", "index.html")).read()
        self.assertNotIn('querySelectorAll("button")', html)
        self.assertIn("#props button", html)


class LayoutTest(unittest.TestCase):
    def test_tracked_layout(self):
        for rel in ("source/backend/server.py", "source/backend/blender_op.py",
                    "source/frontend/index.html", "source/frontend/manifest.webmanifest",
                    "source/frontend/sw.js", "source/frontend/icon-192.png",
                    "source/frontend/icon-512.png", "source/frontend/icon-maskable-512.png",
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
        # click-vs-drag tolerance: a desktop click is never motionless, so
        # the threshold must be generous (regression 2026-12-18: the old
        # 4px check swallowed every jittery click -> no viewport selection)
        self.assertIn("CLICK_SLOP_PX", html)
        self.assertNotIn("dx*dx+dy*dy>16", html)
        # initial target = real bounding-box centre of the loaded model
        self.assertIn("getBoundingSphere", html)
        # unlimited zoom + damping stay
        self.assertIn("controls.minDistance=0", html)
        self.assertIn("controls.maxDistance=Infinity", html)
        self.assertIn("controls.enableDamping=true", html)
        # real inline SVG icons, no emoji tool icons in the rail
        self.assertIn("const IC=", html)

    def test_v4_gestures_and_photo_contract(self):
        with open(os.path.join(ROOT, "source/frontend/index.html")) as f:
            html = f.read()
        # three.js OrbitControls standard mapping (docs): 1 finger rotates,
        # 2 fingers DOLLY_PAN (drag together = pan, pinch = zoom)
        self.assertIn("controls.touches={ONE:THREE.TOUCH.ROTATE,TWO:THREE.TOUCH.DOLLY_PAN}", html)
        # mouse mapping (operator choice 2026-12-18): RIGHT = rotate/orbit,
        # LEFT = pan, MIDDLE = dolly/zoom (touch gestures unchanged)
        self.assertIn("controls.mouseButtons={LEFT:THREE.MOUSE.PAN,MIDDLE:THREE.MOUSE.DOLLY,RIGHT:THREE.MOUSE.ROTATE}", html)
        self.assertIn("touch-action:none", html)
        # retarget raycast only for a single active pointer (v3 bug fix)
        self.assertIn("activePointers", html)
        # pan self-test: offset-angle metric + fit gate (azimuthal angle
        # is frame-dependent with a Z-up camera and read phantom rotation)
        self.assertIn("angleTo", html)
        self.assertIn("fitDone", html)
        # gesture legend + photo mode UI
        self.assertIn('id="gesturehelp"', html)
        self.assertIn('id="photopanel"', html)
        self.assertIn('capture="environment"', html)
        self.assertIn("/api/photo_jobs", html)
        with open(os.path.join(ROOT, "source/backend/server.py")) as f:
            srv = f.read()
        self.assertIn("/api/photo_jobs", srv)
        self.assertIn("PHOTO_JOBS", srv)

    def test_v5_stale_client_selfheal_contract(self):
        with open(os.path.join(ROOT, "source/frontend/index.html")) as f:
            html = f.read()
        # build marker injected by the server + visible tag in the page
        self.assertIn("__BUILD_ID__", html)
        self.assertIn('id="buildtag"', html)
        # page revalidates its build when it becomes visible/focused and
        # drops any legacy service worker / Cache Storage on this origin
        self.assertIn("checkBuild", html)
        self.assertIn("/api/build", html)
        self.assertIn("getRegistrations", html)
        with open(os.path.join(ROOT, "source/backend/server.py")) as f:
            srv = f.read()
        self.assertIn("def build_id", srv)
        self.assertIn('"/api/build"', srv)
        self.assertIn("serve_index", srv)
        self.assertIn('"Cache-Control", "no-store"', srv)

    def test_v6_pwa_installable_contract(self):
        import json as _json
        with open(os.path.join(ROOT, "source/frontend/manifest.webmanifest")) as f:
            man = _json.load(f)
        # installed next to Longrun / Trading Bot with the name "Blender"
        self.assertEqual(man["name"], "Blender")
        self.assertEqual(man["short_name"], "Blender")
        self.assertEqual(man["display"], "standalone")
        self.assertEqual(man["start_url"], "/")
        sizes = {i["sizes"] for i in man["icons"]}
        self.assertIn("192x192", sizes)
        self.assertIn("512x512", sizes)
        self.assertTrue(any("maskable" in (i.get("purpose") or "")
                            for i in man["icons"]))
        # service worker: exists, has a fetch handler, network-first so it
        # can never pin a stale version (cache = offline shell fallback)
        with open(os.path.join(ROOT, "source/frontend/sw.js")) as f:
            sw = f.read()
        self.assertIn("NETWORK-FIRST", sw)
        self.assertIn('addEventListener("fetch"', sw)
        self.assertIn("skipWaiting", sw)
        self.assertIn("clients.claim", sw)
        # page registers it at root scope; server serves it at /sw.js
        with open(os.path.join(ROOT, "source/frontend/index.html")) as f:
            html = f.read()
        self.assertIn('register("/sw.js")', html)
        with open(os.path.join(ROOT, "source/backend/server.py")) as f:
            srv = f.read()
        self.assertIn('"/sw.js"', srv)

    def test_v10_menus_real_contract(self):
        """The entries that used to be disabled are REAL now (references-first:
        Blender 5.3 manual, Interface ▸ Window System ▸ Topbar / Workspaces):
        Render Animation, Render Audio, View Animation, Lock Interface,
        Lock Object Modes, Recover…, and the workspace tabs."""
        with open(os.path.join(ROOT, "source/frontend/index.html")) as f:
            html = f.read()
        for needle in ("doRenderAnimation", "render_animation", "render_audio",
                       "animPlay", "animLoadSaved",
                       "toggleLockInterface", "toggleLockObjectModes", "recoverItems",
                       "restore_snapshot", "applyWorkspace", "WORKSPACES", "data-ws=",
                       'id="animbar"', 'id="lockoverlay"', 'id="wsnote"'):
            self.assertIn(needle, html)
        # the former placeholders are wired to real handlers, not disabled
        for wired in ('{t:"Render animazione",k:"Ctrl+F12",run:doRenderAnimation}',
                      '{t:"Render audio",run:renderAudio}',
                      '{t:"Vista animazione",k:"Ctrl+F11",run:animToggle}',
                      '{t:"Blocca interfaccia",toggle:()=>lockInterface,run:toggleLockInterface}',
                      '{t:"Blocca modalit\\u00e0 oggetto",toggle:()=>lockObjectModes,run:toggleLockObjectModes}',
                      '{t:"Recupera\\u2026",sub:recoverItems},'):
            self.assertIn(wired, html)
        with open(os.path.join(ROOT, "source", "backend", "server.py")) as f:
            srv = f.read()
        self.assertIn("render_animation", srv)
        self.assertIn("/api/anim", srv)
        self.assertIn("restore_snapshot", srv)
        self.assertIn("def snapshots", srv)
        with open(os.path.join(ROOT, "source", "backend", "blender_op.py")) as f:
            bop = f.read()
        self.assertIn("def do_render_animation", bop)
        self.assertIn("def do_render_audio", bop)
        self.assertIn("ANIM_MAX_FRAMES", bop)
        self.assertIn("frame_start", bop)

    def test_gitignore_covers_runtime(self):
        with open(os.path.join(ROOT, ".gitignore")) as f:
            gi = f.read()
        for pat in ("/data/*", "/outputs/*", "__pycache__", ".env"):
            self.assertIn(pat, gi)


    def test_v7_tool_drag_contract(self):
        with open(os.path.join(ROOT, "source/frontend/index.html")) as f:
            html = f.read()
        # active-tool convention: single source of truth + mirrors + event
        for needle in ('window.__activeTool', 'window.__setActiveTool',
                       'document.body.dataset.activeTool', 'bwui:toolchange',
                       'd.dataset.tool=n',
                       'd.addEventListener("click",()=>setActiveTool(n))',
                       'document.createElement("button")'):
            self.assertIn(needle, html)
        # cursor tool stays bespoke (marker + orbit target), gizmo detached
        for needle in ('cursorMark', 'selftest") !== "tools"'):
            self.assertIn(needle, html)
        # the two-finger contract of OrbitControls must not regress
        self.assertIn('controls.touches={ONE:THREE.TOUCH.ROTATE,TWO:THREE.TOUCH.DOLLY_PAN}', html)

    def test_v8_transform_controls_contract(self):
        with open(os.path.join(ROOT, "source/frontend/index.html")) as f:
            html = f.read()
        # OFFICIAL three.js gizmo, same version as the importmap (0.160.0):
        # imported from three/addons, constructed on the viewport canvas,
        # added to the scene
        for needle in ('import { TransformControls } from "three/addons/controls/TransformControls.js"',
                       'new TransformControls(camera3,renderer.domElement)',
                       'scene3.add(tc)'):
            self.assertIn(needle, html)
        # documented OrbitControls contract: dragging-changed toggles
        # OrbitControls; objectChange marks dirty; mouseUp persists via
        # the existing "transform" API op
        for needle in ('"dragging-changed"', 'controls.enabled=!e.value',
                       '"objectChange"', '"mouseUp"', 'persistGizmo',
                       'api("transform",p)', 'gizmoToBlender'):
            self.assertIn(needle, html)
        # active tool -> gizmo mode mapping + attach/detach sync
        for needle in ('move:"translate"', 'rotate:"rotate"', 'scale:"scale"',
                       'tc.attach(node)', 'tc.detach()', 'syncGizmo'):
            self.assertIn(needle, html)
        # the bespoke Worker-2 drag engine is GONE, not patched over
        for gone in ('TRANSFORM_TOOLS', 'endToolDrag', 'toolDrag', 'hitSelected'):
            self.assertNotIn(gone, html)

    def test_v9_real_tools_contract(self):
        with open(os.path.join(ROOT, "source/frontend/index.html")) as f:
            html = f.read()
        # annotate is a REAL tool: drag draws a THREE.Line stroke kept in a
        # scene-level group, with a clear button; session-only persistence
        # is declared in the toolchange hint, not hidden
        for needle in ('__bwui_annotations', 'new THREE.Line', 'annoStartPoint',
                       'id="clearanno"', 'solo sessione'):
            self.assertIn(needle, html)
        # measure is a REAL tool: two model taps -> markers, line, distance
        # shown in the measure bar
        for needle in ('__bwui_measure', 'measureDist', 'id="measurebar"',
                       'Distanza: '):
            self.assertIn(needle, html)
        # timeline buttons are real buttons with real wiring: prev/next
        # cycle camera views, play toggles auto-rotate in sync with the
        # Properties checkbox; the fake decorative timeline is GONE
        for needle in ('id="tlprev"', 'id="tlplay"', 'id="tlnext"',
                       'applyView', 'BWUI_VIEWS', '$("tlplay").onclick'):
            self.assertIn(needle, html)
        for gone in ('Timeline decorativa', '<span>Frame</span>',
                     'non implementato nella Web UI — il drag resta orbita'):
            self.assertNotIn(gone, html)
        # gizmo scale persistence is clamped to sane finite values
        # (plane-handle drags can otherwise persist scale like -1.35e10)
        self.assertIn('clampScale', html)


class PhotoViewAccountingContractTest(unittest.TestCase):
    """Mandate 2026-12-25: single view is the PRIMARY mode and every submitted
    photo is accounted for (photos_sent == used + discarded, no silent
    discard). Pure-function contract, no backend needed."""

    @staticmethod
    def _worker():
        import sys as _sys
        path = os.path.join(ROOT, "source", "backend")
        if path not in _sys.path:
            _sys.path.insert(0, path)
        try:
            import trellis_photo_worker as w
        except Exception as e:  # optional deps (numpy/PIL) missing
            raise unittest.SkipTest("worker not importable: %s" % e)
        return w

    def test_single_view_is_default_and_fusion_is_gated(self):
        w = self._worker()
        # best view + a flat near-nadir view (third extent < 0.30): no fusion;
        # the flat candidate is discarded with its measured value vs threshold.
        ranked = [["photo.png", 0.004, 1.0, [0.5, 0.4, 0.375], 0.004],
                  ["photo_4.png", 0.003, 1.0, [1.0, 0.5, 0.196], 0.030]]
        chosen, rejects = w._select_multiview_views(ranked)
        self.assertEqual([r[0] for r in chosen], ["photo.png"])
        self.assertEqual(rejects["photo_4.png"][1], "flat extent")
        self.assertIn("flat extent 0.196 < 0.30", rejects["photo_4.png"][0])
        # two genuinely different clean views fuse, and at most two.
        ranked2 = [["photo.png", 0.004, 1.0, [0.5, 0.4, 0.375], 0.004],
                   ["photo_3.png", 0.008, 1.0, [0.6, 0.5, 0.553], 0.008],
                   ["photo_2.png", 0.010, 1.0, [0.7, 0.6, 0.5], 0.020]]
        chosen2, _ = w._select_multiview_views(ranked2)
        self.assertEqual([r[0] for r in chosen2], ["photo.png", "photo_3.png"])

    def test_accounting_invariant_holds(self):
        w = self._worker()
        submitted = ["a.png", "b.png", "c.png"]
        acc = w._account_photos(
            submitted, ["a.png"], ["a.png"],
            {"c.png": ("flat extent 0.1 < 0.3", "flat extent")}, 6)
        self.assertEqual(len(acc), len(submitted))  # nothing silently dropped
        used = [r for r in acc if r["status"] == "used"]
        disc = [r for r in acc if r["status"] == "discarded"]
        self.assertEqual(len(used) + len(disc), len(submitted))
        self.assertEqual(acc[1]["reason"], "file not readable")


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
        # Contract, not a specific scene: the loaded scene is whatever the
        # user last opened (data/current.blend). The old hard assertion on
        # "Fuselage" (the Osprey example) failed the moment another scene was
        # loaded from the UI -- turbofan_test via File > Apri scena
        # (2026-12-18), which says nothing about the API being broken.
        active = data["state"].get("active")
        self.assertTrue(active)
        self.assertIn(active, names)
        for o in objects[:5]:
            self.assertIn("type", o)
            self.assertEqual(len(o["location"]), 3)

    def test_photo_job_lifecycle(self):
        # 1x1 transparent PNG
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "YAAAAAYAAjCB0C8AAAAASUVORK5CYII=")
        payload = json.dumps({"name": "smoke-test-job", "filename": "test.png",
                              "data_base64": base64.b64encode(png).decode()}).encode()
        req = urllib.request.Request(BASE + "/api/photo_jobs", data=payload,
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            self.assertEqual(r.status, 201)
            job = json.loads(r.read())["job"]
        jid = job["id"]
        jdir = os.path.join(ROOT, "data", "photo_jobs", jid)
        try:
            self.assertEqual(job["status"], "pending")
            self.assertTrue(os.path.isfile(os.path.join(jdir, job["photo"])))
            status, body = get("/api/photo_jobs/" + jid)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["job"]["status"], "pending")
            status, body = get("/api/photo_jobs")
            self.assertIn(jid, {j["id"] for j in json.loads(body)["jobs"]})
            # simulate Muse finishing the job out-of-band (status flip)
            job["status"] = "done"
            job["scene"] = "osprey.blend"
            with open(os.path.join(jdir, "status.json"), "w") as f:
                json.dump(job, f)
            status, body = get("/api/photo_jobs/" + jid)
            done = json.loads(body)["job"]
            self.assertEqual(done["status"], "done")
            self.assertEqual(done["scene"], "osprey.blend")
        finally:
            shutil.rmtree(jdir, ignore_errors=True)

    def test_scenes_listed(self):
        status, body = get("/api/scenes")
        self.assertEqual(status, 200)
        self.assertIn("osprey.blend", json.loads(body)["scenes"])


if __name__ == "__main__":
    unittest.main()
