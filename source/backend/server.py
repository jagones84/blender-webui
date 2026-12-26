#!/usr/bin/env python3
"""Blender Web UI v2 - generic web frontend for the real Blender on this host.

Stdlib-only HTTP server. It drives the installed Blender binary headless
(bpy) on a working scene (data/current.blend): every action runs
`blender -b current.blend --python blender_op.py -- job.json result.json`,
which mutates + saves the scene, re-exports the glTF viewport model and
returns the object list. Renders run in Cycles on the GPU (OptiX) or Eevee.

Undo/redo: before every mutating action the server snapshots
data/current.blend into data/history/; undo/redo swap those
snapshots back in and re-export the viewport model. Real undo for the
actions this UI performs (Blender's own edit-mode undo stack is not
reachable headless).

Env: BLENDER_BIN, WEBUI_PORT (default 8082), WEBUI_ROOT (repo root).
"""
import base64
import hashlib
import json
import os
import shutil
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

ROOT = os.environ.get("WEBUI_ROOT", os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
def _find_blender():
    """BLENDER_BIN wins; then PATH; then the usual install locations
    (~/opt/blender*/ on Linux, Program Files on Windows), newest first.
    Falls back to the bare name so the first Blender call fails with a
    clear 'not found' instead of a stale machine-specific path."""
    env = os.environ.get("BLENDER_BIN")
    if env:
        return env
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    candidates = []
    if os.name == "nt":
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(var, "")
            root = os.path.join(base, "Blender Foundation") if base else ""
            if root and os.path.isdir(root):
                for entry in sorted(os.listdir(root), reverse=True):
                    exe = os.path.join(root, entry, "blender.exe")
                    if os.path.isfile(exe):
                        candidates.append(exe)
    else:
        opt = os.path.expanduser("~/opt")
        if os.path.isdir(opt):
            for entry in sorted(os.listdir(opt), reverse=True):
                exe = os.path.join(opt, entry, "blender")
                if entry.startswith("blender") and os.path.isfile(exe):
                    candidates.append(exe)
    return candidates[0] if candidates else "blender"


BLENDER = _find_blender()
PORT = int(os.environ.get("WEBUI_PORT", "8082"))
FRONTEND = os.path.join(ROOT, "source", "frontend")
EXAMPLES = os.path.join(ROOT, "examples")
DATA = os.path.join(ROOT, "data")
OUTPUTS = os.path.join(ROOT, "outputs")
USER_SCENES = os.path.join(DATA, "scenes")
UPLOADS = os.path.join(DATA, "uploads")
PHOTO_JOBS = os.path.join(DATA, "photo_jobs")
PHOTO_EXTS = (".jpg", ".jpeg", ".png", ".webp")
PHOTO_MAX_BYTES = 25 * 1024 * 1024
CURRENT = os.path.join(DATA, "current.blend")
# Which scene the working scene came from (fix 2026-12-17): the UI scene
# selector must show the scene REALLY loaded, but the working file is
# always data/current.blend, so the origin scene id is persisted here on
# every open_scene/upload and exposed as "current_scene" in /api/state.
CURRENT_SCENE_PATH = os.path.join(DATA, "current_scene.txt")


def read_current_scene():
    try:
        with open(CURRENT_SCENE_PATH) as f:
            return f.read().strip() or None
    except OSError:
        return None


def write_current_scene(rel):
    try:
        with open(CURRENT_SCENE_PATH, "w") as f:
            f.write(rel or "")
    except OSError:
        pass


# Recently used scenes, newest first (File > Open Recent). Runtime data,
# persisted next to the working scene; the list is what the server really
# opened, never a guess.
RECENT_PATH = os.path.join(DATA, "recent.json")
RECENT_MAX = 8


def read_recent():
    try:
        with open(RECENT_PATH) as f:
            data = json.load(f)
        return [r for r in data.get("recent", []) if isinstance(r, str)]
    except (OSError, ValueError):
        return []


def push_recent(rel):
    """Record a scene as recently opened (newest first, deduplicated)."""
    if not rel:
        return
    lst = [r for r in read_recent() if r != rel]
    lst.insert(0, rel)
    try:
        with open(RECENT_PATH, "w") as f:
            json.dump({"recent": lst[:RECENT_MAX]}, f)
    except OSError:
        pass


def next_incremental_name():
    """Blender's Save Incremental name: <current scene stem>_NNN.blend with
    the first free number, or scene_NNN.blend for a scene with no origin."""
    cur = read_current_scene() or ""
    stem = os.path.splitext(os.path.basename(cur))[0] or "scene"
    n = 1
    while True:
        name = "%s_%03d.blend" % (stem, n)
        if not os.path.exists(os.path.join(USER_SCENES, name)):
            return name
        n += 1

OP_SCRIPT = os.path.join(ROOT, "source", "backend", "blender_op.py")
DEFAULT_SCENE = os.path.join(EXAMPLES, "osprey.blend")
HISTORY_DIR = os.path.join(DATA, "history")
HISTORY_INDEX = os.path.join(HISTORY_DIR, "index.json")
HISTORY_MAX = 40
LOCK = threading.Lock()
# Last known scene state (the "state" dict every blender_op result carries).
# Read-only endpoints serve this cache instead of queueing behind LOCK while
# a long bpy job (render/export) runs: bpy jobs stay strictly serialized
# (they share job.json/result.json/current.blend), but reads must not freeze.
STATE_CACHE = {"state": None, "at": 0.0}

MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
        ".png": "image/png", ".jpg": "image/jpeg", ".glb": "model/gltf-binary",
        ".webmanifest": "application/manifest+json", ".json": "application/json",
        ".blend": "application/octet-stream", ".svg": "image/svg+xml"}

