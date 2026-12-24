#!/usr/bin/env python3
"""TRELLIS.2 photo->model worker for the Blender Web UI.

Runs under the TRELLIS.2 venv python (systemd user unit
blender-webui-trellis.service). Polls data/photo_jobs for jobs with
engine == "trellis2" and status "pending" — one GPU job at a time,
oldest first. Every job reconstructs from ONE view: the released model is
single-image, and its multi-image conditioning needs a consistent orbit of
the same object, which a phone gallery is not — see _symmetry_score for the
measurement behind that choice. A multi-photo job therefore reconstructs
EACH uploaded view (bounded by WEBUI_TRELLIS_MAX_VIEWS) and keeps the one
whose model comes out most bilaterally symmetric — a pose-free proxy for the
view the model handled best, which is NOT the view with the largest
foreground (that heuristic picked a foreshortened top-down shot and produced
a warped model) — and records every view's score. The chosen view is then
reconstructed at the full detail lever (WEBUI_TRELLIS_PIPELINE_TYPE, default
1536_cascade) with the to_glb remesh off; the released 1024 cascade plus
remesh=True merged thin features (rotor blades, landing gear) that the
cutout preserved. It runs the official
Trellis2ImageTo3DPipeline, exports a PBR GLB, converts it to .blend +
render.png with Blender headless (Cycles OptiX, trellis_render.py), then
flips status.json to done with the scene names: the same contract the
out-of-band Muse flow used (e.g. job 20261217-191209-bf9385). Jobs
without engine == "trellis2" are NOT touched (they belong to the older
out-of-band flow).
"""
import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone

os.environ.setdefault("ATTN_BACKEND", "sdpa")
os.environ.setdefault("SPARSE_ATTN_BACKEND", "sdpa")
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

ROOT = os.environ.get(
    "WEBUI_ROOT",
    os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))))
DATA = os.path.join(ROOT, "data")
PHOTO_JOBS = os.path.join(DATA, "photo_jobs")
USER_SCENES = os.path.join(DATA, "scenes")
BLENDER = os.environ.get(
    "BLENDER_BIN",
    os.path.expanduser(
        "~/opt/blender-5.3.0-linux-arm64-preview-build-1/blender"))
RENDER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "trellis_render.py")
MODEL_ID = "microsoft/TRELLIS.2-4B"
# The trellis2 package is not pip-installed: it runs from its repo
# checkout (official setup.sh only installs deps + extensions).
TRELLIS2_HOME = os.environ.get(
    "TRELLIS2_HOME",
    os.path.expanduser("~/Repositories/third-parties/TRELLIS.2"))
if TRELLIS2_HOME not in sys.path:
    sys.path.insert(0, TRELLIS2_HOME)
POLL_SEC = 5
# A multi-photo job reconstructs each view to pick the best (see
# _symmetry_score). Cost scales linearly with the view count, so cap it.
MAX_VIEWS = int(os.environ.get("WEBUI_TRELLIS_MAX_VIEWS", "6"))
# Detail levers. Measured: the released defaults (1024_cascade + to_glb
# remesh=True, decimation_target=1e6) merge thin features (rotor blades,
# landing gear) even though the cutout keeps them; the 1536 cascade decodes
# ~2x the geometry and remesh disconnects thin parts. A/B on one view: 1024
# cascade -> 7.25M verts / 14.8M faces; 1536 cascade -> 15.4M verts / 30.7M
# faces with visibly correct blades, cockpit and gear.
# The FINAL reconstruction (run_trellis) uses these; view scoring uses
# SCORE_PIPELINE_TYPE so a multi-photo job does not pay the 1536 cost once per
# view (measured 231 s/1024 view vs 989 s/1536 view). See
# .trae/rules/photo-to-3d.md.
PIPELINE_TYPE = os.environ.get("WEBUI_TRELLIS_PIPELINE_TYPE", "1536_cascade")
SCORE_PIPELINE_TYPE = os.environ.get(
    "WEBUI_TRELLIS_SCORE_PIPELINE_TYPE", "1024_cascade")
STEPS = int(os.environ.get("WEBUI_TRELLIS_STEPS", "12"))
REMESH = os.environ.get("WEBUI_TRELLIS_REMESH", "0") == "1"
DECIMATION_TARGET = int(
    os.environ.get("WEBUI_TRELLIS_DECIMATION_TARGET", "1500000"))


def log(msg):
    print("[%s] %s" % (datetime.now().isoformat(timespec="seconds"), msg),
          flush=True)


def _now():
    return datetime.now(timezone.utc).isoformat()


