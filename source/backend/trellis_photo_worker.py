#!/usr/bin/env python3
"""TRELLIS.2 photo->model worker for the Blender Web UI.

Runs under the TRELLIS.2 venv python (systemd user unit
blender-webui-trellis.service). Polls data/photo_jobs for jobs with
engine == "trellis2" and status "pending" — one GPU job at a time,
oldest first. Multi-photo jobs merge every uploaded view into ONE model
(multi-image conditioning fused during sampling, see run_trellis_multi);
single-photo jobs use the plain single-image path. It runs the official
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
# How several photos of the same object are fused into one model:
# "multidiffusion" averages the per-view predictions at every denoise step
# (best geometric consistency), "stochastic" cycles one view per step.
FUSION_MODE = os.environ.get("TRELLIS_FUSION_MODE", "multidiffusion")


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


def local_cutout(image):
    """Local foreground cutout: rembg (u2net ONNX, no HF gate) -> RGBA with
    a real alpha channel, which is what the pipeline consumes. Raises if the
    cutout cannot be built: a job that silently reconstructs the raw photo
    (background included) would produce a wrong model."""
    from rembg import remove
    out = remove(image.convert("RGB"))
    if out.mode != "RGBA":
        out = out.convert("RGBA")
    return out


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


def get_pipeline():
    global _PIPELINE, _PIPELINE_ERROR
    if _PIPELINE is None:
        if _PIPELINE_ERROR is not None:
            # Do not re-run a multi-minute load that already failed
            # (e.g. gated HF weights): fail fast until service restart.
            raise RuntimeError("pipeline load previously failed: %s"
                               % _PIPELINE_ERROR)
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
    """Simplify + export one decoded mesh as a PBR GLB (official example.py
    postprocess), and report the pre-decimation mesh size."""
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
        decimation_target=1000000,
        texture_size=4096,
        remesh=True,
        remesh_band=1,
        remesh_project=0,
        verbose=False)
    glb.export(glb_path, extension_webp=True)
    return {"vertices": int(mesh.vertices.shape[0]),
            "faces": int(mesh.faces.shape[0])}


def run_trellis(photo_path, glb_path):
    from PIL import Image
    pipeline = get_pipeline()
    image = Image.open(photo_path)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGB")
    image = local_cutout(image)
    mesh = pipeline.run(image)[0]
    return _export_mesh_glb(mesh, glb_path)


def _preprocess_views(photo_paths):
    """Cut the background out and frame each view exactly like run() does
    (preprocess_image), so every photo reaches the conditioning encoder as
    a centered alpha cutout."""
    from PIL import Image
    pipeline = get_pipeline()
    views = []
    for p in photo_paths:
        image = Image.open(p)
        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGB")
        views.append(pipeline.preprocess_image(local_cutout(image)))
    return views


def _stacked_cond(pipeline, views, resolution):
    """Conditioning for N views: the encoder runs on the whole list at once,
    so 'cond' is stacked along the batch dim (one row per view). The
    unconditional branch is a single zero row, matching the sampling batch
    of 1."""
    import torch
    cond = pipeline.get_cond(views, resolution, include_neg_cond=False)["cond"]
    return {"cond": cond, "neg_cond": torch.zeros_like(cond[:1])}


def inject_sampler_multi_image(pipeline, sampler_name, num_images, mode):
    """Context manager fusing several view-conditionings inside one sampler.

    The stock samplers expect a single conditioning tensor; here every model
    evaluation is done once per view and the views are fused:
      - "multidiffusion" (default): average the per-view velocity predictions
        at every denoise step (MultiDiffusion-style), then apply CFG once.
      - "stochastic": cycle the views across the denoise steps, so each step
        is steered by a different photo.
    Reference: microsoft/TRELLIS.2 PR #104 (multi-image reference)."""
    from contextlib import contextmanager
    from trellis2.pipelines.samplers import FlowEulerSampler

    @contextmanager
    def _inject():
        sampler = getattr(pipeline, sampler_name)
        old = sampler._inference_model

        if mode == "stochastic":
            counter = {"i": 0}

            def _new_inference_model(self, model, x_t, t, cond, **kwargs):
                idx = counter["i"] % num_images
                counter["i"] += 1
                return old(model, x_t, t, cond=cond[idx:idx + 1], **kwargs)
        else:
            def _new_inference_model(self, model, x_t, t, cond, neg_cond,
                                     guidance_strength, guidance_interval,
                                     guidance_rescale=0.0, **kwargs):
                preds = [FlowEulerSampler._inference_model(
                    self, model, x_t, t, cond[i:i + 1], **kwargs)
                    for i in range(len(cond))]
                pred = sum(preds) / len(preds)
                if guidance_interval[0] <= t <= guidance_interval[1]:
                    neg_pred = FlowEulerSampler._inference_model(
                        self, model, x_t, t, neg_cond, **kwargs)
                    pred_cfg = (guidance_strength * pred
                                + (1 - guidance_strength) * neg_pred)
                    if guidance_rescale > 0:
                        x_0_pos = self._pred_to_xstart(x_t, t, pred)
                        x_0_cfg = self._pred_to_xstart(x_t, t, pred_cfg)
                        std_pos = x_0_pos.std(
                            dim=list(range(1, x_0_pos.ndim)), keepdim=True)
                        std_cfg = x_0_cfg.std(
                            dim=list(range(1, x_0_cfg.ndim)), keepdim=True)
                        x_0 = x_0_cfg * (std_pos / std_cfg)
                        x_0 = (guidance_rescale * x_0
                               + (1 - guidance_rescale) * x_0_cfg)
                        pred_cfg = self._xstart_to_pred(x_t, t, x_0)
                    return pred_cfg
                return pred

        sampler._inference_model = _new_inference_model.__get__(
            sampler, type(sampler))
        try:
            yield
        finally:
            sampler._inference_model = old

    return _inject()


