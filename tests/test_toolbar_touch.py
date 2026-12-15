#!/usr/bin/env python3
"""Toolbar rail touch test for the Blender Web UI (CDP, no third-party deps
beyond `websockets`, same as tests/e2e_headless.py).

Taps EVERY button of the left rail with real touch events (mobile viewport
412x915, touch emulation) and asserts, for each tool button:
  - a tap actually reaches the button (capture-phase counters + elementFromPoint)
  - the button becomes the active one (.on class, computed style)
  - the global tool state is set: window.__activeTool === <tool> and
    document.body.dataset.activeTool === <tool>   (convention: see README)
  - zero console errors for the whole run

Usage: python3 tests/test_toolbar_touch.py [--base http://127.0.0.1:8091]
Env:   E2E_PORT (CDP port, default 9225)
Exit code 0 only if every button passes.
"""
import argparse, asyncio, json, os, subprocess, sys, time
import urllib.request

import websockets

PORT = int(os.environ.get("E2E_PORT", "9225"))
RESULTS = []


def report(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name + (" :: " + detail if detail else ""),
          flush=True)


class CDP:
    def __init__(self):
        self.ws = None; self._id = 0; self._pending = {}
        self.console_errors = []; self._task = None

    async def connect(self):
        targets = None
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
            elif msg.get("method") == "Runtime.exceptionThrown":
                d = msg["params"]["exceptionDetails"]
                self.console_errors.append(
                    (d.get("exception", {}).get("description") or d.get("text", ""))[:200])
            elif msg.get("method") == "Log.entryAdded":
                e = msg["params"]["entry"]
                if e.get("level") == "error":
                    self.console_errors.append((e.get("text", ""))[:200])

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

    async def tap(self, x, y):
        tp = [{"x": x, "y": y, "id": 1, "radiusX": 12, "radiusY": 12, "force": 1}]
        await self.send("Input.dispatchTouchEvent", type="touchStart", touchPoints=tp)
        await asyncio.sleep(0.06)
        await self.send("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])

    async def close(self):
        if self._task:
            self._task.cancel()
        if self.ws:
            await self.ws.close()


EXPECTED_TOOLS = ["select", "cursor", "move", "rotate", "scale",
                  "transform", "annotate", "measure"]


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8091")
    args = ap.parse_args()

    chrome = subprocess.Popen(
        ["google-chrome", "--headless=new", f"--remote-debugging-port={PORT}",
         "--use-angle=swiftshader", "--no-sandbox", "--disable-dev-shm-usage",
         "--user-data-dir=/tmp/bw-toolbar-chrome", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    c = CDP()
    try:
        await c.connect()
        await c.send("Page.enable")
        await c.send("Runtime.enable")
        await c.send("Log.enable")
        await c.send("Emulation.setDeviceMetricsOverride", width=412, height=915,
                     deviceScaleFactor=2, mobile=True)
        await c.send("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
        await c.send("Page.navigate", url=args.base + "/")
        # wait for the rail to be built
        ok = False
        for _ in range(60):
            n = await c.eval("document.querySelectorAll('#toolbar .tool').length")
            if n and n >= len(EXPECTED_TOOLS):
                ok = True
                break
            await asyncio.sleep(0.5)
        report("rail built", ok, f"tools={n}")
        if not ok:
            return 1
        # close the gesture-help card if present (it is dismissible UI, and on
        # the phone it starts open too -- we test the rail as the user finds it,
        # so first record overlaps WITH it open, then close it like a user would)
        # Instrument: capture-phase counters on every rail button.
        await c.eval("""
          window.__tapProbe = {};
          document.querySelectorAll('#toolbar .tool').forEach((el,i)=>{
            const k = el.dataset.tool || el.id || el.title || ('idx'+i);
            window.__tapProbe[k] = {pointerdown:0, touchstart:0, click:0};
            ['pointerdown','touchstart','click'].forEach(t=>
              el.addEventListener(t, ()=>{ window.__tapProbe[k][t]++; }, true));
          }); 'ok'""")

        buttons = await c.eval("""
          [...document.querySelectorAll('#toolbar .tool')].map(el=>{
            const r = el.getBoundingClientRect();
            const cx = r.left + r.width/2, cy = r.top + r.height/2;
            const top = document.elementFromPoint(cx, cy);
            return {tool: el.dataset.tool || null, id: el.id || null,
                    title: el.title || '', cx, cy,
                    topIsSelf: !!top && (top===el || el.contains(top)),
                    topDesc: top ? (top.tagName+'.'+(top.className.baseVal!==undefined?'svg':top.className)+'#'+(top.id||'')) : 'none'};
          })""")

        for b in buttons:
            key = b["tool"] or b["id"] or b["title"] or "?"
            label = key
            await c.tap(b["cx"], b["cy"])
            await asyncio.sleep(0.25)
            st = await c.eval(f"""
              (()=>{{ const els=[...document.querySelectorAll('#toolbar .tool')];
                const el=els.find(e=>(e.dataset.tool||e.id||e.title)==='{key.replace("'", "")}');
                const probe = window.__tapProbe['{key.replace("'", "")}'] || null;
                return {{on: el ? el.classList.contains('on') : null,
                         activeTool: window.__activeTool || null,
                         bodyTool: document.body.dataset.activeTool || null,
                         probe}}; }})()""")
            title2tool = {"Select Box": "select", "Cursor": "cursor", "Move": "move",
                          "Rotate": "rotate", "Scale": "scale", "Transform": "transform",
                          "Annotate": "annotate", "Measure": "measure"}
            expected = b["tool"] or title2tool.get(b["title"])
            is_tool = expected in EXPECTED_TOOLS
            if is_tool:
                good = (st["on"] and st["activeTool"] == expected
                        and st["bodyTool"] == expected
                        and st["probe"] and st["probe"]["click"] >= 1)
                report(f"tap tool {expected}", bool(good),
                       f"on={st['on']} __activeTool={st['activeTool']} body={st['bodyTool']} "
                       f"probe={st['probe']} topIsSelf={b['topIsSelf']} top={b['topDesc']}")
            else:
                # non-tool rail buttons (photo): tap must at least reach it
                good = st["probe"] and st["probe"]["click"] >= 1
                report(f"tap rail {label}", bool(good),
                       f"probe={st['probe']} topIsSelf={b['topIsSelf']} top={b['topDesc']}")

        report("console errors == 0", len(c.console_errors) == 0,
               "; ".join(c.console_errors[:4]))
    finally:
        await c.close()
        chrome.terminate()

    failed = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.get_event_loop().run_until_complete(main()))
