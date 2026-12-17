#!/usr/bin/env python3
"""Blender Web UI - headless end-to-end suite (CDP, no third-party deps).

Drives the REAL web UI in headless Chrome (--use-angle=swiftshader so WebGL
works; --disable-gpu would give a black canvas and false failures), mobile
viewport 412x915 with touch emulation + desktop 1600x900. Every visual
assertion is backed by a screenshot whose pixels are analysed here (pure
python PNG decoder): "model visible" = a meaningful fraction of the
viewport region differs from the flat background.

Usage:  python3 tests/e2e_headless.py [--base http://127.0.0.1:8082]
Env:    E2E_SHOTS=/tmp/bw-e2e-shots  E2E_PORT=9223
Exit code 0 only if every test passes.
"""
import argparse, asyncio, base64, json, math, os, struct, subprocess, sys, time
import urllib.request, zlib

import websockets

SHOTS = os.environ.get("E2E_SHOTS", "/tmp/bw-e2e-shots")
PORT = int(os.environ.get("E2E_PORT", "9223"))
RESULTS = []


def report(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (" :: " + detail if detail else ""),
          flush=True)


# ---------------------------------------------------------------- PNG ----
def png_pixels(path):
    """Decode a PNG (Chrome screenshots: 8-bit RGB/RGBA, no interlace)."""
    data = open(path, "rb").read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, plte = 8, b"", None
    w = h = depth = ctype = None
    while pos < len(data):
        ln, typ = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", chunk[:10])
        elif typ == b"IDAT":
            idat += chunk
        elif typ == b"PLTE":
            plte = chunk
        pos += 12 + ln
    raw = zlib.decompress(idat)
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    stride = w * ch
    out = bytearray(w * h * ch)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        f = raw[p]; p += 1
        line = bytearray(raw[p:p + stride]); p += stride
        if f == 1:
            for i in range(ch, stride):
                line[i] = (line[i] + line[i - ch]) & 0xFF
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif f == 3:
            for i in range(stride):
                a = line[i - ch] if i >= ch else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif f == 4:
            for i in range(stride):
                a = line[i - ch] if i >= ch else 0
                b = prev[i]
                c = prev[i - ch] if i >= ch else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, ch, out


def content_fraction(path, region=(0.15, 0.20, 0.95, 0.92)):
    """Fraction of pixels in region far from the region's corner colour."""
    w, h, ch, px = png_pixels(path)
    x0, y0, x1, y1 = (int(w * region[0]), int(h * region[1]),
                      int(w * region[2]), int(h * region[3]))
    def at(x, y):
        i = (y * w + x) * ch
        return px[i], px[i + 1], px[i + 2]
    bg = at(x0 + 2, y0 + 2)
    tot = diff = 0
    step = 3
    for y in range(y0, y1, step):
        for x in range(x0, x1, step):
            r, g, b = at(x, y)
            tot += 1
            if abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > 60:
                diff += 1
    return diff / max(tot, 1)


def files_differ(pa, pb):
    a, b = open(pa, "rb").read(), open(pb, "rb").read()
    if a == b:
        return 0.0
    wa, ha, ca, xa = png_pixels(pa)
    wb, hb, cb, xb = png_pixels(pb)
    if (wa, ha) != (wb, hb):
        return 1.0
    tot = diff = 0
    step = 4 * wa  # sample every 4th row
    for off in range(0, len(xa), step):
        row_a, row_b = xa[off:off + wa * ca], xb[off:off + wa * cb]
        for i in range(0, min(len(row_a), len(row_b)), 12):
            tot += 1
            if abs(row_a[i] - row_b[i]) > 18:
                diff += 1
    return diff / max(tot, 1)


