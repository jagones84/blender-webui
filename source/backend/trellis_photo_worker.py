#!/usr/bin/env python3
"""TRELLIS.2 photo->model worker for the Blender Web UI.

Runs under the TRELLIS.2 venv python (systemd user unit
blender-webui-trellis.service). Polls data/photo_jobs for jobs with
engine == "trellis2" and status "pending" — one GPU job at a time,
oldest first.

A multi-photo job first scores each uploaded view (bounded by
WEBUI_TRELLIS_MAX_VIEWS) by decoding it at the cheap scoring lever
(WEBUI_TRELLIS_SCORE_PIPELINE_TYPE, default '512', ~35-65 s/view against
~500 s at the old 1024_cascade) and keeping the candidate it
reproduces most consistently — see _view_quality: a bilateral-symmetry
distance plus a penalty for a flat (near-zero third extent) mesh. That is NOT
the view with the largest foreground (that heuristic picked a foreshortened
top-down shot and produced a warped model), and NOT pure symmetry either: a
near-bird's-eye view decodes to a symmetric slab that wins min-symmetry while
losing the object's whole height (job 20261224-101013-28af91 picked such a
slab).

The SINGLE best view (ranked[0]) is the PRIMARY mode and the default: the best
model of the LEGO helicopter came from ONE photo (the profile), and the fused
multi-view model is the exception that worked, not the rule (operator verdict,
2026-12-25). Fusion is therefore opt-in, never the silent default: the two best
views are fused by per-view velocity blending (trellis_multiview.py) ONLY when
a second, genuinely different view passes the EXISTING gates (flat extent and
pose-free separation, see _select_multiview_views) — and at most TWO views are
fused. Framing is the lever that keeps the blend coherent: the pipeline's own
square crop sits flush on the subject bbox and ghosts the blend, so each view is
cropped to the subject bbox with a margin (WEBUI_TRELLIS_MULTIVIEW_PAD_FRAC)
instead. A genuine per-view blend does not ghost; the OLD flow dumped the whole
gallery into one image conditioning and emitted one ghost copy of the subject
per view.

Every uploaded photo is accounted for in job.view_accounting: USED (primary or
fusion) or DISCARDED with a named reason and the measured value against the
threshold (invariant: photos_sent == used + discarded, always). No silent
discard. The single view runs at the full detail lever
(WEBUI_TRELLIS_PIPELINE_TYPE, default 1536_cascade) with to_glb remesh off; the
released 1024 cascade plus remesh=True merged thin features (rotor blades,
landing gear) that the cutout preserved.

It runs the official Trellis2ImageTo3DPipeline, exports a PBR GLB, converts it
to .blend + render.png with Blender headless (Cycles OptiX, trellis_render.py),
then flips status.json to done with the scene names: the same contract the
out-of-band Muse flow used (e.g. job 20261217-191209-bf9385). Jobs
without engine == "trellis2" are NOT touched (they belong to the older
out-of-band flow).
"""
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timezone

from PIL import Image

os.environ.setdefault("ATTN_BACKEND", "sdpa")
os.environ.setdefault("SPARSE_ATTN_BACKEND", "sdpa")
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

ROOT = os.environ.get(
    "WEBUI_ROOT",
    os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))))
DATA = os.path.join(ROOT, "data")
PHOTO_JOBS = os.path.join(DATA, "photo_jobs")
# Pointer to the job being generated right now ({"job": jid, "pid": pid}):
# the web UI reads it on DELETE to stop THIS run's GPU work instead of letting
# it burn to completion after the operator cancelled it (fix 2026-12-25).
CURRENT_PTR = os.path.join(PHOTO_JOBS, ".current")
USER_SCENES = os.path.join(DATA, "scenes")
BLENDER = os.environ.get(
    "BLENDER_BIN",
    os.path.expanduser(
        "~/opt/blender-5.3.0-linux-arm64-preview-build-1/blender"))
