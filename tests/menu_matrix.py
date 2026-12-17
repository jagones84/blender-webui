#!/usr/bin/env python3
"""Blender Web UI - top-bar menu matrix (headless Chrome + CDP).

Every ENABLED item of the five top-bar menus (File / Edit / Render /
Window / Help) is clicked with a REAL mouse event (a JS .click() is not a
user gesture, so fullscreen and downloads would behave differently) and
must produce a concrete effect: a job that ends without an error, a
download, a dialog, a DOM change (class/style/active element), a
window.open, or a status message.

Why it is separate from tests/e2e_headless.py: that suite drives the
viewport and touches a specific model; this one only exercises the menus,
so it runs on ANY scene (any instance, any state). It is the check that
finds dead menu entries.

Usage:
  python3 tests/menu_matrix.py [--base http://127.0.0.1:8082] [--mobile]
  python3 tests/menu_matrix.py --destructive     # add New/Revert/Save As/
                                                 # Batch Rename/Quit/undo_to
Exit code 0 only if every check passes.
Env: E2E_PORT (CDP port, default 9334), MENU_SHOTS (screenshots dir).
"""
import argparse, asyncio, json, os, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("E2E_PORT", "9334")   # do not collide with run_e2e.sh
os.environ.setdefault("E2E_SHOTS", "/tmp/bw-menu-shots")
import e2e_headless as E                    # reuse the CDP driver + report()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8082")
    ap.add_argument("--mobile", action="store_true", help="412x915 touch viewport")
    ap.add_argument("--destructive", action="store_true",
                    help="also exercise New / Revert / Save As / Save Incremental / "
                         "Batch Rename / Quit / Undo-history (use on a scratch instance)")
    args = ap.parse_args()
    os.makedirs(E.SHOTS, exist_ok=True)
    dl = "/tmp/bw-menu-downloads"
    os.makedirs(dl, exist_ok=True)
    for f in os.listdir(dl):
        os.remove(os.path.join(dl, f))

    proc = subprocess.Popen(
        ["google-chrome", "--headless=new", f"--remote-debugging-port={E.PORT}",
         "--remote-debugging-address=127.0.0.1", "--use-angle=swiftshader",
         "--no-sandbox", "--disable-dev-shm-usage",
         "--user-data-dir=/tmp/bw-menu-profile", "--window-size=1600,900",
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    c = E.CDP()
    try:
        await c.connect()
        for d in ("Page.enable", "Runtime.enable", "Log.enable", "DOM.enable",
                  "Network.enable"):
            await c.send(d)
        try:
            await c.send("Browser.setDownloadBehavior", behavior="allow",
                         downloadPath=dl)
        except Exception:
            pass
        if args.mobile:
            await c.send("Emulation.setDeviceMetricsOverride", width=412, height=915,
                         deviceScaleFactor=2, mobile=True)
        await c.send("Page.navigate", url=args.base + "/")
        if not await c.wait_for("window.__bwui && window.__bwui.meshCount > 0", timeout=180):
            E.report("menu matrix: instance loaded", False, "no __bwui/meshCount")
            return 1
        E.report("menu matrix: instance loaded", True,
                 f"meshes={await c.eval('window.__bwui.meshCount')}")
        await asyncio.sleep(1.5)

        # Instrument: count clicks on the hidden file input (Import) and
        # neutralise window.open so a link item cannot steal the session.
        await c.eval("""(() => {
          window.__upClicks=0;
          const u=document.querySelector('#upload');
          if(u) u.addEventListener('click',()=>window.__upClicks++);
          window.__probeOpen=null; window.__origOpen=window.open;
          window.open=function(u,n,f){ window.__probeOpen=u; return {closed:false}; };
        })()""")

        SNAP = """(() => ({
          ws: [...document.querySelectorAll('#wsbar .ws')].findIndex(x=>x.classList.contains('on')),
          side: document.querySelector('#sidepanel').classList.contains('open'),
          sec: (()=>{const p=document.querySelector('#sectionpanel'); return p?getComputedStyle(p).display:null;})(),
          gest: document.querySelector('#gesturehelp').classList.contains('gone'),
          rpt: document.querySelector('#renderimg').style.display,
          fs: !!document.fullscreenElement,
          up: window.__upClicks||0,
        }))()"""
        S = "document.querySelector('#statuspill').textContent"

        async def open_menu(name):
            return await c.eval("""(async () => {
              const b=[...document.querySelectorAll('.menu[data-menu]')].find(x=>x.textContent===%s);
              if(!b) return false; b.click();
              await new Promise(r=>setTimeout(r,120));
              return document.querySelector('#menumain').classList.contains('on'); })()"""
              % json.dumps(name), await_promise=True)

        async def label_state(name):
            return await c.eval("""(() => { const b=[...document.querySelectorAll('.menu[data-menu]')]
              .find(x=>x.textContent===%s); if(!b) return null;
              const r=b.getBoundingClientRect();
              return {visible: r.width>0 && r.height>0 && r.right>0 && r.left<innerWidth,
                      x:r.left+r.width/2, y:r.top+r.height/2}; })()""" % json.dumps(name))

        async def logo_state():
            return await c.eval("""(() => { const b=document.querySelector('#logomenu');
              if(!b) return null; const r=b.getBoundingClientRect();
              const t=document.elementFromPoint(r.left+r.width/2, r.top+r.height/2);
              return {visible: r.width>0, hit: !!(t && (t===b || b.contains(t))),
                      x:r.left+r.width/2, y:r.top+r.height/2}; })()""")

        async def open_named(name):
            """Open a top menu through the affordance the user really has:
            the label when it is on screen, otherwise the Blender logo menu
            (which is the only entry point under 820px)."""
            st = await label_state(name)
            if st and st["visible"]:
                await c.eval("document.body.click()")
                await asyncio.sleep(0.15)
                await c.mouse_click(st["x"], st["y"])
                await asyncio.sleep(0.3)
                return "label"
            lg = await logo_state()
            if not lg or not lg["hit"]:
                return None
            await c.eval("document.body.click()")
            await asyncio.sleep(0.15)
            await c.mouse_click(lg["x"], lg["y"])
            await asyncio.sleep(0.4)
            r = await item_rect(name)
            if not r:
                return None
            await c.mouse_click(r["x"], r["y"])
            await asyncio.sleep(0.4)
            return "logo"

        async def item_rect(label):
            return await c.eval("""(() => { const it=[...document.querySelectorAll('#menumain button.mi')]
              .find(b=>b.textContent.startsWith(%s)); if(!it) return null;
              const r=it.getBoundingClientRect();
              return {x:r.left+r.width/2, y:r.top+r.height/2, disabled:it.disabled,
                      title:it.title||''}; })()""" % json.dumps(label))

        async def click(menu, label):
            await c.eval("window.__probeOpen=null")
            how = await open_named(menu)
            if how is None:
                return None
            r = await item_rect(label)
            if not r:
                return None
            if r["disabled"]:
                return "disabled"
            await c.eval("window.__pre = " + SNAP)
            await c.mouse_click(r["x"], r["y"])
            return r

        async def wait_job(timeout=900):
            return await c.wait_for(
                "(()=>{const t=document.querySelector('#statuspill').textContent;"
                "return !t.includes('sta lavorando');})()", timeout=timeout)

        async def check(menu, label, expr="true", kind="ui", wait=0.6, py=None,
                        timeout=900):
            r = await click(menu, label)
            if r is None:
                E.report(f"{menu} > {label}", False, "item not found")
                return
            if r == "disabled":
                E.report(f"{menu} > {label}", False, "item is disabled")
                return
            if kind == "job":
                await wait_job(timeout=timeout)
                await asyncio.sleep(0.5)      # let the handler write its status
                expr = "(" + expr + ") && !" + S + ".startsWith('Errore')"
            elif kind == "dl":
                await asyncio.sleep(max(wait, 2.5))
            else:
                await asyncio.sleep(wait)
            val = await c.eval(expr) if expr != "py" else True
            if py is not None:
                val = bool(val) and bool(py())
            status = await c.eval(S)
            E.report(f"{menu} > {label}", bool(val), f"status={status[:70]!r}")
            if await c.eval("!!document.fullscreenElement"):
                await c.eval("document.exitFullscreen && document.exitFullscreen()")
                await asyncio.sleep(0.4)

        async def submenu(menu, label):
            how = await open_named(menu)
            if how is None:
                return None, None
            r = await item_rect(label)
            if not r:
                return None, None
            await c.mouse_click(r["x"], r["y"])
            await asyncio.sleep(0.8)
            items = await c.eval("""(() => [...document.querySelectorAll('#menumain button.mi')]
              .map(b=>({label:b.textContent, disabled:b.disabled})))()""")
            # the submenu must STAY open (a click that bubbles to the
            # "click outside" handler used to close it instantly) and its
            # entries must be hittable
            vis = await c.eval("""(() => { const d=document.querySelector('#menumain');
              const r=d.getBoundingClientRect();
              const its=[...d.querySelectorAll('button.mi')];
              const hits=its.filter(b=>{const q=b.getBoundingClientRect();
                const t=document.elementFromPoint(q.left+q.width/2, q.top+q.height/2);
                return !!(t && (t===b || b.contains(t)));}).length;
              return {on:d.classList.contains('on'), w:r.width, h:r.height,
                      n:its.length, hits:hits}; })()""")
            return items, vis

        # Menubar reachability: on a wide window the five labels must be on
        # screen; under 820px they are hidden by design, so the Blender logo
        # menu must then offer all five (the phone entry point).
        top_names = ["File", "Edit", "Render", "Window", "Help"]
        seen = {}
        for nm in top_names:
            st = await label_state(nm)
            seen[nm] = bool(st and st["visible"])
        lg = await logo_state()
        root_items = []
        if lg and lg["hit"]:
            await c.mouse_click(lg["x"], lg["y"])
            await asyncio.sleep(0.4)
            root_items = await c.eval(
                "[...document.querySelectorAll('#menumain button.mi')].map(b=>b.textContent)")
            await c.eval("document.body.click()")
            await asyncio.sleep(0.2)
        labels_ok = all(seen.values())
        logo_ok = all(any(str(i).startswith(n) for i in root_items) for n in top_names)
        E.report("menubar reachable (labels on screen, or logo menu with all five)",
                 labels_ok or logo_ok,
                 f"labels={seen} logo_hit={bool(lg and lg['hit'])} logo_menu={root_items[:7]}")

        # ------------------------------- File -------------------------------
        await check("File", "Apri scena", f"{S}.startsWith('OK: open_scene')", kind="job")
        await check("File", "Salva", f"{S}.startsWith('Scena salvata')", kind="job")
        dlgs = len(c.dialogs)
        await check("File", "Salva copia", py=lambda: len(c.dialogs) > dlgs)
        await check("File", "Importa file", "window.__upClicks > window.__pre.up")
        await check("File", "Scarica viewport .glb", kind="dl",
                    py=lambda: os.path.isfile(os.path.join(dl, "current.glb")))
        await check("File", "Scarica scena .blend", kind="dl",
                    py=lambda: os.path.isfile(os.path.join(dl, "scene.blend")))
        # ------------------------------- Edit -------------------------------
        await open_menu("Edit")
        await c.shot("menu_edit")          # artifact: the Edit menu rendered
        await c.eval("document.body.click()")
        await asyncio.sleep(0.2)
        await check("Edit", "Annulla", kind="job")
        await check("Edit", "Ripeti", kind="job")
        await check("Edit", "Rinomina oggetto attivo",
                    "document.activeElement && document.activeElement.id === 'newname'")
        await check("Edit", "Seleziona tutto", kind="job")
        await check("Edit", "Deseleziona tutto", kind="job")
        await check("Edit", "Inverti selezione", kind="job")
        await check("Edit", "Preferenze", f"{S}.includes('Preferenze')")
        # Edit ▸ Lock Object Modes: real toggle (Blender: prevents selecting
        # objects in a different mode -> different TYPE here).
        await check("Edit", "Blocca modalità oggetto",
                    "window.__bwui.lockObjectModes === true")
        await check("Edit", "Blocca modalità oggetto",
                    "window.__bwui.lockObjectModes === false")
        # Workspaces: the tabs really switch the layout (Blender manual,
        # Interface ▸ Window System ▸ Workspaces).
        ws_ok = True
        for w in ("modeling", "rendering", "sculpting", "layout"):
            await c.eval("window.__bwui.setWorkspace(%s)" % json.dumps(w))
            await asyncio.sleep(0.3)
            got = await c.eval("window.__bwui.workspace")
            note = await c.eval("document.querySelector('#wsnote').classList.contains('on')")
            want_note = w in ("sculpting",)
            ws_ok = ws_ok and got == w and note == want_note
        E.report("Workspaces switch the layout (and say so honestly)", bool(ws_ok),
                 f"last={await c.eval('window.__bwui.workspace')}")
        # ------------------------------ Render ------------------------------
        await check("Render", "Render immagine", kind="job", timeout=1200)
        for v in ("Frontale", "Sopra", "Laterale", "Prospettiva"):
            await check("Render", v, kind="job", timeout=1200)
        await check("Render", "Mostra ultimo render",
                    "document.querySelector('#renderimg').style.display === 'block'")
        await check("Render", "Torna alla vista 3D",
                    "document.querySelector('#renderimg').style.display === 'none'")
        # Render ▸ Render Animation / View Animation / Render Audio /
        # Lock Interface are REAL now (references-first: Blender 5.3 manual,
        # Interface ▸ Window System ▸ Topbar ▸ Render Menu).
        await check("Render", "Render animazione",
                    "window.__bwui.animCount > 0 && "
                    "document.querySelector('#animbar').classList.contains('on')",
                    kind="job", timeout=1800)
        await check("Render", "Vista animazione",
                    "document.querySelector('#animbar').classList.contains('on')")
        await check("Render", "Blocca interfaccia",
                    "window.__bwui.lockInterface === true")
        await check("Render", "Blocca interfaccia",
                    "window.__bwui.lockInterface === false")
        # ------------------------------ Window ------------------------------
        await check("Window", "Mostra/nascondi pannelli",
                    "document.querySelector('#sidepanel').classList.contains('open') !== window.__pre.side")
        await check("Window", "Pannello Sezione",
                    "getComputedStyle(document.querySelector('#sectionpanel')).display !== window.__pre.sec")
        await check("Window", "Legenda gesti",
                    "document.querySelector('#gesturehelp').classList.contains('gone') !== window.__pre.gest")
        await check("Window", "Vista 3D", "document.querySelector('#renderimg').style.display === 'none'")
        await check("Window", "Ultimo render", "document.querySelector('#renderimg').style.display === 'block'")
        await check("Window", "Schermo intero", "!!document.fullscreenElement !== window.__pre.fs")
        await check("Window", "Salva screenshot viewport", f"{S}.includes('Screenshot')", kind="dl")
        await check("Window", "Console di sistema",
                    "document.querySelector('#sysconsole').classList.contains('on')", wait=1.6)
        E.report("Window > Console di sistema shows the real Blender log",
                 await c.eval("(document.querySelector('#consolelog').textContent||'').length") > 80)
        await check("Window", "Console di sistema",
                    "!document.querySelector('#sysconsole').classList.contains('on')")
        await check("Window", "Barra di stato",
                    "document.querySelector('#statuspill').style.display === 'none'")
        await check("Window", "Barra di stato",
                    "document.querySelector('#statuspill').style.display !== 'none'")
        await check("Window", "Nuova finestra", "window.__probeOpen != null")
        await check("Window", "Workspace successivo",
                    "[...document.querySelectorAll('#wsbar .ws')].findIndex(x=>x.classList.contains('on')) !== window.__pre.ws")
        await check("Window", "Workspace precedente",
                    "[...document.querySelectorAll('#wsbar .ws')].findIndex(x=>x.classList.contains('on')) !== window.__pre.ws")
        # ------------------------------- Help -------------------------------
        for lab, url in (("Manuale Blender", "docs.blender.org"), ("Tutorial", "tutorials"),
                         ("Supporto", "blender.org/support/"), ("Community", "community"),
                         ("Scorciatoie da tastiera", "keymap"), ("Segnala un bug", "issues"),
                         ("Sito Blender", "www.blender.org"), ("Development Fund", "fund.blender.org"),
                         ("Blender Store", "store.blender.org")):
            await check("Help", lab, f"(window.__probeOpen||'').includes({json.dumps(url)})")
        await check("Help", "Informazioni", f"{S}.includes('build')")

        # ----------------------------- submenus -----------------------------
        sub, vis = await submenu("File", "Apri recente")
        labels = [s["label"] for s in (sub or [])]
        E.report("File > Apri recente: submenu stays open, real scenes, hittable",
                 bool(sub) and bool(vis) and vis["on"] and vis["h"] > 0
                 and vis["n"] > 0 and vis["hits"] == vis["n"]
                 and sub[0]["label"].startswith("\u25c2")
                 and not any("Nessuna scena recente" in l for l in labels)
                 and len(labels) > 2, f"vis={vis} {labels[:4]}")
        await c.eval("document.body.click()")
        sub, vis = await submenu("File", "Recupera")
        E.report("File > Recupera…: submenu stays open, history points hittable",
                 bool(sub) and bool(vis) and vis["on"] and vis["n"] > 0
                 and vis["hits"] == vis["n"]
                 and (any(not s["disabled"] for s in sub)
                      or any("Nessun punto" in s["label"] for s in sub)),
                 f"vis={vis} {[s['label'] for s in (sub or [])][:3]}")
        await c.eval("document.body.click()")
        sub, vis = await submenu("Edit", "Cronologia annulla")
        E.report("Edit > Cronologia annulla: submenu stays open, undo steps hittable",
                 bool(sub) and bool(vis) and vis["on"] and vis["h"] > 0
                 and vis["n"] > 0 and vis["hits"] == vis["n"]
                 and any(not s["disabled"] for s in sub),
                 f"vis={vis} {[s['label'] for s in (sub or [])][:4]}")
        await c.eval("document.body.click()")

        # --------------------- destructive (scratch instance) ---------------
        if args.destructive:
            async def stub(prompts=None):
                await c.eval("""(() => { window.__op=window.prompt; window.__oc=window.confirm;
                  window.__oclose=window.close; window.__pq=%s;
                  window.prompt=()=>window.__pq.shift(); window.confirm=()=>true;
                  window.close=()=>{}; })()""" % json.dumps(prompts or []))

            async def unstub():
                await c.eval("(() => { window.prompt=window.__op; window.confirm=window.__oc;"
                             " window.close=window.__oclose; })()")

            await stub()
            await check("File", "Nuovo", f"{S}.includes('Nuova scena')", kind="job")
            E.report("File > Nuovo: scene selector stays truthful",
                     await c.eval("document.querySelector('#sceneselect').value === '__new__'"))
            await unstub(); await stub(["menu_matrix.blend"])
            await check("File", "Salva con nome", f"{S}.includes('Salvata come')", kind="job")
            await unstub()
            await check("File", "Salva incrementale", f"{S}.includes('incrementale')", kind="job")
            await stub()
            await check("File", "Ripristina", f"{S}.includes('Ripristinata')", kind="job")
            await unstub(); await stub(["Cube", "CubeX"])
            target = await c.eval("""(() => { const o=(window.__bwui && window.__bwui.selectedName)||'';
              const st=document.querySelector('#outliner .obj'); return st?st.textContent:''; })()""")
            await check("Edit", "Rinomina multipla",
                        "/Rinomina multipla: [1-9][0-9]*/.test(" + S + ")", kind="job")
            await unstub()
            await submenu("Edit", "Cronologia annulla")
            r = await item_rect("Annulla 1 passo")
            if r:
                await c.mouse_click(r["x"], r["y"])
                await wait_job()
                await asyncio.sleep(0.5)
                E.report("Edit > Cronologia annulla > Annulla 1 passo runs undo_to",
                         await c.eval(f"{S}.includes('Annullati')"))
            await stub()
            await check("File", "Esci", f"{S}.includes('Scena salvata')", kind="job")
            await unstub()

        # ------------- menus vs a STUCK busy state (2026-12-18) ------------
        # A tab resumed after a request never settled keeps believing it is
        # working; every entry that went through a setBusy()-disabled control
        # (Render immagine, Viste rapide, Importa) then did NOTHING -- the
        # operator's "the menus don't load anything". Entries must act
        # regardless, and coming back to the foreground must clear the stale
        # state once the server says it is idle.
        stuck_dom = """(() => {
          document.querySelectorAll("#props button, #props input, #props select, " +
            "#renderbtn, #openscene, #uploadbtn, .timeline button").forEach(x=>x.disabled=true);
          document.body.classList.add("busy");
          document.querySelector('#statuspill').textContent="Blender sta lavorando: select \\u2026";
          return true; })()"""
        await c.eval(stuck_dom)
        await click("Render", "Frontale")
        await asyncio.sleep(1.5)
        s = await c.eval(S)
        E.report("menu Render > Frontale acts while the UI is stuck-busy",
                 "snapshot" in s, f"status={s[:60]!r}")

        # wait (server side) until no bpy job is in flight, then hang the
        # app's own call: that is exactly the frozen-tab state
        idle = False
        for _ in range(200):
            try:
                with urllib.request.urlopen(args.base + "/api/state", timeout=10) as r:
                    j = json.loads(r.read())
                if j.get("ok") and not j.get("busy") and not j.get("stale"):
                    idle = True
                    break
            except Exception:
                pass
            await asyncio.sleep(3)
        await c.eval("""(() => { const o=window.fetch; window.__of=o;
          window.fetch=(u,p)=>String(u).includes('/api/action') ? new Promise(()=>{}) : o(u,p); })()""")
        await click("Edit", "Seleziona tutto")
        await asyncio.sleep(1.5)
        held = await c.eval("document.body.classList.contains('busy')")
        await c.eval("(() => { if(window.__of) window.fetch=window.__of; })()")
        await c.eval("document.dispatchEvent(new Event('visibilitychange'))")
        await c.eval("window.dispatchEvent(new Event('focus'))")
        healed = await c.wait_for(
            "!document.body.classList.contains('busy')", timeout=30)
        E.report("a hung request is healed on return to the foreground",
                 bool(idle and held and healed),
                 f"server_idle={idle} held={held} healed={healed}")

        E.report("menu matrix: console errors", len(c.console_errors) == 0,
                 f"{len(c.console_errors)} {c.console_errors[:3]}")
        E.report("menu matrix: HTTP >= 400", len(c.bad_responses) == 0,
                 f"{len(c.bad_responses)} {c.bad_responses[:3]}")
        E.report("menu matrix: downloads seen", len(os.listdir(dl)) >= 2,
                 f"{sorted(os.listdir(dl))}")
    finally:
        try:
            await c.eval("(() => { if(window.__origOpen) window.open=window.__origOpen; })()")
        except Exception:
            pass
        try:
            await c.close()
        except Exception:
            pass
        proc.terminate()

    fails = [r for r in E.RESULTS if not r[1]]
    print(f"\n== MENU MATRIX: {len(E.RESULTS) - len(fails)}/{len(E.RESULTS)} PASS ==",
          flush=True)
    for n, _, d in fails:
        print(f"   FAILED: {n} :: {d}", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