# ---------------------------------------------------------------- CDP ----
class CDP:
    def __init__(self):
        self.ws = None; self._id = 0; self._pending = {}
        self.console_errors = []; self._task = None
        self.bad_responses = []
        # JS dialogs (alert/confirm/prompt) and downloads, recorded so a
        # suite can assert on them; dialogs are auto-dismissed so a
        # prompt() can never hang the run (added for the menu matrix).
        self.dialogs = []; self.downloads = []

    async def connect(self):
        for _ in range(80):
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{PORT}/json/list", timeout=2) as r:
                    targets = json.load(r)
                break
            except Exception:
                await asyncio.sleep(0.5)
        page = next(t for t in targets if t.get("type") == "page")
        self.ws = await websockets.connect(page["webSocketDebuggerUrl"],
                                           max_size=64 * 1024 * 1024)
        self._task = asyncio.ensure_future(self._reader())

    async def _reader(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self._pending:
                self._pending.pop(msg["id"]).set_result(msg)
            elif msg.get("method") == "Network.requestWillBeSent":
                rq = msg["params"]["request"]
                if rq.get("postData"):
                    self._req_body = getattr(self, "_req_body", {})
                    self._req_body[msg["params"]["requestId"]] = rq["postData"][:160]
            elif msg.get("method") == "Network.responseReceived":
                r = msg["params"]["response"]
                if r.get("status", 0) >= 400:
                    body = getattr(self, "_req_body", {}).get(
                        msg["params"]["requestId"], "")
                    self.bad_responses.append(
                        f"{r['status']} {r.get('url', '')} body={body}")
            elif msg.get("method") == "Page.javascriptDialogOpening":
                self.dialogs.append(msg["params"].get("message", "")[:160])
                asyncio.ensure_future(self.send("Page.handleJavaScriptDialog",
                                                accept=False))
            elif msg.get("method") == "Browser.downloadWillBegin":
                self.downloads.append(msg["params"].get("suggestedFilename", ""))
            elif msg.get("method") == "Runtime.exceptionThrown":
                d = msg["params"]["exceptionDetails"]
                self.console_errors.append(
                    (d.get("exception", {}).get("description") or d.get("text", ""))[:200])
            elif msg.get("method") == "Log.entryAdded":
                e = msg["params"]["entry"]
                if e.get("level") == "error":
                    self.console_errors.append(
                        (e.get("text", "") + " " + e.get("url", ""))[:240])

    async def send(self, method, **params):
        self._id += 1
        fut = asyncio.get_event_loop().create_future()
        self._pending[self._id] = fut
        await self.ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        r = await fut
        if "error" in r:
            raise RuntimeError(f"{method}: {r['error']}")
        return r.get("result", {})

    async def eval(self, expr, await_promise=False):
        r = await self.send("Runtime.evaluate", expression=expr,
                            returnByValue=True, awaitPromise=await_promise)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise RuntimeError("JS: " + (d.get("exception", {}).get("description")
                                         or d.get("text", ""))[:300])
        return r.get("result", {}).get("value")

    async def wait_for(self, expr, timeout=60, step=0.5):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if await self.eval(expr):
                    return True
            except Exception:
                pass
            await asyncio.sleep(step)
        return False

    async def shot(self, name):
        path = os.path.join(SHOTS, name + ".png")
        r = await self.send("Page.captureScreenshot", format="png")
        with open(path, "wb") as fh:
            fh.write(base64.b64decode(r["data"]))
        return path

    async def mouse_click(self, x, y):
        """A real left click: required for user-activation APIs such as
        requestFullscreen and downloads (a JS .click() is not a gesture)."""
        await self.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        await self.send("Input.dispatchMouseEvent", type="mousePressed",
                        x=x, y=y, button="left", clickCount=1)
        await asyncio.sleep(0.05)
        await self.send("Input.dispatchMouseEvent", type="mouseReleased",
                        x=x, y=y, button="left", clickCount=1)

    async def touch(self, kind, points):
        tp = [{"x": x, "y": y, "id": i, "radiusX": 12, "radiusY": 12, "force": 1}
              for (x, y, i) in points]
        await self.send("Input.dispatchTouchEvent", type=kind, touchPoints=tp)

    async def drag1(self, x0, y0, x1, y1, steps=12):
        await self.touch("touchStart", [(x0, y0, 1)])
        for k in range(1, steps + 1):
            await self.touch("touchMove", [(x0 + (x1 - x0) * k / steps,
                                            y0 + (y1 - y0) * k / steps, 1)])
            await asyncio.sleep(0.03)
        await self.touch("touchEnd", [])

    async def drag2(self, a0, a1, b0, b1, steps=12):
        await self.touch("touchStart", [a0 + (1,), b0 + (2,)])
        for k in range(1, steps + 1):
            pa = (a0[0] + (a1[0] - a0[0]) * k / steps, a0[1] + (a1[1] - a0[1]) * k / steps, 1)
            pb = (b0[0] + (b1[0] - b0[0]) * k / steps, b0[1] + (b1[1] - b0[1]) * k / steps, 2)
            await self.touch("touchMove", [pa, pb])
            await asyncio.sleep(0.03)
        await self.touch("touchEnd", [])

    async def close(self):
        if self._task:
            self._task.cancel()
        if self.ws:
            await self.ws.close()


async def cam_state(c):
    return await c.eval("""(() => { const b = window.__bwui; if (!b) return null;
      const p = b.camera3.position, t = b.controls.target;
      return {pos: [p.x, p.y, p.z], tgt: [t.x, t.y, t.z],
              dist: p.distanceTo(t), meshes: b.meshCount}; })()""")


def azimuth(cs):
    dx = cs["pos"][0] - cs["tgt"][0]
    dy = cs["pos"][1] - cs["tgt"][1]
    return math.atan2(dy, dx)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8082")
    args = ap.parse_args()
    os.makedirs(SHOTS, exist_ok=True)
    profile = "/tmp/bw-e2e-profile"
    proc = subprocess.Popen(
        ["google-chrome", "--headless=new", f"--remote-debugging-port={PORT}",
         "--remote-debugging-address=127.0.0.1", "--use-angle=swiftshader",
         "--no-sandbox", "--disable-dev-shm-usage",
         f"--user-data-dir={profile}", "--window-size=412,915", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    c = CDP()
    try:
        await c.connect()
        await c.send("Page.enable"); await c.send("Runtime.enable")
        await c.send("Log.enable"); await c.send("DOM.enable")
        await c.send("Network.enable")
        await c.send("Emulation.setDeviceMetricsOverride", width=412, height=915,
                     deviceScaleFactor=2, mobile=True)
        await c.send("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)

        # ---- 1. page load, model visible --------------------------------
        await c.send("Page.navigate", url=args.base + "/")
        ok = await c.wait_for("window.__bwui && window.__bwui.meshCount > 50", timeout=150)
        await asyncio.sleep(2.5)
        s1 = await c.shot("01_load_mobile")
        cf = content_fraction(s1)
        report("1 load mobile: model visible", bool(ok) and cf > 0.02,
               f"meshes={await c.eval('window.__bwui.meshCount')} content={cf:.3f} "
               f"console_errors={len(c.console_errors)} {c.console_errors[:2]}")

        # ---- 2. gestures -------------------------------------------------
        cs0 = await cam_state(c)
        await c.drag1(206, 520, 110, 520)
        await asyncio.sleep(1.2)
        cs1 = await cam_state(c)
        s2 = await c.shot("02_rotate")
        d = files_differ(s1, s2)
        report("2a 1-finger rotate", d > 0.01 and abs(azimuth(cs1) - azimuth(cs0)) > 0.05,
               f"pixel_diff={d:.3f} azimuth {azimuth(cs0):.2f}->{azimuth(cs1):.2f}")
        # pan: two fingers moving together. First wait for the rotate
        # gesture's damping momentum to die out (azimuth stable), or the
        # residual spin would be misread as pan drift: isolated pan tests
        # show drift 0.0000 once the camera is at rest.
        for _ in range(24):
            a = await cam_state(c)
            await asyncio.sleep(0.5)
            b = await cam_state(c)
            if abs(azimuth(b) - azimuth(a)) < 0.001:
                cs1 = b
                break
            cs1 = b
        await c.drag2((160, 480), (230, 480), (260, 560), (330, 560))
        await asyncio.sleep(1.2)
        cs2 = await cam_state(c)
        tgt_move = math.dist(cs2["tgt"], cs1["tgt"])
        az_drift = abs(azimuth(cs2) - azimuth(cs1))
        report("2b 2-finger pan", tgt_move > 0.05 and az_drift < 0.06,
               f"target_moved={tgt_move:.3f} azimuth_drift={az_drift:.4f}")
        # pinch out = zoom in
        await c.drag2((180, 500), (140, 470), (240, 540), (290, 580))
        await asyncio.sleep(1.2)
        cs3 = await cam_state(c)
        report("2c pinch zoom", cs3["dist"] < cs2["dist"] * 0.92,
               f"dist {cs2['dist']:.2f} -> {cs3['dist']:.2f}")
        # zoom to fit / reset
        await c.eval("document.querySelector('#fitbtn').click()")
        await asyncio.sleep(1.5)
        s2b = await c.shot("02b_fit")
        report("2d zoom-to-fit: model framed", content_fraction(s2b) > 0.02,
               f"content={content_fraction(s2b):.3f}")

        # ---- 3. panels open/close keep the model -------------------------
        for pid, label in [("paneltoggle", "drawer")]:
            await c.eval(f"document.querySelector('#{pid}').click()")
            await asyncio.sleep(0.8)
            opened = await c.eval("document.querySelector('#sidepanel').classList.contains('open')")
            await c.eval(f"document.querySelector('#{pid}').click()")
            await asyncio.sleep(0.8)
            mc = await c.eval("window.__bwui.meshCount")
            s3 = await c.shot("03_panels")
            report(f"3 panels open/close ({label})", opened and mc > 50
                   and content_fraction(s3) > 0.02,
                   f"opened={opened} meshes={mc} content={content_fraction(s3):.3f}")

        # ---- 4. outliner: select, eye, isolate, show all -----------------
        await c.eval("document.querySelector('#paneltoggle').click()")
        await asyncio.sleep(0.8)
        await c.eval("""(() => { const rows=[...document.querySelectorAll('#outliner .obj')];
          const r=rows.find(x=>x.textContent.includes('Fuselage')); if(r) r.click(); })()""")
        await asyncio.sleep(0.5)
        sel = await c.eval("window.__bwui ? (window.__selectedName || null) : null")
        # eye toggle on the FIRST mesh row. The old code hard-coded the name
        # "Shelf", which no longer exists in examples/osprey.blend (134
        # objects, verified 2026-12-18): the click found no row and this
        # check failed for scene drift, not for a UI bug.
        async def eye_toggle_until(target_pred, tries=2):
            for _ in range(tries):
                await c.eval("""(() => { const rows=[...document.querySelectorAll('#outliner .obj')];
                  const r=rows.find(x=>{ const t=x.querySelector('.t'); return t && t.textContent==='MESH'; });
                  const b=r && r.querySelector('button'); if(b) b.click(); })()""")
                if await c.wait_for(target_pred, timeout=25):
                    return True
            return False
        before = await c.eval("window.__bwui.meshCount")
        await eye_toggle_until(f"window.__bwui.meshCount < {before}")
        await asyncio.sleep(1)
        after_eye = await c.eval("window.__bwui.meshCount")
        await eye_toggle_until(f"window.__bwui.meshCount === {before}")
        await asyncio.sleep(1)
        restored = await c.eval("window.__bwui.meshCount")
        report("4a outliner eye hide/show", after_eye < before and restored == before,
               f"meshes {before} -> {after_eye} -> {restored}")
        # isolate Fuselage then show all
        await c.eval("document.querySelector('#isolatebtn').click()")
        await c.wait_for("window.__bwui.meshCount < 20 && window.__bwui.meshCount > 0",
                         timeout=60)
        await asyncio.sleep(1)
        iso = await c.eval("window.__bwui.meshCount")
        s4 = await c.shot("04_isolate")
        await c.eval("document.querySelector('#showallbtn').click()")
        await c.wait_for("window.__bwui.meshCount > 50", timeout=60)
        await asyncio.sleep(1)
        back = await c.eval("window.__bwui.meshCount")
        report("4b isolate + show all", 0 < iso < 20 and back > 50,
               f"isolated meshes={iso} (content {content_fraction(s4):.3f}) restored={back}")

        # ---- 5. background modes -----------------------------------------
        okbg = True
        for mode in ["transparent", "light", "solid", "studio"]:
            await c.eval(f"""(() => {{ const s=document.querySelector('#bgmode');
              s.value='{mode}'; s.dispatchEvent(new Event('change')); }})()""")
            await asyncio.sleep(0.7)
            sm = await c.shot(f"05_bg_{mode}")
            if content_fraction(sm) <= 0.015:
                okbg = False
        await c.eval("(() => { const g=document.querySelector('#groundchk'); g.checked=false; g.dispatchEvent(new Event('change')); })()")
        await asyncio.sleep(0.7)
        await c.eval("(() => { const g=document.querySelector('#groundchk'); g.checked=true; g.dispatchEvent(new Event('change')); })()")
        await asyncio.sleep(0.7)
        report("5 background modes + ground toggle", okbg, "model visible in all modes")

        # ---- 6. actions: add/transform/color/dup/delete/undo/redo --------
        async def api(op, params=None):
            return await c.eval(
                f"""fetch('/api/action', {{method:'POST', headers:{{'Content-Type':'application/json'}},
                    body: JSON.stringify({{op:'{op}', params:{json.dumps(params or {})}}})}})
                    .then(r=>r.json())""", await_promise=True)
        st0 = await c.eval("fetch('/api/state').then(r=>r.json()).then(j=>j.state.object_count)",
                           await_promise=True)
        await c.eval("(() => { const k=document.querySelector('#primkind'); if(k) k.value='cube'; })()")
        j = await api("add_primitive", {"kind": "cube"})
        created = j.get("created")
        await c.wait_for("window.__bwui.meshCount > 100", timeout=60)
        await api("transform", {"name": created, "location": [3, 0, 2]})
        j = await api("set_material", {"name": created, "color": "#ff0000"})
        _o = next((x for x in j["state"]["objects"] if x["name"] == created), {})
        _col = (_o.get("material") or {}).get("color") or _o.get("color") or []
        mat_ok = len(_col) == 3 and all(abs(a - b) < 0.01 for a, b in zip(_col, [1, 0, 0]))
        j = await api("duplicate", {"name": created})
        dup = j.get("created")
        st1 = await c.eval("fetch('/api/state').then(r=>r.json()).then(j=>j.state.object_count)",
                           await_promise=True)
        await api("delete", {"name": dup})
        await api("delete", {"name": created})
        st2 = await c.eval("fetch('/api/state').then(r=>r.json()).then(j=>j.state.object_count)",
                           await_promise=True)
        await c.eval("document.querySelector('#undo').click()")
        await asyncio.sleep(6)
        st3 = await c.eval("fetch('/api/state').then(r=>r.json()).then(j=>j.state.object_count)",
                           await_promise=True)
        await c.eval("document.querySelector('#redo').click()")
        await asyncio.sleep(6)
        st4 = await c.eval("fetch('/api/state').then(r=>r.json()).then(j=>j.state.object_count)",
                           await_promise=True)
        report("6 actions add/transform/color/dup/delete/undo/redo",
               st1 == st0 + 2 and st2 == st0 and st3 == st0 + 1 and st4 == st0 and mat_ok,
               f"counts {st0}->{st1}->{st2} undo->{st3} redo->{st4} material_ok={mat_ok}")

        # ---- 7. PHOTO FLOW REGRESSION ------------------------------------
        await c.eval("document.querySelector('#drawertoggle') ? null : null")
        doc = await c.send("DOM.getDocument", depth=1)
        root = doc["root"]["nodeId"]
        q = await c.send("DOM.querySelector", nodeId=root, selector="#photofile")
        test_img = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "outputs", "render.png")
        await c.send("DOM.setFileInputFiles", files=[test_img], nodeId=q["nodeId"])
        await asyncio.sleep(1.5)
        prev_shown = await c.eval("getComputedStyle(document.querySelector('#photopreview')).display")
        await c.eval("document.querySelector('#photosubmit').click()")
        job_ok = await c.wait_for(
            "document.querySelector('#photojobs') && /pending|in coda|queue/i.test(document.querySelector('#photojobs').textContent)",
            timeout=40)
        await asyncio.sleep(1)
        # back to the 3D model, exactly like John did
        await c.eval("document.querySelector('#show3d').click()")
        await asyncio.sleep(1.5)
        mc = await c.eval("window.__bwui.meshCount")
        s7 = await c.shot("07_photo_back_to_3d")
        cf7 = content_fraction(s7)
        report("7 PHOTO REGRESSION: model still visible after photo submit",
               job_ok and mc > 50 and cf7 > 0.02,
               f"preview={prev_shown} job_listed={job_ok} meshes={mc} content={cf7:.3f}")

        # ---- 8. scene switch ----------------------------------------------
        await api("save_copy", {"name": "e2e_copy.blend"})
        await c.eval("fetch('/api/scenes').then(r=>r.json()).then(()=>{})", await_promise=True)
        await c.eval("location.reload()")
        await c.wait_for("window.__bwui && window.__bwui.meshCount > 50", timeout=150)
        # wait until the scene <select> actually lists the copy before using it
        await c.wait_for(
            "[...document.querySelector('#sceneselect').options].some(o=>o.value==='e2e_copy.blend')",
            timeout=60)
        await asyncio.sleep(2)
        await c.eval("""(() => { const s=document.querySelector('#sceneselect');
          s.value='e2e_copy.blend'; })()""")
        await c.eval("document.querySelector('#openscene').click()")
        await c.wait_for("window.__bwui.meshCount > 50", timeout=90)
        await asyncio.sleep(1.5)
        mc_a = await c.eval("window.__bwui.meshCount")
        await c.wait_for(
            "[...document.querySelector('#sceneselect').options].some(o=>o.value==='osprey.blend')",
            timeout=60)
        await c.eval("""(() => { const s=document.querySelector('#sceneselect');
          s.value='osprey.blend'; })()""")
        await c.eval("document.querySelector('#openscene').click()")
        await c.wait_for("window.__bwui.meshCount > 50", timeout=90)
        await asyncio.sleep(1.5)
        mc_b = await c.eval("window.__bwui.meshCount")
        s8 = await c.shot("08_scene_back")
        report("8 scene switch forth/back", mc_a > 50 and mc_b > 50
               and content_fraction(s8) > 0.02, f"copy meshes={mc_a} osprey meshes={mc_b}")

        # ---- 9. render -----------------------------------------------------
        await c.eval("document.querySelector('#renderbtn').click()")
        rok = await c.wait_for(
            "(() => { const i=document.querySelector('#renderimg'); return i && i.style.display!=='none' && i.naturalWidth>0; })()",
            timeout=600)
        await asyncio.sleep(1)
        s9 = await c.shot("09_render")
        await c.eval("document.querySelector('#show3d').click()")
        await asyncio.sleep(1.5)
        mc9 = await c.eval("window.__bwui.meshCount")
        report("9 render PNG shown, back to 3D", bool(rok) and mc9 > 50,
               f"render_shown={rok} meshes_after={mc9}")

        # ---- 10. reload ----------------------------------------------------
        await c.send("Page.reload")
        ok10 = await c.wait_for("window.__bwui && window.__bwui.meshCount > 50", timeout=150)
        await asyncio.sleep(2.5)
        s10 = await c.shot("10_reload")
        report("10 reload: model back", bool(ok10) and content_fraction(s10) > 0.02,
               f"content={content_fraction(s10):.3f}")

        # ---- 11. desktop reduced -------------------------------------------
        await c.send("Emulation.setDeviceMetricsOverride", width=1600, height=900,
                     deviceScaleFactor=1, mobile=False)
        await c.send("Page.reload")
        ok11 = await c.wait_for("window.__bwui && window.__bwui.meshCount > 50", timeout=150)
        await asyncio.sleep(2.5)
        s11 = await c.shot("11_desktop")
        await c.eval("document.querySelector('#paneltoggle').click()")
        await asyncio.sleep(0.8)
        await c.eval("document.querySelector('#paneltoggle').click()")
        await asyncio.sleep(0.8)
        mc11 = await c.eval("window.__bwui.meshCount")
        report("11 desktop load + panels", bool(ok11) and mc11 > 50
               and content_fraction(s11) > 0.02,
               f"content={content_fraction(s11):.3f} meshes={mc11}")
        # ---- 12. UI controls click-through with REAL taps ----------------
        # JS .click() (used above) bypasses hit-testing: it fires handlers
        # even on elements covered by another layer. These checks tap the
        # real coordinates (CDP touch) and verify elementFromPoint first —
        # this is what caught the drawer-under-header overlap (2026-12-15).
        async def tap_el(sel, timeout=30):
            loc = await c.eval(f"""(() => {{ const el = document.querySelector('{sel}');
              if (!el) return null; el.scrollIntoView({{block:'nearest'}});
              const r = el.getBoundingClientRect();
              const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
              const top = document.elementFromPoint(cx, cy);
              return {{cx, cy, hit: !!(top && (top === el || el.contains(top)))}}; }})()""")
            if not loc or not loc["hit"]:
                return False
            await c.touch("touchStart", [(loc["cx"], loc["cy"], 1)])
            await asyncio.sleep(0.06)
            await c.touch("touchEnd", [])
            return True

        async def drawer_settled(open_state, timeout=30):
            if open_state:
                return await c.wait_for(
                    "document.querySelector('#sidepanel').classList.contains('open') && "
                    "getComputedStyle(document.querySelector('#sidepanel')).transform === 'none'",
                    timeout=timeout)
            return await c.wait_for(
                "!document.querySelector('#sidepanel').classList.contains('open') && "
                "document.querySelector('#sidepanel').getBoundingClientRect().left >= innerWidth - 1",
                timeout=timeout)

        # 12a (desktop): every top-bar menu opens a real dropdown; disabled
        # entries must carry an honest reason in their tooltip (nothing
        # pretends to do what the headless backend cannot do).
        menus = await c.eval("""(async () => {
          const out = {};
          for (const name of ['File','Edit','Render','Window','Help']) {
            const btn = [...document.querySelectorAll('.menu[data-menu]')]
              .find(x => x.textContent === name);
            if (!btn) { out[name] = 'missing'; continue; }
            btn.click();
            await new Promise(r => setTimeout(r, 60));
            const drop = document.querySelector('#menumain');
            const items = [...drop.querySelectorAll('button.mi')];
            const dis = items.filter(b => b.disabled);
            out[name] = { on: drop.classList.contains('on'), n: items.length,
              dis: dis.length, why: dis.every(b => (b.title || '').length > 8) };
            document.body.click();
            await new Promise(r => setTimeout(r, 40));
          }
          return out; })()""", await_promise=True)
        menu_ok = bool(menus) and len(menus) == 5 and all(
            isinstance(v, dict) and v["on"] and v["n"] > 0 and v["why"]
            for v in menus.values())
        report("12a desktop menus open, real items + honest disabled reasons",
               menu_ok, str(menus))

        # 12b (desktop): a menu entry really runs the SAME backend handler as
        # the matching UI button (Edit > Seleziona tutto -> select_all op).
        await c.eval("""(() => { const b = [...document.querySelectorAll('.menu[data-menu]')]
          .find(x => x.textContent === 'Edit'); if (b) b.click(); })()""")
        await asyncio.sleep(0.3)
        await c.shot("12_menu_edit")
        picked = await c.eval("""(() => { const it = [...document.querySelectorAll('#menumain button.mi')]
          .find(b => b.textContent.startsWith('Seleziona tutto'));
          if (!it || it.disabled) return false; it.click(); return true; })()""")
        ran = await c.wait_for(
            "document.querySelector('#statuspill').textContent.startsWith('OK')", timeout=60)
        report("12b desktop menu action runs (Edit > Seleziona tutto)",
               bool(picked and ran), f"picked={picked} status_ok={ran}")
        await api("show_all", {})

        # 12b2 (desktop): with the Select tool active, a left click in the
        # viewport selects a piece EVEN with the few-pixel hand jitter of a
        # real mouse click. Regression (2026-12-18): the old 4px
        # click-vs-drag threshold swallowed every jittery desktop click, so
        # clicking a piece looked like it did nothing.
        await c.eval("window.__setActiveTool('select')")
        pts = await c.eval("""(() => {
          const b = window.__bwui; if (!b || !b.model) return null;
          const THREE = b.THREE, r = document.querySelector('canvas').getBoundingClientRect();
          const out = [];
          b.model.traverse(n => { if (!n.isMesh) return;
            const cc = new THREE.Box3().setFromObject(n).getCenter(new THREE.Vector3());
            const v = cc.clone().project(b.camera3); if (v.z < -1 || v.z > 1) return;
            const x = r.left + (v.x * 0.5 + 0.5) * r.width;
            const y = r.top + (-v.y * 0.5 + 0.5) * r.height;
            if (x > r.left + 6 && x < r.right - 6 && y > r.top + 6 && y < r.bottom - 6)
              out.push({x, y}); });
          return out; })()""")
        sel_click = None
        for p in (pts or [])[:30]:
            before = await c.eval("window.__bwui.selectedName")
            jx, jy = p["x"] + 6, p["y"] + 6   # a real click is never motionless
            await c.send("Input.dispatchMouseEvent", type="mouseMoved", x=p["x"], y=p["y"])
            await c.send("Input.dispatchMouseEvent", type="mousePressed",
                         x=p["x"], y=p["y"], button="left", clickCount=1)
            await c.send("Input.dispatchMouseEvent", type="mouseMoved", x=jx, y=jy, button="left")
            await asyncio.sleep(0.05)
            await c.send("Input.dispatchMouseEvent", type="mouseReleased",
                         x=jx, y=jy, button="left", clickCount=1)
            await asyncio.sleep(0.35)
            after = await c.eval("window.__bwui.selectedName")
            if after and after != before:
                sel_click = f"{before} -> {after}"; break
        report("12b2 desktop left-click selects a piece (6px hand jitter)",
               bool(sel_click), f"points={len(pts or [])} result={sel_click}")

        # 12b3 (desktop): the click must select the piece that IS UNDER THE
        # CURSOR, and it must not move the view. Regression (2026-12-18): the
        # "pivot" handler translated the camera by delta on every
        # pointerdown, so the image slid by that delta on each click (first
        # click right, then 7/7 wrong) and a right click shifted/zoomed the
        # view. Measured with frontmost-point raycast + camera position.
        await c.eval("window.__setActiveTool('select')")
        cam_pos = "window.__bwui.camera3.position.toArray()"
        # Wait for OrbitControls' damping to settle: the earlier gesture tests
        # leave the camera gliding, and a moving camera makes any pre-computed
        # screen point stale (that is what made the first run of this test
        # report misses).
        for _ in range(40):
            a = await c.eval(cam_pos)
            await asyncio.sleep(0.3)
            b = await c.eval(cam_pos)
            if max(abs(x - y) for x, y in zip(a, b)) < 1e-6:
                break
        F = """(() => { const b=window.__bwui,THREE=b.THREE,cam=b.camera3;
          const cv=document.querySelector('canvas'), r=cv.getBoundingClientRect();
          const ray=new THREE.Raycaster(); const names=new Set();
          b.model.traverse(m=>{ if(m.isMesh) names.add(m.name); });
          const found={};
          const x1=Math.min(r.right,innerWidth)-8, y1=Math.min(r.bottom,innerHeight)-8;
          for(let y=r.top+8;y<y1;y+=7){ for(let x=r.left+8;x<x1;x+=7){
            if(document.elementFromPoint(x,y)!==cv) continue;  // overlay on top
            const nd=new THREE.Vector2(((x-r.left)/r.width)*2-1,-((y-r.top)/r.height)*2+1);
            ray.setFromCamera(nd,cam); const hs=ray.intersectObject(b.model,true);
            if(!hs.length) continue; let n=hs[0].object;
            while(n&&!names.has(n.name)) n=n.parent;
            if(n&&names.has(n.name)&&!found[n.name]) found[n.name]={x,y}; } }
          return found; })()"""
        front = await c.eval(F) or {}
        hits_ok, tried = 0, 0
        for nm in list(front.keys())[:6]:
            fresh = await c.eval(F) or {}     # point for THIS click, current view
            if nm not in fresh:
                continue
            pt = fresh[nm]
            before = await c.eval("window.__bwui.selectedName")
            if nm == before:
                continue
            p0 = await c.eval(cam_pos)
            await c.send("Input.dispatchMouseEvent", type="mouseMoved", x=pt["x"], y=pt["y"])
            await c.send("Input.dispatchMouseEvent", type="mousePressed",
                         x=pt["x"], y=pt["y"], button="left", clickCount=1)
            await asyncio.sleep(0.05)
            await c.send("Input.dispatchMouseEvent", type="mouseReleased",
                         x=pt["x"], y=pt["y"], button="left", clickCount=1)
            await asyncio.sleep(0.35)
            tried += 1
            sel = await c.eval("window.__bwui.selectedName")
            p1 = await c.eval(cam_pos)
            moved = max(abs(a - b) for a, b in zip(p0, p1))
            if sel == nm and moved < 1e-6:
                hits_ok += 1
            else:
                print(f"   miss piece={nm!r} selected={sel!r} camera_moved={moved:.6f}")
        have_box = await c.eval(
            "window.__bwui.scene3.children.some(o=>o.type==='BoxHelper')")
        # a right CLICK must not move the camera either
        r0 = await c.eval(cam_pos)
        rpt = list(front.values())[0] if front else {"x": 400, "y": 400}
        await c.send("Input.dispatchMouseEvent", type="mousePressed",
                     x=rpt["x"], y=rpt["y"], button="right", clickCount=1)
        await asyncio.sleep(0.05)
        await c.send("Input.dispatchMouseEvent", type="mouseReleased",
                     x=rpt["x"], y=rpt["y"], button="right", clickCount=1)
        await asyncio.sleep(0.3)
        r1 = await c.eval(cam_pos)
        r_moved = max(abs(a - b) for a, b in zip(r0, r1))
        report("12b3 click selects the piece under the cursor, no view shift "
               "(left & right)", tried > 0 and hits_ok == tried and bool(have_box)
               and r_moved < 1e-6,
               f"frontmost={tried} ok={hits_ok} box={bool(have_box)} rclick_cam_move={r_moved:.6f}")

        # back to mobile for the tap tests
        await c.send("Emulation.setDeviceMetricsOverride", width=412, height=915,
                     deviceScaleFactor=2, mobile=True)
        await c.send("Page.reload")
        await c.wait_for("window.__bwui && window.__bwui.meshCount > 50", timeout=150)
        await asyncio.sleep(2)

        # 12c drawer: panehead controls hittable (not covered by header),
        # selall answers, close button really closes
        ok_open = await tap_el("#paneltoggle") and await drawer_settled(True)
        hit_sel = await c.eval("""(() => { const el = document.querySelector('#selall');
          const r = el.getBoundingClientRect();
          const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          return !!(top && (top === el || el.contains(top))); })()""")
        await tap_el("#selall")
        await c.wait_for(
            "document.querySelector('#statuspill').textContent.startsWith('OK')", timeout=60)
        sel_status = await c.eval("document.querySelector('#statuspill').textContent")
        ok_close = await tap_el("#drawertoggle") and await drawer_settled(False)
        report("12c drawer panehead hittable + selall + close (real taps)",
               bool(ok_open and hit_sel and sel_status.startswith("OK") and ok_close),
               f"open={ok_open} selall_hit={hit_sel} status={sel_status!r} close={ok_close}")

        # 12d isolate (quick bar, drawer closed) -> hidden bar -> with the
        # drawer OPEN its Mostra tutto button must stay tappable (z-order)
        await c.eval("""(() => { const rows = [...document.querySelectorAll('#outliner .obj')];
          if (rows[0]) rows[0].click(); })()""")
        await asyncio.sleep(1)
        await tap_el("#isolatebtn")
        bar_on = await c.wait_for(
            "document.querySelector('#hiddenbar').classList.contains('on')", timeout=60)
        await tap_el("#paneltoggle")
        await drawer_settled(True)
        await tap_el("#hiddenbarbtn")
        shown = await c.wait_for(
            "![...document.querySelectorAll('#outliner .obj')].some(x => x.classList.contains('hiddenobj'))",
            timeout=60)
        report("12d isolate + hiddenbar Mostra tutto (drawer open)",
               bool(bar_on and shown), f"bar_on={bar_on} all_shown={shown}")
        await tap_el("#drawertoggle")
        await drawer_settled(False)

        # 12e render view toggle via real taps; if the image cannot load
        # the UI must fall back to the 3D view instead of a broken panel
        await tap_el("#showrender")
        await asyncio.sleep(2.5)
        disp = await c.eval("document.querySelector('#renderimg').style.display")
        nw = await c.eval("document.querySelector('#renderimg').naturalWidth")
        guard_ok = (disp == "block" and nw > 0) or disp == "none"
        if disp == "block":
            await tap_el("#show3d")
            await asyncio.sleep(0.8)
            disp = await c.eval("document.querySelector('#renderimg').style.display")
        report("12e showrender/show3d toggle (real taps)", bool(guard_ok and disp == "none"),
               f"display={disp} naturalWidth={nw}")
        await api("show_all", {})

        report("console errors total", len(c.console_errors) == 0,
               f"{len(c.console_errors)} {c.console_errors[:3]}")
        report("HTTP >=400 responses", len(c.bad_responses) == 0,
               f"{len(c.bad_responses)} {c.bad_responses[:4]}")
    finally:
        try:
            await c.close()
        except Exception:
            pass
        proc.terminate()

    fails = [r for r in RESULTS if not r[1]]
    print(f"\n== E2E SUMMARY: {len(RESULTS) - len(fails)}/{len(RESULTS)} PASS ==")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