RENDER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "trellis_render.py")
MODEL_ID = os.environ.get("WEBUI_TRELLIS_MODEL_ID", "microsoft/TRELLIS.2-4B")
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
# SCORE_PIPELINE_TYPE so a multi-photo job does not pay the full cost once per
# view. Measured on GB10, one view: '512' 35-65 s, '1024' 152 s, '1024_cascade'
# ~500 s, '1536_cascade' ~989 s. Scoring at '512' is ~10x cheaper than the old
# '1024_cascade' scan and ranks the same views (LEGO helicopter, 5 photos:
# photo.jpg q 0.00421 (ext3 0.375) best, photo_3 0.00841 (ext3 0.553) second —
# the coherent pair — while the near-nadir photo_4/photo_5 decode to flat slabs
# ext3 0.207/0.180 and are penalised). See .trae/rules/photo-to-3d.md.
PIPELINE_TYPE = os.environ.get("WEBUI_TRELLIS_PIPELINE_TYPE", "1536_cascade")
SCORE_PIPELINE_TYPE = os.environ.get(
    "WEBUI_TRELLIS_SCORE_PIPELINE_TYPE", "512")
STEPS = int(os.environ.get("WEBUI_TRELLIS_STEPS", "12"))
# TRELLIS.2 Turbo (Voyager, MIT): distilled SHAPE stages only - 4 steps,
# CFG 1.0. Sparse structure and texture flows stay stock (Voyager card:
# distilling them lost quality). Env-gated: TURBO off = stock behaviour,
# rollback is removing the two env vars from the unit. The multiview
# sampler has no guidance term, so it only follows SHAPE_STEPS.
TURBO = os.environ.get("WEBUI_TRELLIS_TURBO", "0") == "1"
SHAPE_STEPS = 4 if TURBO else STEPS
SHAPE_GUIDANCE = 1.0 if TURBO else None
REMESH = os.environ.get("WEBUI_TRELLIS_REMESH", "0") == "1"
DECIMATION_TARGET = int(
    os.environ.get("WEBUI_TRELLIS_DECIMATION_TARGET", "1500000"))
# View-selection guards. The chosen view is decoded from ONE image, so the
# model must invent the unseen face. A near-bird's-eye photo of the object
# lying flat leaves its height (the third principal extent) under-determined
# and the mesh collapses to a slab that is *extremely* bilaterally symmetric,
# so min-symmetry alone actively preferred it. Measured on job
# 20261224-101013-28af91 (LEGO helicopter, 5 photos): the two top-down views
# decoded to third-extent 0.177 / 0.197 (flattest) with the lowest symmetry
# 0.00272 / 0.00737, and the old rule picked the 0.00272 slab; the clean side
# and front views decoded to 0.376 / 0.546 (real 3D). Selecting on
# symmetry + a penalty for a near-zero third extent picks the side view.
_FLAT_EXTENT_MIN = float(os.environ.get("WEBUI_TRELLIS_FLAT_EXTENT_MIN", "0.30"))
_FLAT_PENALTY = float(os.environ.get("WEBUI_TRELLIS_FLAT_PENALTY", "0.10"))
# Genuine multi-view. A multi-photo job does NOT dump the gallery into one
# image conditioning (that emits one ghost copy of the subject per view).
# Instead it reconstructs the two best-scoring clean views together with
# per-view velocity blending (trellis_multiview.py), the technique
# ComfyUI-Trellis2's MultiView nodes use: every Euler step runs the model once
# per labelled canonical view and blends the per-voxel velocity by how directly
# each voxel faces that view's camera. Framing matters: the pipeline's own
# preprocess_image square-crops *exactly* on the subject alpha bbox, so the
# subject touches every frame edge, and the per-voxel blend then ghosts (job
# 20261224-101013-28af91, measured: tight crop 6.04M verts -> doubled/dropped
# rotor). What makes the blend coherent is a MARGIN: crop to the subject bbox
# expanded by MULTIVIEW_PAD_FRAC on every side and composite on black, so the
# subject is centred but never flush against the edge. Measured on the LEGO
# helicopter with a fixed seed: tight crop -> distorted rotor; pad 0.25 ->
# decent; pad 0.50 -> clean model matching the source (rotor, tail boom,
# canopy, skids). blend_temperature was NOT the cause (2.0 with the tight crop
# still ghosted).
#
# The chosen views are assigned to the canonical slots in the order
# front, right, back, left. What the blend requires is that consecutive
# photos are roughly 90 deg apart and that the assignment is geometrically
# consistent: a global rotation of the assignment only rotates the
# reconstructed object, it does not distort it. _MV_EXTENT_DIFF_MIN is the
# minimum separation (L2 distance of the sorted principal-extent vectors)
# between any two fused views, a pose-free proxy for "a genuinely different
# angle": a near-duplicate angle assigned to an opposite slot is what
# distorts the blend, so it is rejected and the job fuses fewer views (down
# to a single view, declared in the UI). Measured on the LEGO-helicopter set
# (5 photos): 2-view 1024_cascade ~316 s against ~1930 s for the previous
# 5-view scan + single 1536_cascade reconstruction.
USE_MULTIVIEW = os.environ.get("WEBUI_TRELLIS_MULTIVIEW", "1") == "1"
MULTIVIEW_PIPELINE_TYPE = os.environ.get(
    "WEBUI_TRELLIS_MULTIVIEW_PIPELINE_TYPE", "1024_cascade")