def build_id():
    """Short content hash of the page this server serves. Injected into the
    HTML as __BUILD_ID__ and returned by /api/build, so a client running an
    older copy of the page can detect it and force-reload itself."""
    try:
        with open(os.path.join(FRONTEND, "index.html"), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:10]
    except OSError:
        return "unknown"


MUTATING_OPS = {
    "add_primitive", "transform", "rename", "duplicate", "delete",
    "apply_transform", "clear_transform", "shade", "origin_to_geometry",
    "set_color", "set_material", "add_modifier", "apply_modifier",
    "remove_modifier", "set_visibility", "isolate", "show_all",
    "set_world", "set_render_settings", "import_file", "open_scene",
    "new_scene", "batch_rename",
}
PASSTHROUGH_OPS = MUTATING_OPS | {
    "state", "select", "select_all", "render", "snapshot",
    # Render ▸ Render Animation (Ctrl-F12) and Render ▸ Render Audio:
    # real bpy jobs like Render Image, but longer (a frame sequence).
    "render_animation", "render_audio",
}


# ------------------------------------------------------------- history ------

class History:
    def __init__(self):
        os.makedirs(HISTORY_DIR, exist_ok=True)
        self.undo = []
        self.redo = []
        self.counter = 0
        if os.path.exists(HISTORY_INDEX):
            try:
                with open(HISTORY_INDEX) as f:
                    d = json.load(f)
                self.undo = [n for n in d.get("undo", [])
                             if os.path.exists(os.path.join(HISTORY_DIR, n))]
                self.redo = [n for n in d.get("redo", [])
                             if os.path.exists(os.path.join(HISTORY_DIR, n))]
                self.counter = int(d.get("counter", 0))
            except Exception:
                pass

    def _save_index(self):
        with open(HISTORY_INDEX, "w") as f:
            json.dump({"undo": self.undo, "redo": self.redo,
                       "counter": self.counter}, f)

    def _snap(self):
        self.counter += 1
        name = "snap_%06d.blend" % self.counter
        shutil.copyfile(CURRENT, os.path.join(HISTORY_DIR, name))
        return name

    def _trim(self):
        while len(self.undo) > HISTORY_MAX:
            old = self.undo.pop(0)
            try:
                os.remove(os.path.join(HISTORY_DIR, old))
            except OSError:
                pass

    def counts(self):
        return {"undo": len(self.undo), "redo": len(self.redo)}

    def snapshots(self, limit=10):
        """The recent history snapshots with their timestamps, newest
        first: File ▸ Recover… lists these and can restore any of them."""
        out = []
        for n in reversed(self.undo[-limit:]):
            p = os.path.join(HISTORY_DIR, n)
            try:
                out.append({"name": n, "mtime": os.path.getmtime(p)})
            except OSError:
                pass
        return out

    def restore(self, name):
        """File ▸ Recover…: reload a specific history snapshot. The current
        state is pushed onto undo first, so a recovery stays undoable."""
        path = os.path.join(HISTORY_DIR, os.path.basename(name or ""))
        if not (name and os.path.isfile(path)):
            return False
        self.undo.append(self._snap())
        self._trim()
        shutil.copyfile(path, CURRENT)
        self._save_index()
        return True

    def push_before_mutation(self):
        if not os.path.exists(CURRENT):
            return
        self.undo.append(self._snap())
        self._trim()
        for n in self.redo:
            try:
                os.remove(os.path.join(HISTORY_DIR, n))
            except OSError:
                pass
        self.redo = []
        self._save_index()

    def undo_once(self):
        if not self.undo:
            return False
        self.redo.append(self._snap())
        name = self.undo.pop()
        shutil.copyfile(os.path.join(HISTORY_DIR, name), CURRENT)
        try:
            os.remove(os.path.join(HISTORY_DIR, name))
        except OSError:
            pass
        self._save_index()
        return True

    def redo_once(self):
        if not self.redo:
            return False
        self.undo.append(self._snap())
        self._trim()
        name = self.redo.pop()
        shutil.copyfile(os.path.join(HISTORY_DIR, name), CURRENT)
        try:
            os.remove(os.path.join(HISTORY_DIR, name))
        except OSError:
            pass
        self._save_index()
        return True