def read_status(jdir):
    sp = os.path.join(jdir, "status.json")
    try:
        with open(sp) as f:
            job = json.load(f)
    except (ValueError, OSError):
        return None
    job["id"] = os.path.basename(jdir)
    return job


def write_status(jdir, job):
    sp = os.path.join(jdir, "status.json")
    tmp = sp + ".tmp"
    with open(tmp, "w") as f:
        json.dump(job, f, indent=1)
    os.replace(tmp, sp)


_PIPELINE = None
_PIPELINE_ERROR = None


# Foreground matting checkpoints in preference order: BRIA RMBG 2.0 first
# (the very checkpoint pipeline.json names as rembg_model), then the other
# rembg alternatives. A host where a checkpoint is not cached, or where it
# returns an empty mask, moves on to the next one instead of failing the job
# or feeding the encoder a background-only cutout.
_CUTOUT_MODELS = ("bria-rmbg", "isnet-general-use", "u2net")
# A real subject covers at least this fraction of the frame. Below it the
# cutout lost the foreground (measured: u2net keeps ~3% of a light subject
# on a light background, bria-rmbg ~22% on the same frame).
_CUTOUT_MIN_FRAC = 0.01
# Stray alpha specks (a bright tabletop highlight, a stray antialiased edge)
# make rembg return several disconnected components. The pipeline crops to
# the alpha bounding box (trellis2 preprocess_image), so one speck far from
# the subject inflates that crop and lands the subject smaller and
# off-centre in the square the model conditions on. Keep every component at
# least this fraction of the largest (drops specks, keeps a genuinely
# separate part such as a detached accessory).
_CUTOUT_KEEP_FRAC = 0.02
_CUTOUT_SESSIONS = {}


def _cutout_session(model):
    global _CUTOUT_SESSIONS
    if model not in _CUTOUT_SESSIONS:
        from rembg import new_session
        _CUTOUT_SESSIONS[model] = new_session(model)
    return _CUTOUT_SESSIONS[model]


def _alpha_fraction(out):
    """Fraction of the frame the cutout marks as foreground."""
    import numpy as np
    alpha = np.asarray(out)[:, :, 3]
    return float((alpha > 0.8 * 255).mean())