MULTIVIEW_BLEND_TEMPERATURE = float(
    os.environ.get("WEBUI_TRELLIS_MULTIVIEW_BLEND_TEMPERATURE", "2.0"))
MULTIVIEW_FRONT_AXIS = os.environ.get(
    "WEBUI_TRELLIS_MULTIVIEW_FRONT_AXIS", "z")
# Per-view framing for the blend (trellis_multiview._prep_conds). Measured:
# the pipeline's own preprocess_image (tight bbox crop) ghosts the blend;
# a margin on the subject bbox keeps it coherent. See the comment above.
MULTIVIEW_PREPROCESS = os.environ.get(
    "WEBUI_TRELLIS_MULTIVIEW_PREPROCESS", "1") == "1"
MULTIVIEW_PAD_FRAC = float(
    os.environ.get("WEBUI_TRELLIS_MULTIVIEW_PAD_FRAC", "0.50"))
# How many views the blend may fuse. Capped at TWO: single view is the primary
# mode and fusion is the opt-in exception (mandate 2026-12-25), so only the best
# pair is ever fused.
MULTIVIEW_MAX_VIEWS = int(
    os.environ.get("WEBUI_TRELLIS_MULTIVIEW_MAX_VIEWS", "2"))
_MV_EXTENT_DIFF_MIN = float(
    os.environ.get("WEBUI_TRELLIS_MV_EXTENT_DIFF_MIN", "0.10"))


