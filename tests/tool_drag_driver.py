#!/usr/bin/env python3
"""Headless driver for the tool-drag self-test (?selftest=tools).

Starts a SANDBOX copy of the backend from this worktree on WEBUI_PORT
(default 8099, never the production 8082), drives headless Chrome
(412x915, swiftshader) via the CDP helper from e2e_headless.py, waits for
the in-page TOOLTEST to finish and prints its numeric results.
Exit 0 only if every tool block PASSes and TOOLTEST DONE is reached.
"""
import argparse, asyncio, json, os, subprocess, sys, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_headless as E  # CDP class + PORT


async def amain():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--timeout", type=int, default=900)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    env = dict(os.environ, WEBUI_PORT=str(args.port), WEBUI_ROOT=args.root)
    server = subprocess.Popen(
        [sys.executable, os.path.join(args.root, "source/backend/server.py")],
        cwd=args.root, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    chrome = None
    try:
        # wait for the sandbox backend
        t0 = time.time()
        while time.time() - t0 < 90:
            try:
                with urllib.request.urlopen(base + "/api/build", timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(1)
        else:
            print("DRIVER FAIL: sandbox backend never came up"); return 1

        profile = "/tmp/bw-tooldrag-profile"
        subprocess.run(["rm", "-rf", profile])
        chrome = subprocess.Popen(
            ["google-chrome", "--headless=new", f"--remote-debugging-port={E.PORT}",
             "--remote-debugging-address=127.0.0.1", "--use-angle=swiftshader",
             "--no-sandbox", "--disable-dev-shm-usage",
             f"--user-data-dir={profile}", "--window-size=412,915", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        c = E.CDP()
        await c.connect()
        await c.send("Page.enable"); await c.send("Runtime.enable")
        await c.send("Log.enable")
        await c.send("Emulation.setDeviceMetricsOverride",
                     width=412, height=915, deviceScaleFactor=2, mobile=True)
        await c.send("Page.navigate", url=base + "/?selftest=tools")
        ok = await c.wait_for(
            "(() => { const e = document.getElementById('tooltest-result');"
            " return e && e.textContent.includes('TOOLTEST DONE'); })()",
            timeout=args.timeout, step=2)
        text = await c.eval(
            "(() => { const e = document.getElementById('tooltest-result');"
            " return e ? e.textContent : 'NO RESULT ELEMENT'; })()")
        print(text)
        try:
            await c.shot("tooldrag_final")
        except Exception:
            pass
        if c.console_errors:
            print("console errors:", c.console_errors[:5])
        if not ok:
            print("DRIVER FAIL: timeout waiting for TOOLTEST DONE"); return 1
        fails = [ln for ln in text.splitlines() if "FAIL" in ln or "ERROR" in ln]
        passes = [ln for ln in text.splitlines() if ln.rstrip().endswith("PASS")]
        print(f"blocks PASS={len(passes)} FAIL={len(fails)}")
        return 0 if (not fails and len(passes) >= 5) else 1
    finally:
        if chrome:
            chrome.terminate()
        server.terminate()


if __name__ == "__main__":
    sys.exit(asyncio.run(amain()))