HISTORY = None  # set in main()


def _photo_job_read(jdir):
    sp = os.path.join(jdir, "status.json")
    if not os.path.isfile(sp):
        return None
    try:
        with open(sp) as f:
            job = json.load(f)
    except (ValueError, OSError):
        return None
    job["id"] = os.path.basename(jdir)
    return job


def list_photo_jobs():
    """All photo->model jobs, newest first. Queue only: the actual
    photo analysis / bpy modelling is done out-of-band by Muse, which
    flips status.json to done and fills in the scene name."""
    jobs = []
    if os.path.isdir(PHOTO_JOBS):
        for name in os.listdir(PHOTO_JOBS):
            job = _photo_job_read(os.path.join(PHOTO_JOBS, name))
            if job:
                jobs.append(job)
    jobs.sort(key=lambda j: j.get("created_at", ""), reverse=True)
    return jobs


def stop_worker_if_current(jid):
    """Stop the photo->model worker when the operator deletes the job it is
    generating right now.

    Removing the job folder alone left the worker (and the GPU) running to
    completion: the worker only reads the queue, never the deletion. The
    worker publishes the job it is on and its pid in photo_jobs/.current; if
    that job is this one, SIGTERM it. systemd (Restart=always) brings the
    worker back and it does NOT re-pick a deleted job. A delete of any OTHER
    (queued or finished) job never touches the worker.
    """
    try:
        with open(os.path.join(PHOTO_JOBS, ".current")) as f:
            cur = json.load(f)
    except (ValueError, OSError):
        return
    if not isinstance(cur, dict) or cur.get("job") != jid:
        return
    try:
        pid = int(cur.get("pid") or 0)
    except (TypeError, ValueError):
        return
    if pid > 0:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def create_photo_job(name, filename, data):
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in PHOTO_EXTS:
        return None, "unsupported photo type %s" % (ext or "?")
    if len(data) > PHOTO_MAX_BYTES:
        return None, "photo too large (%d bytes)" % len(data)
    if not data:
        return None, "empty photo"
    jid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    jdir = os.path.join(PHOTO_JOBS, jid)
    os.makedirs(jdir, exist_ok=True)
    photo_name = "photo" + ext
    with open(os.path.join(jdir, photo_name), "wb") as f:
        f.write(data)
    job = {"id": jid, "name": (name or "").strip() or jid,
           "status": "pending", "engine": "trellis2",
           "created_at": datetime.now(timezone.utc).isoformat(),
           "photo": photo_name, "photos": [photo_name], "photo_count": 1,
           "scene": None}
    with open(os.path.join(jdir, "status.json"), "w") as f:
        json.dump(job, f, indent=1)
    return job, None