def log(msg):
    print("[%s] %s" % (datetime.now().isoformat(timespec="seconds"), msg),
          flush=True)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _rss_gb():
    """Resident set size in GB, for the per-stage memory-discipline log: each
    stage must load only what it needs and unload before the next (see
    .trae/rules/photo-to-3d.md, M5 memory invariant)."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1048576.0
    except OSError:
        pass
    return 0.0


def _pid_rss_gb(pid):
    """Peak RSS (VmHWM) of another process in GB, for the per-stage log."""
    try:
        with open("/proc/%d/status" % pid) as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) / 1048576.0
    except OSError:
        pass
    return 0.0


class JobCancelled(Exception):
    """The operator deleted the job while it was running: stop the GPU work."""


def _mark_current(jid):
    """Publish the job being generated + the worker pid, so the web UI can
    stop this exact run when the operator cancels it."""
    try:
        with open(CURRENT_PTR, "w") as f:
            json.dump({"job": jid, "pid": os.getpid()}, f)
    except OSError:
        pass


def _clear_current():
    try:
        os.remove(CURRENT_PTR)
    except OSError:
        pass


def _check_cancelled(jdir):
    """A deleted job folder means the operator cancelled the generation from
    the web UI: abort instead of burning the GPU to completion. Checked at
    every stage boundary the worker controls (fix 2026-12-25)."""
    if not os.path.isdir(jdir):
        raise JobCancelled(os.path.basename(jdir))


def _run_preprocess_stage(jdir, jid):
    """Run the M5 preprocessing stage in a SUBPROCESS.

    Memory discipline between stages (invariant): the stage loads rembg models
    that onnxruntime does not hand back to the OS even after the Python objects
    are dropped (measured in-process: RSS flat across release()), so it runs in
    its own process and every byte is reclaimed when the child exits. The job
    log shows the worker RSS before/after and the child's own peak, so the drop
    is measurable, not assumed.
    """
    import subprocess
    out = os.path.join(jdir, "preprocessed", "_report.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "trellis_preprocess.py")
    log("job %s: RSS worker before preprocessing %.1f GB" % (jid, _rss_gb()))
    try:
        p = subprocess.Popen([sys.executable, script, "--stage", jdir, out],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True)
        peak = 0.0
        while p.poll() is None:
            peak = max(peak, _pid_rss_gb(p.pid))
            time.sleep(0.5)
        so, se = p.communicate()
        rc = p.returncode
    except Exception as e:
        log("job %s: preprocessing subprocess failed to start: %s" % (jid, e))
        rc, so, se, peak = -1, "", "", 0.0
    log("job %s: preprocessing child peak RSS %.1f GB (reclaimed on exit)"
        % (jid, peak))
    log("job %s: RSS worker after preprocessing %.1f GB" % (jid, _rss_gb()))
    if rc == 0 and os.path.isfile(out):
        with open(out) as f:
            return json.load(f)
    tail = ((so + se).strip().splitlines()[-1:] or ["rc=%d" % rc])[0]
    log("job %s: preprocessing failed: %s" % (jid, tail[:200]))
    return {"enabled": True, "error": tail[:300], "outputs": {}}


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


def scene_stem(job, jid):
    """Scene/blend file stem for a finished job.

    The operator names the model when submitting the photos: that name is the
    scene name (sanitised to a filesystem-safe token). An unnamed job keeps the
    legacy `trellis_foto_<jid>` stem. A name already used by another scene gets
    a `-2`, `-3`, ... suffix so an earlier model is never overwritten.
    """
    raw = (job.get("name") or "").strip()
    if not raw or raw == jid:
        return "trellis_foto_" + jid
    if raw.lower().endswith((".blend", ".glb")):
        raw = raw.rsplit(".", 1)[0]
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._-")[:80]
    if not safe:
        return "trellis_foto_" + jid
    cand, n = safe, 1
    while (os.path.exists(os.path.join(USER_SCENES, cand + ".blend"))
           or os.path.exists(os.path.join(USER_SCENES, cand + ".glb"))):
        n += 1
        cand = "%s-%d" % (safe, n)
    return cand


_PIPELINE = None
_PIPELINE_ERROR = None


# The foreground cutout + the M5 preprocessing stage now live in
# trellis_preprocess.py (one place for the model chain, the specular step and
# the set harmonisation). The worker runs that stage up front (process_job)
# and its single-image path delegates here.
import trellis_preprocess as prep  # noqa: E402


def local_cutout(image):
    """Local foreground cutout -> RGBA (delegates to the preprocessing
    module, which owns the model chain and the speck cleanup)."""
    return prep.cutout_image(image)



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
    disconnects thin features) and WEBUI_TRELLIS_DECIMATION_TARGET.

    The mesh is decimated to DECIMATION_TARGET HERE, before to_glb: the
    old constant (16777216, the nvdiffrast ceiling copied from the
    official example) simplified nothing, so to_glb's whole chain
    (fill_holes x3, BVH, two simplifications, xatlas charts) processed
    the raw decoded mesh — 14.6M faces for the 2027-01-02 Opel photo.
    Measured A/B on that mesh, same machine: stock export 646.0 s,
    decimate-first 164.7 s, same shipped GLB size (both end at the
    configured target anyway). Invariant: never feed to_glb more
    geometry than the configured target."""
    import o_voxel
    mesh.simplify(DECIMATION_TARGET)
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
    structure_params = {"steps": STEPS}
    shape_params = {"steps": SHAPE_STEPS}
    if SHAPE_GUIDANCE is not None:
        shape_params["guidance_strength"] = SHAPE_GUIDANCE
    return pipeline.run(
        image,
        pipeline_type=pipeline_type,
        sparse_structure_sampler_params=structure_params,
        shape_slat_sampler_params=shape_params)[0]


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


def _principal_extents(vertices):
    """Sorted principal-axis extents of a decoded mesh, normalised so the
    largest is 1.0. The third (smallest) value measures the mesh's 3D-ness:
    a healthy reconstruction sits around 0.30-0.55, a flat slab decoded from
    a near-bird's-eye input view collapses to ~0.18 (see the constants)."""
    import numpy as np
    v = vertices
    if hasattr(v, "detach"):
        v = v.detach().float().cpu().numpy()
    v = np.asarray(v, dtype=np.float64)
    if v.shape[0] > 200000:
        rng = np.random.default_rng(0)
        v = v[rng.choice(v.shape[0], 200000, replace=False)]
    X = v - v.mean(axis=0)
    cov = X.T @ X / len(X)
    _, axes = np.linalg.eigh(cov)
    P = X @ axes[:, ::-1]
    ext = np.percentile(P, 99.5, axis=0) - np.percentile(P, 0.5, axis=0)
    ext = np.sort(ext)[::-1]
    return (ext / max(ext[0], 1e-9)).tolist()