def run_trellis_multi(photo_paths, glb_path, mode=None):
    """Build ONE model from several photos of the same object.

    Mirrors Trellis2ImageTo3DPipeline.run (1024_cascade) but replaces the
    single-image conditioning with the stacked conditioning of every view and
    wraps each sampler so the views are fused during sampling."""
    import torch
    mode = mode or FUSION_MODE
    pipeline = get_pipeline()
    pipeline_type = pipeline.default_pipeline_type
    if pipeline_type != "1024_cascade":
        raise RuntimeError("multi-view needs 1024_cascade, got %s"
                           % pipeline_type)
    views = _preprocess_views(photo_paths)
    n = len(views)
    with torch.no_grad():
        torch.manual_seed(42)
        cond_512 = _stacked_cond(pipeline, views, 512)
        cond_1024 = _stacked_cond(pipeline, views, 1024)
        with inject_sampler_multi_image(
                pipeline, "sparse_structure_sampler", n, mode):
            coords = pipeline.sample_sparse_structure(cond_512, 32, 1, {})
        with inject_sampler_multi_image(
                pipeline, "shape_slat_sampler", n, mode):
            shape_slat, res = pipeline.sample_shape_slat_cascade(
                cond_512, cond_1024,
                pipeline.models["shape_slat_flow_model_512"],
                pipeline.models["shape_slat_flow_model_1024"],
                512, 1024, coords, {}, 49152)
        with inject_sampler_multi_image(
                pipeline, "tex_slat_sampler", n, mode):
            tex_slat = pipeline.sample_tex_slat(
                cond_1024, pipeline.models["tex_slat_flow_model_1024"],
                shape_slat, {})
        torch.cuda.empty_cache()
        mesh = pipeline.decode_latent(shape_slat, tex_slat, res)[0]
    return _export_mesh_glb(mesh, glb_path)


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
        if len(photos) >= 2:
            info = run_trellis_multi(
                [os.path.join(jdir, n) for n in photos], glb_path)
        else:
            info = run_trellis(os.path.join(jdir, photos[0]), glb_path)
        run_blender(glb_path, blend_path, render_path)
        job.pop("error", None)
        job.update({
            "status": "done",
            "scene": "user/" + stem + ".glb",
            "blend": "user/" + stem + ".blend",
            "render": "data/photo_jobs/%s/render.png" % jid,
            "source_photo": photos[0],
            "source_photos": photos,
            "fusion_mode": FUSION_MODE if len(photos) >= 2 else None,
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