def create_photo_job_multi(name, photos):
    """Multi-photo job: photos = [(filename, bytes), ...] already decoded.

    The first photo keeps the canonical photo<ext> name (per-job photo
    endpoint + UI preview); the rest are photo_2<ext>, photo_3<ext>, ...
    The TRELLIS.2 worker (blender-webui-trellis.service) scores the views and
    fuses the two most complementary ones into ONE model by per-view velocity
    blending (trellis_multiview.py); it writes the chosen pair into
    view_assignments so the UI can say which photos were used."""
    if not photos:
        return None, "no photos"
    if len(photos) > 8:
        return None, "too many photos (%d > 8)" % len(photos)
    for filename, data in photos:
        ext = os.path.splitext(filename or "")[1].lower()
        if ext not in PHOTO_EXTS:
            return None, "unsupported photo type %s" % (ext or "?")
        if len(data) > PHOTO_MAX_BYTES:
            return None, "photo too large (%d bytes)" % len(data)
        if not data:
            return None, "empty photo"
    jid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    jdir = os.path.join(PHOTO_JOBS, jid)
    os.makedirs(jdir, exist_ok=True)
    names = []
    for i, (filename, data) in enumerate(photos):
        ext = os.path.splitext(filename or "")[1].lower()
        pname = "photo" + ext if i == 0 else "photo_%d%s" % (i + 1, ext)
        with open(os.path.join(jdir, pname), "wb") as f:
            f.write(data)
        names.append(pname)
    job = {"id": jid, "name": (name or "").strip() or jid,
           "status": "pending", "engine": "trellis2",
           "created_at": datetime.now(timezone.utc).isoformat(),
           "photo": names[0], "photos": names,
           "photo_count": len(names), "scene": None}
    with open(os.path.join(jdir, "status.json"), "w") as f:
        json.dump(job, f, indent=1)
    return job, None


def ensure_runtime():
    for d in (DATA, OUTPUTS, HISTORY_DIR, USER_SCENES, UPLOADS, EXAMPLES, PHOTO_JOBS):
        os.makedirs(d, exist_ok=True)
    if not os.path.exists(CURRENT) and os.path.exists(DEFAULT_SCENE):
        shutil.copyfile(DEFAULT_SCENE, CURRENT)
        # Record the seeded origin: on a fresh install the working scene IS
        # the example scene, so the UI selector must show it instead of
        # "Nuova scena" and File ▸ Apri scena must have something to open
        # (bug found by the 2026-12-18 live menu probe on a fresh instance).
        write_current_scene(os.path.relpath(DEFAULT_SCENE, EXAMPLES))


def run_blender(op, params=None, timeout=180):
    """Run one bpy job on the working scene; return parsed result dict."""
    job = {"op": op, "params": params or {}, "outputs_dir": OUTPUTS}
    job_path = os.path.join(DATA, "job.json")
    res_path = os.path.join(DATA, "result.json")
    with open(job_path, "w") as f:
        json.dump(job, f)
    if os.path.exists(res_path):
        os.remove(res_path)
    cmd = [BLENDER, "-b", CURRENT, "--python", OP_SCRIPT, "--", job_path, res_path]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    log_tail = (proc.stdout + proc.stderr)[-3000:]
    with open(os.path.join(OUTPUTS, "last_blender.log"), "w") as f:
        f.write(proc.stdout + proc.stderr)
    if not os.path.exists(res_path):
        return {"ok": False, "op": op, "error": "blender produced no result", "log": log_tail}
    with open(res_path) as f:
        result = json.load(f)
    result["log_tail"] = log_tail
    if result.get("ok") and isinstance(result.get("state"), dict):
        v = glb_version()
        if v:
            result["state"]["glb_version"] = v
        STATE_CACHE["state"] = result["state"]
        STATE_CACHE["at"] = time.time()
    return result


def glb_version():
    """Content version (sha256 prefix) of the current viewport GLB.

    The frontend loads /files/current.glb?v=<glb_version>: the file has
    one shared fixed path for every scene, so without a content version
    a browser/service-worker cache could keep showing the PREVIOUS
    scene's model after a scene change (bug 2026-12-17). The version
    changes exactly when the exported model changes."""
    p = os.path.join(OUTPUTS, "current.glb")
    try:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:12]
    except OSError:
        return None