def _view_quality(sym, ext):
    """Selection score for a decoded candidate view — lower is better.

    Bilateral-symmetry distance (the metric the worker already used) plus a
    penalty proportional to how far the third principal extent falls below
    _FLAT_EXTENT_MIN. Without the penalty a flat slab wins on symmetry alone,
    which is exactly the failure that produced job 20261224-101013-28af91:
    a top-down photo (_e3 = 0.177, sym 0.00272) beat the clean side view
    (_e3 = 0.376, sym 0.00369) and the rendered model was a warped pancake."""
    flat = max(0.0, _FLAT_EXTENT_MIN - ext[2])
    return sym + _FLAT_PENALTY * flat


def _free_gpu():
    """Release a scored candidate mesh before decoding the next one."""
    import gc
    import torch
    gc.collect()
    torch.cuda.empty_cache()


def _drop_pipeline():
    """Release the cached TRELLIS pipeline before the Blender render
    subprocess. The render is a second GPU consumer launched at the
    job's memory peak; with the pipeline still resident, its Cycles
    CUDA context allocation can fail (job 20270102-113442-869561:
    'Failed to retain CUDA context (Out of memory)' AFTER the model
    was generated and the .blend saved). The next job reloads the
    pipeline; correctness beats the reload cost."""
    global _PIPELINE
    if _PIPELINE is not None:
        del _PIPELINE
        _PIPELINE = None
    _free_gpu()
    log("pipeline dropped before render step; RSS %.1f GB" % _rss_gb())


# Canonical slots the multi-view blend knows, in the order chosen views fill
# them (front/back and right/left are opposite pairs).
_ASSIGN_SLOTS = ("front", "right", "back", "left")


def _select_multiview_views(ranked):
    """Decide the views to fuse, from the quality-ranked scan.

    Single view is the PRIMARY mode: the caller always reconstructs ranked[0]
    on its own. Fusion is opt-in and fires ONLY when a second, genuinely
    different view passes the EXISTING gates — flat extent on the candidate
    (_FLAT_EXTENT_MIN) and pose-free separation from the primary
    (_MV_EXTENT_DIFF_MIN, the same threshold already used for the third+ views).
    At most TWO views are fused. Returns (chosen, rejects): chosen is [primary]
    or [primary, second]; rejects[name] = (measured, reason) for every ranked
    view that is NOT fused, so the caller can build the accounting
    (photos_sent == used + discarded, no silent discard).

    Measured on the LEGO-helicopter set (5 photos): the 2-view blend
    (photo.jpg + photo_3, third extents 0.375 vs 0.553, separation 0.18 >= 0.10)
    is the coherent pair, while the near-nadir photo_4/photo_5 (third extent
    0.207/0.180 < 0.30) are rejected on the flat gate and photo_2 on the
    separation gate (renders in ~/trae-briefs/evidence/photo3d-compare/)."""
    primary = ranked[0]
    p_ext = primary[3]
    chosen = [primary]
    rejects = {}
    for row in ranked[1:]:
        name, ext = row[0], row[3]
        if ext[2] < _FLAT_EXTENT_MIN:
            rejects[name] = ("flat extent %.3f < %.2f"
                             % (ext[2], _FLAT_EXTENT_MIN), "flat extent")
            continue
        sep = min(sum((a - b) ** 2 for a, b in zip(ext, p_ext)) ** 0.5,
                  abs(ext[2] - p_ext[2]))
        if sep < _MV_EXTENT_DIFF_MIN:
            rejects[name] = ("separation extent %.3f < %.2f"
                             % (sep, _MV_EXTENT_DIFF_MIN), "separation extent")
            continue
        if len(chosen) >= 2:
            rejects[name] = (None, "fusion capped at %d views "
                             "(single-view is the default)" % MULTIVIEW_MAX_VIEWS)
            continue
        chosen.append(row)
    return chosen, rejects