def _clean_cutout(out):
    """Zero every alpha component smaller than _CUTOUT_KEEP_FRAC of the
    largest, so the pipeline's bbox crop frames only the subject. A single
    connected subject is returned untouched."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage
    arr = np.array(out)
    mask = arr[:, :, 3] > 200
    labels, n = ndimage.label(mask)
    if n <= 1:
        return out
    sizes = ndimage.sum(mask, labels, range(1, n + 1))
    keep = sizes >= (_CUTOUT_KEEP_FRAC * sizes.max())
    keep_mask = np.where(labels > 0, keep[labels - 1], False)
    arr[:, :, 3] = np.where(keep_mask, arr[:, :, 3], 0)
    return Image.fromarray(arr)


def local_cutout(image):
    """Local foreground cutout -> RGBA with a real alpha channel, which is
    what the pipeline consumes. Walks _CUTOUT_MODELS and returns the first
    model's mask that actually found a subject; if none reaches
    _CUTOUT_MIN_FRAC the best of them is returned, and if no model is usable
    at all it raises (a job that silently reconstructs the raw photo, with
    the background included, would produce a wrong model)."""
    from rembg import remove
    rgb = image.convert("RGB")
    best = None
    errors = []
    for model in _CUTOUT_MODELS:
        try:
            out = remove(rgb, session=_cutout_session(model))
        except Exception as e:  # checkpoint missing / download not allowed
            errors.append("%s: %s" % (model, e))
            continue
        if out.mode != "RGBA":
            out = out.convert("RGBA")
        frac = _alpha_fraction(out)
        if best is None or frac > best[0]:
            best = (frac, out)
        if frac >= _CUTOUT_MIN_FRAC:
            return _clean_cutout(out)
    if best is None:
        raise RuntimeError("no cutout model available (%s)"
                           % "; ".join(errors))
    return _clean_cutout(best[1])


def _use_local_rembg():
    """Make the pipeline use the local cutout instead of the gated model.

    pipeline.json sets rembg_model = BiRefNet(briaai/RMBG-2.0). That repo is
    manually gated: HTTP 403 "you are not in the authorized list" even with a
    valid HF read token, so from_pretrained() (which builds it eagerly, line
    trellis2/pipelines/trellis2_image_to_3d.py:105) dies before any
    generation. This worker always hands the pipeline an RGBA cutout (alpha
    path -> the model is never called), so replacing the class with
    local_cutout() removes the gate without changing what reaches the
    sampler."""
    from trellis2.pipelines import rembg as rembg_mod

    class _LocalRmbg:
        def __init__(self, model_name=None):
            self.model_name = model_name  # kept for traceability only

        def to(self, device):
            return self

        def cuda(self):
            return self

        def cpu(self):
            return self

        def __call__(self, image):
            return local_cutout(image)

    rembg_mod.BiRefNet = _LocalRmbg


def _patch_dinov3_features():
    """Adapt the pipeline's DINOv3 feature extractor to the installed
    transformers API.

    trellis2/modules/image_feature_extractor.py
    (DinoV3FeatureExtractor.extract_features) was written against an older
    transformers where DINOv3ViTModel exposed rope_embeddings() and the
    encoder layers as self.layer. transformers 5.27.1 renamed these to
    rotary_emb() and nested the layers under self.model.model.layer, so the
    extractor died with "'DINOv3ViTModel' object has no attribute
    'rope_embeddings'" during the image-encoding step. Reproduce the original
    math (cls + register + patch tokens through every encoder layer with
    RoPE, then the parameter-free F.layer_norm) using whatever attribute
    names the installed version offers, so the same patch works on both."""
    import torch.nn.functional as F
    from trellis2.modules import image_feature_extractor as ife

    def extract_features(self, image):
        image = image.to(self.model.embeddings.patch_embeddings.weight.dtype)
        hidden_states = self.model.embeddings(image, bool_masked_pos=None)
        rotary = getattr(self.model, "rotary_emb", None) \
            or getattr(self.model, "rope_embeddings")
        position_embeddings = rotary(image)
        layers = getattr(self.model, "layer", None)
        if layers is None:
            layers = self.model.model.layer  # DINOv3ViTModel -> encoder
        for layer_module in layers:
            hidden_states = layer_module(
                hidden_states, position_embeddings=position_embeddings)
        return F.layer_norm(hidden_states, hidden_states.shape[-1:])

    ife.DinoV3FeatureExtractor.extract_features = extract_features


def _init_cuda_context():
    """Create the CUDA primary context BEFORE the CPU pipeline load.

    The worker sets PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True, as the
    upstream TRELLIS.2 example.py does ("can save GPU memory"). On this GB10
    unified-memory host (driver 580.196.07, CUDA 13) PyTorch's
    expandable-segments allocator needs a large free block at primary-context
    creation (cuDevicePrimaryCtxRetain). The first CUDA touch in a job used to
    be get_cond -> image_cond_model.to(), which runs AFTER ~26 GB of model
    weights are resident in RAM and the machine is otherwise busy; the
    reservation then fails and the job dies with "CUDA error: out of memory
    ... cuDevicePrimaryCtxRetain" (job 20261224-101013-28af91). Touching the
    device here, while RAM is still free, creates the same context up front
    and removes the failure. Measured on this host: a fresh process creates
    the context fine even with ~60 GB resident, while a process that already
    holds the pipeline fails; a context created first lets a later ~55 GB CPU
    load and a GPU allocation both succeed."""
    import torch
    if not torch.cuda.is_initialized():
        torch.cuda.init()
    torch.zeros(1, device="cuda")  # force the primary context to materialise
    torch.cuda.empty_cache()


def get_pipeline():
    global _PIPELINE, _PIPELINE_ERROR
    if _PIPELINE is None:
        if _PIPELINE_ERROR is not None:
            # Do not re-run a multi-minute load that already failed
            # (e.g. gated HF weights): fail fast until service restart.
            raise RuntimeError("pipeline load previously failed: %s"
                               % _PIPELINE_ERROR)
        _init_cuda_context()
        from trellis2.pipelines import Trellis2ImageTo3DPipeline
        _use_local_rembg()
        _patch_dinov3_features()
        log("loading pipeline %s ..." % MODEL_ID)
        t0 = time.time()
        try:
            _PIPELINE = Trellis2ImageTo3DPipeline.from_pretrained(MODEL_ID)
            _PIPELINE.cuda()
        except Exception as e:
            _PIPELINE_ERROR = str(e)[:400]
            raise
        log("pipeline loaded in %.1fs" % (time.time() - t0))
    return _PIPELINE


def _export_mesh_glb(mesh, glb_path):
    """Simplify + export one decoded mesh as a PBR GLB, and report the
    pre-decimation mesh size. Uses the configured detail levers: remesh off
    (to_glb default; the official example.py forces remesh=True, which
    disconnects thin features) and WEBUI_TRELLIS_DECIMATION_TARGET."""
    import o_voxel
    mesh.simplify(16777216)  # nvdiffrast limit, as in official example.py
    glb = o_voxel.postprocess.to_glb(
        vertices=mesh.vertices,
        faces=mesh.faces,
        attr_volume=mesh.attrs,
        coords=mesh.coords,
        attr_layout=mesh.layout,
        voxel_size=mesh.voxel_size,
        aabb=[[-0.5, -0.5, -0.5], [0.5, 0.5, 0.5]],
        decimation_target=DECIMATION_TARGET,
        texture_size=4096,
        remesh=REMESH,
        remesh_band=1,
        remesh_project=0,
        verbose=False)
    glb.export(glb_path, extension_webp=True)
    return {"vertices": int(mesh.vertices.shape[0]),
            "faces": int(mesh.faces.shape[0])}


def _run_pipeline(image, pipeline_type):
    """Decode one mesh from one already-cut-out image (RGBA) with the given
    pipeline_type and the configured sampler steps; the pipeline frames the
    image itself (preprocess_image) inside run()."""
    pipeline = get_pipeline()
    params = {"steps": STEPS}
    return pipeline.run(
        image,
        pipeline_type=pipeline_type,
        sparse_structure_sampler_params=params,
        shape_slat_sampler_params=params)[0]


def run_trellis(image, glb_path):
    """Reconstruct one model from one already-cut-out image (RGBA) at the
    full detail lever, and export it."""
    return _export_mesh_glb(_run_pipeline(image, PIPELINE_TYPE), glb_path)


def _load_cutout(photo_path):
    """The uploaded photo as an RGBA cutout (foreground only)."""
    from PIL import Image
    image = Image.open(photo_path)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGB")
    return local_cutout(image)


def _recon_mesh(image):
    """Decode one mesh from one already-cut-out image (RGBA) at the cheaper
    view-scoring resolution; no export, so a multi-view job can score each
    candidate before keeping one."""
    return _run_pipeline(image, SCORE_PIPELINE_TYPE)


def _symmetry_score(vertices):
    """Bilateral-symmetry score of a decoded mesh, pose-free: the mean chamfer
    distance between the PCA-aligned surface points and their mirror across
    the best of the three principal axes (lower = more symmetric), plus the
    spike ratio max-radius / 99.5th-percentile radius (a shard indicator).

    Why this picks the view. TRELLIS.2's released inference is single-image,
    and its multi-image conditioning is a training capability that feeds 1..4
    frames of ONE rendered orbit (datasets/components.py
    MultiImageConditionedMixin samples its views from a single
    transforms.json). A phone gallery is not that orbit, and fusing it is
    worse than not fusing: measured on a 5-view phone set of the same object,
    concatenating the views made the sampler emit one ghost copy of the
    subject per view (several rotors on a single-rotor aircraft), while any
    one view alone gave a coherent model. So the job keeps ONE view — but the
    choice cannot be "most foreground": that heuristic picked a foreshortened
    top-down shot and produced a warped model. A single-image model must
    invent the unseen face, so the view whose model comes out most bilaterally
    symmetric is the one it guessed most consistently: measured on the same
    phone set, this score ranked the reference views 0.0096 (rear) / 0.0234
    (front) against 0.027-0.036 for the foreshortened and rotor-occluded ones,
    matching the visual ranking."""
    import numpy as np
    from scipy.spatial import cKDTree
    v = vertices
    if hasattr(v, "detach"):
        v = v.detach().float().cpu().numpy()
    v = np.asarray(v, dtype=np.float64)
    if v.shape[0] > 200000:
        rng = np.random.default_rng(0)
        v = v[rng.choice(v.shape[0], 200000, replace=False)]
    c = v.mean(axis=0)
    X = v - c
    cov = X.T @ X / len(X)
    _, axes = np.linalg.eigh(cov)
    P = X @ axes[:, ::-1]  # principal axes first
    lo = np.percentile(P, 0.5, axis=0)
    hi = np.percentile(P, 99.5, axis=0)
    diag = float(np.linalg.norm(hi - lo)) or 1.0
    P = P / diag
    tree = cKDTree(P)
    best = 2.0
    for ax in range(3):
        q = P.copy()
        q[:, ax] *= -1.0
        d, _ = tree.query(q, k=1)
        best = min(best, float(d.mean()))
    r = np.linalg.norm(P, axis=1)
    spike = float(r.max() / (np.percentile(r, 99.5) + 1e-9))
    return best, spike


def _free_gpu():
    """Release a scored candidate mesh before decoding the next one."""
    import gc
    import torch
    gc.collect()
    torch.cuda.empty_cache()


def run_blender(glb_path, blend_path, render_path):
    import subprocess
    cmd = [BLENDER, "-b", "--python", RENDER_PY, "--",
           glb_path, blend_path, render_path]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not os.path.isfile(blend_path) \
            or not os.path.isfile(render_path):
        raise RuntimeError("blender rc=%s: %s" % (
            r.returncode, (r.stdout + r.stderr)[-800:]))


def process_job(jdir):
    job = read_status(jdir)
    if not job:
        return
    jid = job["id"]
    job["status"] = "processing"
    job["started_at"] = _now()
    write_status(jdir, job)
    log("job %s: processing" % jid)
    t0 = time.time()
    try:
        photos = [n for n in (job.get("photos") or [])
                  if n and os.path.isfile(os.path.join(jdir, n))]
        if not photos:
            single = job.get("photo")
            if single and os.path.isfile(os.path.join(jdir, single)):
                photos = [single]
        if not photos:
            raise RuntimeError("no readable photo in job dir")
        stem = "trellis_foto_" + jid
        glb_path = os.path.join(USER_SCENES, stem + ".glb")
        blend_path = os.path.join(USER_SCENES, stem + ".blend")
        render_path = os.path.join(jdir, "render.png")
        selected = photos[0]
        view_scores = None
        if len(photos) >= 2:
            order = photos[:MAX_VIEWS]
            if len(photos) > MAX_VIEWS:
                log("job %s: %d views, scoring first %d "
                    "(WEBUI_TRELLIS_MAX_VIEWS)" % (jid, len(photos), MAX_VIEWS))
            view_scores = []
            best_mesh, best_name, best_sym = None, None, None
            for name in order:
                mesh = _recon_mesh(_load_cutout(os.path.join(jdir, name)))
                sym, spike = _symmetry_score(mesh.vertices)
                view_scores.append([name, round(sym, 5), round(spike, 3)])
                log("job %s: view %s symmetry %.5f spike %.3f"
                    % (jid, name, sym, spike))
                if best_mesh is None or sym < best_sym:
                    del best_mesh  # drop the previous candidate
                    best_mesh, best_name, best_sym = mesh, name, sym
                else:
                    del mesh
                _free_gpu()
            selected = best_name
            log("job %s: %d views scored, using %s (symmetry %.5f)"
                % (jid, len(order), selected, best_sym))
            # The scored candidates were decoded at SCORE_PIPELINE_TYPE;
            # reconstruct only the chosen view at the full detail lever.
            del best_mesh
            _free_gpu()
            info = run_trellis(
                _load_cutout(os.path.join(jdir, selected)), glb_path)
        else:
            info = run_trellis(_load_cutout(os.path.join(jdir, selected)),
                               glb_path)
        run_blender(glb_path, blend_path, render_path)
        job.pop("error", None)
        job.update({
            "status": "done",
            "scene": "user/" + stem + ".glb",
            "blend": "user/" + stem + ".blend",
            "render": "data/photo_jobs/%s/render.png" % jid,
            "source_photo": selected,
            "source_photos": photos,
            "view_scores": view_scores,
            "model": MODEL_ID,
            "mesh": info,
            "elapsed_sec": round(time.time() - t0, 1),
            "finished_at": _now()})
        log("job %s: done in %.1fs (%d photo(s))" % (
            jid, time.time() - t0, len(photos)))
    except Exception as e:
        job.update({
            "status": "failed",
            "error": str(e)[:500],
            "elapsed_sec": round(time.time() - t0, 1),
            "finished_at": _now()})
        log("job %s: FAILED: %s" % (jid, e))
        traceback.print_exc()
    write_status(jdir, job)


def main():
    os.makedirs(PHOTO_JOBS, exist_ok=True)
    os.makedirs(USER_SCENES, exist_ok=True)
    log("worker started, root=%s blender=%s" % (ROOT, BLENDER))
    while True:
        try:
            pending = []
            for name in sorted(os.listdir(PHOTO_JOBS)):
                jdir = os.path.join(PHOTO_JOBS, name)
                if not os.path.isdir(jdir):
                    continue
                job = read_status(jdir)
                if job and job.get("status") == "pending" \
                        and job.get("engine") == "trellis2":
                    pending.append((job.get("created_at", ""), jdir))
            pending.sort()
            if pending:
                process_job(pending[0][1])
                continue
        except Exception:
            traceback.print_exc()
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