SCENE_EXTS = (".blend", ".glb", ".gltf", ".obj", ".stl")


def list_scenes():
    """Example scenes (examples/, tracked) as bare names; user scenes saved
    at runtime (data/scenes/, gitignored) prefixed with 'user/'."""
    out = []
    for base in (EXAMPLES, USER_SCENES):
        for root, _dirs, files in os.walk(base):
            for fn in sorted(files):
                if fn.lower().endswith(SCENE_EXTS):
                    rel = os.path.relpath(os.path.join(root, fn), base)
                    out.append(rel if base == EXAMPLES else "user/" + rel)
    return sorted(out)


def resolve_scene(rel):
    """Resolve a name from list_scenes() to an absolute path, or None."""
    if rel.startswith("user/"):
        base, sub = USER_SCENES, rel[len("user/"):]
    else:
        base, sub = EXAMPLES, rel
    full = os.path.normpath(os.path.join(base, sub))
    if not full.startswith(base) or not os.path.isfile(full):
        return None
    return full


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def send_bytes(self, data, ctype, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_json(self, obj, status=200):
        self.send_bytes(json.dumps(obj).encode(), "application/json", status)

    def serve_index(self):
        p = os.path.join(FRONTEND, "index.html")
        if not os.path.isfile(p):
            self.send_json({"ok": False, "error": "not found: %s" % p}, 404)
            return
        with open(p, "rb") as f:
            data = f.read().replace(b"__BUILD_ID__", build_id().encode())
        self.send_bytes(data, MIME[".html"])

    def serve_file(self, path):
        if not os.path.isfile(path):
            self.send_json({"ok": False, "error": "not found: %s" % path}, 404)
            return
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as f:
            self.send_bytes(f.read(), MIME.get(ext, "application/octet-stream"))

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        if path == "/favicon.ico":
            self.serve_file(os.path.join(FRONTEND, "icon-192.png"))
        elif path == "/sw.js":
            # served at root so the worker's scope is "/" (a worker under
            # /static/ could only control /static/); send_bytes already
            # sets Cache-Control: no-store, so updates are picked up at once
            self.serve_file(os.path.join(FRONTEND, "sw.js"))
        elif path == "/" or path == "/index.html":
            self.serve_index()
        elif path == "/api/build":
            self.send_json({"ok": True, "build": build_id()})
        elif path == "/api/state":
            # Never queue behind a long bpy job when a cached state exists:
            # answer at once with the last known state, flagged stale.
            if LOCK.acquire(blocking=False):
                try:
                    r = run_blender("state")
                finally:
                    LOCK.release()
            elif STATE_CACHE["state"] is not None:
                r = {"ok": True, "op": "state", "state": STATE_CACHE["state"],
                     "stale": True, "busy": True}
            else:
                with LOCK:
                    r = run_blender("state")
            r["history"] = HISTORY.counts()
            r["current_scene"] = read_current_scene()
            if isinstance(r.get("state"), dict):
                v = glb_version()
                if v:
                    r["state"] = dict(r["state"], glb_version=v)
            self.send_json(r)
        elif path == "/api/history":
            self.send_json({"ok": True, "history": HISTORY.counts(),
                            "undo_list": HISTORY.undo[-10:],
                            "snapshots": HISTORY.snapshots()})
        elif path == "/api/scenes":
            self.send_json({"ok": True, "scenes": list_scenes()})
        elif path == "/api/recent":
            self.send_json({"ok": True, "recent": read_recent()})
        elif path == "/api/photo_jobs":
            self.send_json({"ok": True, "jobs": list_photo_jobs()})
        elif path.startswith("/api/photo_jobs/"):
            parts = path.strip("/").split("/")
            jid = parts[2] if len(parts) > 2 else ""
            job = _photo_job_read(os.path.join(PHOTO_JOBS, jid)) if jid else None
            if job and len(parts) >= 4 and parts[3] in ("render", "photo"):
                # Serve THIS job's own files. The only other render image
                # in the app is the shared /files/render.png (the live
                # scene's last render): it showed the turbofan render for
                # every photo job, whatever photo was uploaded (bug
                # 2026-12-17). Each job now exposes its own render/photo.
                fname = "render.png" if parts[3] == "render" else job.get("photo", "")
                fp = os.path.join(PHOTO_JOBS, jid, os.path.basename(fname or ""))
                if fname and os.path.isfile(fp):
                    self.serve_file(fp)
                else:
                    self.send_json({"ok": False, "error": "file not found"}, 404)
            elif job and parts[3:4] == ["sheet"]:
                # M5 preprocessing: the before/after sheet of the whole set
                # (<job>/preprocessed/sheet.png), so the operator can SEE what
                # the stage did. basename() keeps the path inside the job.
                fp = os.path.join(PHOTO_JOBS, jid, "preprocessed", "sheet.png")
                if os.path.isfile(fp):
                    self.serve_file(fp)
                else:
                    self.send_json({"ok": False, "error": "no prep sheet"}, 404)
            elif job and parts[3:4] == ["prep"] and len(parts) >= 5:
                fp = os.path.join(PHOTO_JOBS, jid, "preprocessed",
                                  os.path.basename(parts[4]))
                if os.path.isfile(fp):
                    self.serve_file(fp)
                else:
                    self.send_json({"ok": False, "error": "file not found"}, 404)
            elif job and parts[3:4] == ["src"] and len(parts) >= 5:
                # M5: the SOURCE photo of the job by name, so the UI can show
                # a thumbnail per uploaded photo (only the first was reachable
                # through /photo). basename() keeps the path inside the job.
                fp = os.path.join(PHOTO_JOBS, jid, os.path.basename(parts[4]))
                if os.path.isfile(fp):
                    self.serve_file(fp)
                else:
                    self.send_json({"ok": False, "error": "file not found"}, 404)
            elif job:
                self.send_json({"ok": True, "job": job})
            else:
                self.send_json({"ok": False, "error": "job not found"}, 404)
        elif path == "/api/log":
            logp = os.path.join(OUTPUTS, "last_blender.log")
            txt = ""
            if os.path.exists(logp):
                with open(logp) as f:
                    txt = f.read()[-4000:]
            self.send_bytes(txt.encode(), "text/plain; charset=utf-8")
        elif path == "/api/anim":
            # Render ▸ View Animation: the last really rendered PNG
            # sequence (written by the render_animation job) + its fps.
            # No sequence yet is NOT an error: answer 200 with an empty
            # list (a 404 here logged a console error on every fresh load).
            ap = os.path.join(OUTPUTS, "anim", "info.json")
            if os.path.isfile(ap):
                with open(ap, "rb") as f:
                    self.send_bytes(f.read(), "application/json")
            else:
                self.send_json({"ok": True, "count": 0, "frames": [],
                                "fps": 24, "rendered": False})
        elif path.startswith("/files/"):
            name = os.path.basename(path)
            allowed = {"current.glb": "current.glb", "render.png": "render.png",
                       "snapshot.png": "snapshot.png",
                       "current.blend": "current.blend",
                       "scene_audio.wav": "scene_audio.wav"}
            frame_ok = (path.startswith("/files/anim/")
                        and name.startswith("frame_") and name.endswith(".png")
                        and name[6:-4].isdigit())
            if name in allowed:
                if name == "current.blend":
                    if os.path.isfile(CURRENT):
                        with open(CURRENT, "rb") as f:
                            self.send_bytes(f.read(), "application/octet-stream", filename="scene.blend")
                    else:
                        self.send_json({"ok": False, "error": "no scene"}, 404)
                else:
                    self.serve_file(os.path.join(OUTPUTS, allowed[name]))
            elif frame_ok:
                self.serve_file(os.path.join(OUTPUTS, "anim", name))
            else:
                self.send_json({"ok": False, "error": "forbidden"}, 403)
        elif path.startswith("/static/"):
            rel = path[len("/static/"):]
            full = os.path.normpath(os.path.join(FRONTEND, rel))
            if full.startswith(FRONTEND):
                self.serve_file(full)
            else:
                self.send_json({"ok": False, "error": "forbidden"}, 403)
        else:
            self.send_json({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        if path == "/api/upload":
            qs = parse_qs(u.query)
            name = os.path.basename(qs.get("name", ["upload.bin"])[0])
            ext = os.path.splitext(name)[1].lower()
            if ext not in (".blend", ".glb", ".gltf", ".obj", ".stl"):
                self.send_json({"ok": False, "error": "unsupported file type %s" % ext}, 400)
                return
            dest_dir = UPLOADS
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, name)
            with open(dest, "wb") as f:
                f.write(body)
            with LOCK:
                HISTORY.push_before_mutation()
                if ext == ".blend":
                    r = run_blender("open_scene", {"path": dest})
                else:
                    r = run_blender("import_file", {"path": dest})
            r["uploaded"] = name
            if r.get("ok"):
                write_current_scene(name)
            r["history"] = HISTORY.counts()
            self.send_json(r, 200 if r.get("ok") else 500)
            return
        if path == "/api/photo_jobs":
            try:
                payload = json.loads(body or b"{}")
            except ValueError:
                self.send_json({"ok": False, "error": "bad json"}, 400)
                return
            def _decode(raw):
                if "," in raw and raw.lstrip().startswith("data:"):
                    raw = raw.split(",", 1)[1]
                return base64.b64decode(raw, validate=True)
            photos_payload = payload.get("photos")
            if isinstance(photos_payload, list) and photos_payload:
                try:
                    photos = [(p.get("filename", "photo.jpg"),
                               _decode(p.get("data_base64", "")))
                              for p in photos_payload]
                except Exception:
                    self.send_json({"ok": False, "error": "bad base64"}, 400)
                    return
                job, err = create_photo_job_multi(payload.get("name", ""),
                                                  photos)
            else:
                try:
                    data = _decode(payload.get("data_base64", ""))
                except Exception:
                    self.send_json({"ok": False, "error": "bad base64"}, 400)
                    return
                job, err = create_photo_job(payload.get("name", ""),
                                            payload.get("filename", "photo.jpg"),
                                            data)
            if err:
                self.send_json({"ok": False, "error": err}, 400)
                return
            self.send_json({"ok": True, "job": job}, 201)
            return
        if path != "/api/action":
            self.send_json({"ok": False, "error": "not found"}, 404)
            return
        try:
            job = json.loads(body or b"{}")
        except ValueError:
            self.send_json({"ok": False, "error": "bad json"}, 400)
            return
        op = job.get("op")
        params = job.get("params", {})
        with LOCK:
            try:
                if op in ("undo", "redo", "undo_to"):
                    steps = 1
                    if op == "undo_to":
                        try:
                            steps = max(1, int(params.get("steps", 1)))
                        except (TypeError, ValueError):
                            steps = 1
                    done = 0
                    fn = HISTORY.undo_once if op in ("undo", "undo_to") else HISTORY.redo_once
                    while done < steps and fn():
                        done += 1
                    if not done:
                        self.send_json({"ok": False, "error": "nothing to undo",
                                        "history": HISTORY.counts()}, 400)
                        return
                    r = run_blender("export")
                    r["op"] = op
                    r["steps"] = done
                    r["history"] = HISTORY.counts()
                    self.send_json(r, 200 if r.get("ok") else 500)
                    return
                if op == "restore_snapshot":
                    # File ▸ Recupera…: reload a chosen history snapshot.
                    name = params.get("name", "")
                    if not HISTORY.restore(name):
                        self.send_json({"ok": False, "error": "snapshot not found",
                                        "history": HISTORY.counts()}, 404)
                        return
                    r = run_blender("export")
                    r["op"] = op
                    r["restored"] = name
                    r["history"] = HISTORY.counts()
                    self.send_json(r, 200 if r.get("ok") else 500)
                    return
                if op == "clear_recent":
                    try:
                        os.remove(RECENT_PATH)
                    except OSError:
                        pass
                    self.send_json({"ok": True, "op": op, "recent": []})
                    return
                if op == "open_scene":
                    rel = params.get("scene", "")
                    full = resolve_scene(rel)
                    if not full:
                        self.send_json({"ok": False, "error": "scene not found"}, 404)
                        return
                    HISTORY.push_before_mutation()
                    if full.lower().endswith(".blend"):
                        r = run_blender("open_scene", {"path": full})
                    else:
                        if os.path.exists(DEFAULT_SCENE):
                            shutil.copyfile(DEFAULT_SCENE, CURRENT)
                        r = run_blender("import_file", {"path": full})
                    if r.get("ok"):
                        write_current_scene(rel)
                        push_recent(rel)
                elif op == "new_scene":
                    # File > New: startup scene; it has no origin file, so
                    # the scene selector shows "Nuova scena (non salvata)".
                    HISTORY.push_before_mutation()
                    r = run_blender("new_scene", {})
                    if r.get("ok"):
                        write_current_scene(None)
                elif op in ("save_as", "save_incremental"):
                    if op == "save_incremental":
                        name = next_incremental_name()
                    else:
                        name = os.path.basename(params.get("name", "scene.blend"))
                        if not name.endswith(".blend"):
                            name += ".blend"
                    r = run_blender("save_copy", {"path": os.path.join(USER_SCENES, name)})
                    if r.get("ok"):
                        # Save As / Save Incremental switch the working
                        # scene to the new file, like Blender does.
                        rel = "user/" + name
                        write_current_scene(rel)
                        push_recent(rel)
                        r["scene"] = rel
                elif op == "save_copy":
                    name = os.path.basename(params.get("name", "scene_copy.blend"))
                    if not name.endswith(".blend"):
                        name += ".blend"
                    r = run_blender("save_copy", {"path": os.path.join(USER_SCENES, name)})
                elif op == "save":
                    # Explicit save of the working scene (not a mutation:
                    # no history snapshot is pushed).
                    r = run_blender("save", {})
                elif op in ("render", "snapshot", "render_animation",
                            "render_audio"):
                    # A frame sequence / audio mixdown runs longer than one
                    # still: same worker, longer timeout.
                    r = run_blender(op, params, timeout=3600)
                elif op in PASSTHROUGH_OPS:
                    if op in MUTATING_OPS:
                        HISTORY.push_before_mutation()
                    r = run_blender(op, params)
                else:
                    self.send_json({"ok": False, "error": "unknown op %s" % op}, 400)
                    return
            except subprocess.TimeoutExpired:
                self.send_json({"ok": False, "error": "blender timeout"}, 504)
                return
        r["history"] = HISTORY.counts()
        self.send_json(r, 200 if r.get("ok") else 500)

    def do_DELETE(self):
        # Foto -> Modello: DELETE /api/photo_jobs/<id> drops the job folder and
        # the model/scene it produced, so the operator can clear the queue from
        # the phone (there was no delete route at all before).
        u = urlparse(self.path)
        path = unquote(u.path)
        if path.startswith("/api/photo_jobs/"):
            parts = path.strip("/").split("/")
            jid = parts[2] if len(parts) > 2 else ""
            jdir = os.path.join(PHOTO_JOBS, jid)
            job = _photo_job_read(jdir) if jid else None
            if not job:
                self.send_json({"ok": False, "error": "job not found"}, 404)
                return
            cur = read_current_scene()
            removed = []
            for key in ("scene", "blend"):
                rel = job.get(key)
                full = resolve_scene(rel) if rel else None
                # Never delete the file the live session has open: that would
                # leave the viewport pointing at a missing scene.
                if full and os.path.isfile(full) and rel != cur:
                    try:
                        os.remove(full)
                        removed.append(rel)
                    except OSError:
                        pass
            if os.path.isdir(jdir):
                shutil.rmtree(jdir, ignore_errors=True)
            # Stop the worker if it is generating THIS job: deleting the folder
            # alone left the GPU running to completion (fix 2026-12-25).
            stop_worker_if_current(jid)
            # Drop the deleted scenes from the recent list too: a dead entry
            # would sit in File > Recenti and fail to open.
            if removed:
                keep = [r for r in read_recent() if r not in removed]
                try:
                    with open(RECENT_PATH, "w") as f:
                        json.dump({"recent": keep}, f)
                except OSError:
                    pass
            self.send_json({"ok": True, "id": jid, "removed": removed})
            return
        self.send_json({"ok": False, "error": "not found"}, 404)


def main():
    global HISTORY
    ensure_runtime()
    HISTORY = History()
    if not os.path.exists(os.path.join(OUTPUTS, "current.glb")) and os.path.exists(CURRENT):
        with LOCK:
            run_blender("export")
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print("Blender Web UI v2 backend on 127.0.0.1:%d root=%s" % (PORT, ROOT), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