def _account_photos(submitted, readable, used, rejects, max_views):
    """Per-photo accounting for one job: every SUBMITTED photo is either USED
    (primary or fusion) or DISCARDED with a named reason and — where a gate
    applies — the measured value against its threshold.

    Invariant (mandate 2026-12-25): used + discarded == submitted, ALWAYS; a
    silent discard invalidates the job. `readable` is the subset whose file
    exists (a submitted photo with no readable file is a declared discard, not
    a drop). `rejects` maps a ranked photo name to (measured, reason); a photo
    never scored (beyond WEBUI_TRELLIS_MAX_VIEWS) is discarded with the cap as
    its reason. `used` is the ordered list of fused/kept photos (the first is
    the primary)."""
    used_roles = {name: ("primary" if i == 0 else "fusion")
                  for i, name in enumerate(used)}
    readable = set(readable)
    rows = []
    for name in submitted:
        if name in used_roles:
            rows.append({"photo": name, "status": "used",
                         "role": used_roles[name], "measured": None,
                         "reason": None})
        elif name not in readable:
            rows.append({"photo": name, "status": "discarded", "role": None,
                         "measured": None, "reason": "file not readable"})
        elif name in rejects:
            measured, reason = rejects[name]
            rows.append({"photo": name, "status": "discarded", "role": None,
                         "measured": measured, "reason": reason})
        else:
            rows.append({"photo": name, "status": "discarded", "role": None,
                         "measured": None,
                         "reason": "not scored (beyond "
                                   "WEBUI_TRELLIS_MAX_VIEWS=%d)" % max_views})
    return rows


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
    _mark_current(jid)
    log("job %s: processing" % jid)
    log("job %s: RSS start %.1f GB" % (jid, _rss_gb()))
    t0 = time.time()
    try:
        # Every SUBMITTED photo is accounted for: a missing file is itself a
        # declared discard, never a silent drop (invariant, mandate 2026-12-25).
        submitted = [n for n in (job.get("photos") or []) if n]
        if not submitted:
            single = job.get("photo")
            if single:
                submitted = [single]
        photos = [n for n in submitted
                  if os.path.isfile(os.path.join(jdir, n))]
        if not photos:
            raise RuntimeError("no readable photo in job dir")
        stem = scene_stem(job, jid)
        glb_path = os.path.join(USER_SCENES, stem + ".glb")
        blend_path = os.path.join(USER_SCENES, stem + ".blend")
        render_path = os.path.join(jdir, "render.png")
        # M5 preprocessing stage (subprocess; see _run_preprocess_stage). Its
        # report goes into status.json so a skipped step is never silent.
        prep_report = _run_preprocess_stage(jdir, jid)
        _check_cancelled(jdir)

        def view_img(name):
            """The preprocessed RGBA cutout when the stage produced one, else
            the on-the-fly cutout of the raw photo (honest fallback)."""
            rel = (prep_report.get("outputs") or {}).get(name)
            rp = os.path.join(jdir, rel) if rel else ""
            if rp and os.path.isfile(rp):
                return Image.open(rp)
            return _load_cutout(os.path.join(jdir, name))

        selected = photos[0]
        view_scores = None
        view_assignments = None
        views_used = [selected]
        engine_detail = "single-view"
        rejects = {}
        if len(photos) >= 2:
            order = photos[:MAX_VIEWS]
            if len(photos) > MAX_VIEWS:
                log("job %s: %d views, scoring first %d "
                    "(WEBUI_TRELLIS_MAX_VIEWS)" % (jid, len(photos), MAX_VIEWS))
            view_scores = []
            for name in order:
                _check_cancelled(jdir)
                mesh = _recon_mesh(view_img(name))
                sym, spike = _symmetry_score(mesh.vertices)
                ext = _principal_extents(mesh.vertices)
                quality = _view_quality(sym, ext)
                view_scores.append([name, round(sym, 5), round(spike, 3),
                                    [round(e, 4) for e in ext],
                                    round(quality, 5)])
                log("job %s: view %s symmetry %.5f spike %.3f extents %s "
                    "quality %.5f"
                    % (jid, name, sym, spike, [round(e, 3) for e in ext],
                       quality))
                del mesh
                _free_gpu()
            ranked = sorted(view_scores, key=lambda r: r[4])
            selected = ranked[0][0]
            log("job %s: %d views scored, best %s (quality %.5f)"
                % (jid, len(order), selected, ranked[0][4]))
            # Single view is the PRIMARY mode. Fusion is opt-in: it fires ONLY
            # when a second, genuinely different view passes the existing gates
            # (see _select_multiview_views); at most two views are fused.
            if USE_MULTIVIEW:
                chosen, rejects = _select_multiview_views(ranked)
            else:
                chosen = [ranked[0]]
                rejects = {r[0]: (None, "multiview disabled "
                                  "(WEBUI_TRELLIS_MULTIVIEW=0)")
                           for r in ranked[1:]}
            _check_cancelled(jdir)
            if len(chosen) >= 2:
                view_assignments = {_ASSIGN_SLOTS[i]: row[0]
                                    for i, row in enumerate(chosen)}
                views_used = [row[0] for row in chosen]
                engine_detail = "multiview"
                log("job %s: multiview %s views=%s"
                    % (jid, MULTIVIEW_PIPELINE_TYPE, view_assignments))
                import trellis_multiview as mv
                imgs = {s: view_img(n)
                        for s, n in view_assignments.items()}
                mesh = mv.reconstruct(
                    get_pipeline(), imgs,
                    pipeline_type=MULTIVIEW_PIPELINE_TYPE,
                    front_axis=MULTIVIEW_FRONT_AXIS,
                    blend_temperature=MULTIVIEW_BLEND_TEMPERATURE, steps=SHAPE_STEPS,
                    preprocess=MULTIVIEW_PREPROCESS,
                    pad_frac=MULTIVIEW_PAD_FRAC)
                info = _export_mesh_glb(mesh, glb_path)
                del mesh
                _free_gpu()
            else:
                log("job %s: single-view %s (no second view passed the gates)"
                    % (jid, selected))
                info = run_trellis(view_img(selected), glb_path)
        else:
            _check_cancelled(jdir)
            info = run_trellis(view_img(selected), glb_path)
        # No silent discard: every submitted photo is USED or DISCARDED with a
        # named reason and the measured value against its threshold.
        view_accounting = _account_photos(submitted, photos, views_used,
                                          rejects, MAX_VIEWS)
        n_used = sum(1 for r in view_accounting if r["status"] == "used")
        if len(view_accounting) != len(submitted):
            raise RuntimeError(
                "accounting invariant broken: %d accounted vs %d submitted"
                % (len(view_accounting), len(submitted)))
        log("job %s: accounting sent=%d used=%d discarded=%d"
            % (jid, len(submitted), n_used, len(view_accounting) - n_used))
        _check_cancelled(jdir)
        _drop_pipeline()
        render_error = None
        try:
            run_blender(glb_path, blend_path, render_path)
        except RuntimeError as exc:
            # The model is the product; the .blend copy and the preview
            # render are accessories of the published GLB. A failure here
            # (e.g. Cycles CUDA OOM under memory pressure) completes the
            # job as done with the failure recorded, never "failed".
            if not os.path.isfile(glb_path):
                raise
            render_error = str(exc)[:400]
            log("job %s: blender step failed after GLB publish; job "
                "completes without render: %s" % (jid, render_error))
        log("job %s: RSS after render step %.1f GB" % (jid, _rss_gb()))
        job.pop("error", None)
        job.update({
            "status": "done",
            "scene": "user/" + stem + ".glb",
            "blend": ("user/" + stem + ".blend"
                      if os.path.isfile(blend_path) else None),
            "render": ("data/photo_jobs/%s/render.png" % jid
                       if os.path.isfile(render_path) else None),
            "render_error": render_error,
            "source_photo": selected,
            "source_photos": submitted,
            "views_used": views_used,
            "view_scores": view_scores,
            "view_assignments": view_assignments,
            "view_accounting": view_accounting,
            "accounting_counts": {"sent": len(submitted), "used": n_used,
                                  "discarded": len(view_accounting) - n_used},
            "engine_detail": engine_detail,
            "preprocess": prep_report,
            "model": MODEL_ID,
            "mesh": info,
            "elapsed_sec": round(time.time() - t0, 1),
            "finished_at": _now()})
        log("job %s: done in %.1fs (%d photo(s), %s)" % (
            jid, time.time() - t0, len(photos), engine_detail))
    except JobCancelled:
        # The operator deleted the job from the web UI: nothing to persist
        # (the folder is gone) and the GPU work stops here instead of running
        # to completion (fix 2026-12-25).
        log("job %s: CANCELLED — job folder deleted, GPU work stopped" % jid)
        return
    except Exception as e:
        job.update({
            "status": "failed",
            "error": str(e)[:500],
            "elapsed_sec": round(time.time() - t0, 1),
            "finished_at": _now()})
        log("job %s: FAILED: %s" % (jid, e))
        traceback.print_exc()
    finally:
        _clear_current()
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
