#!/usr/bin/env python3
"""Photo-set preprocessing stage for the TRELLIS.2 photo->model worker.

Turns a phone gallery into a scan-like coherent set BEFORE generation. Called
by trellis_photo_worker.process_job once per job, before any view is scored or
fused. Three ordered steps, each independently failable: a failing step leaves
that photo at the previous step's result and records WHY in the returned
report, which the worker stores in status.json.

1. cutout — foreground -> RGBA with a clean alpha. Primary birefnet-general
   (BiRefNet, MIT; Peng et al., CAAI AIR 2024), fallback bria-rmbg / isnet /
   u2net. Measured on the 5 LEGO-helicopter photos: birefnet-general and
   bria-rmbg (RMBG-2.0) masks differ by <=0.12% of the frame; birefnet wins
   on licence (MIT vs CC BY-NC, a commercial-product constraint) and edges.
2. specular — reduce specular highlights (glossy plastic, canopy) on the
   object only, with StableDelight (Stable-X, Apache-2.0), the maintained
   one-step diffusion model for exactly this task. Its deps pin an old
   diffusers, so it runs in ITS OWN venv and is driven as ONE subprocess for
   the whole set; the TRELLIS venv stays untouched. Its output is applied
   CONDITIONALLY as a highlight blend (a full replacement damages thin /
   semi-transparent parts — the LEGO tail rotor and canopy): a pixel the
   model did not simply darken keeps the source. When the venv/checkpoint is
   absent the step is SKIPPED with the reason; no in-house substitute.
3. harmonize — one exposure/colour balance for the WHOLE set by matching
   per-channel foreground statistics to the set reference (Reinhard et al.
   2001). Centre/scale is already handled downstream (trellis_multiview
   _preprocess_padded / the pipeline's own bbox-crop preprocess_image).

Outputs land in <job>/preprocessed/: one <name>.png per photo plus sheet.png
(original | cutout | final), visible in the UI (server /sheet and /prep).
"""
import os
import subprocess
import sys

import numpy as np
from PIL import Image

CUTOUT_MODELS = tuple(
    m for m in os.environ.get(
        "WEBUI_PREP_CUTOUT_MODELS",
        "birefnet-general,bria-rmbg,isnet-general-use,u2net").split(",") if m)
CUTOUT_MIN_FRAC = float(os.environ.get("WEBUI_PREP_CUTOUT_MIN_FRAC", "0.01"))
CUTOUT_KEEP_FRAC = float(os.environ.get("WEBUI_PREP_CUTOUT_KEEP_FRAC", "0.02"))
_SESSIONS = {}
SPECULAR = os.environ.get("WEBUI_PREP_SPECULAR", "auto")  # auto|off|on
DELIGHT_PY = os.environ.get(
    "WEBUI_PREP_DELIGHT_PY",
    os.path.expanduser("~/Repositories/third-parties/StableDelight/.venv/bin/python"))
# Highlight if the source is >= this many brightness levels above the diffuse estimate.
SPECULAR_BLEND_T = float(os.environ.get("WEBUI_PREP_SPECULAR_BLEND_T", "12"))
DELIGHT_TIMEOUT = int(os.environ.get("WEBUI_PREP_DELIGHT_TIMEOUT", "900"))
HARMONIZE = os.environ.get("WEBUI_PREP_HARMONIZE", "1") == "1"


def _session(model):
    if model not in _SESSIONS:
        from rembg import new_session
        _SESSIONS[model] = new_session(model)
    return _SESSIONS[model]


def _alpha_fraction(out):
    return float((np.asarray(out)[:, :, 3] > 0.8 * 255).mean())


def _clean_cutout(out):
    """Drop alpha components below CUTOUT_KEEP_FRAC of the largest, so the
    pipeline's bbox crop frames only the subject (one stray speck otherwise
    inflates the crop)."""
    from scipy import ndimage
    arr = np.array(out)
    labels, n = ndimage.label(arr[:, :, 3] > 200)
    if n <= 1:
        return out
    sizes = ndimage.sum(arr[:, :, 3] > 200, labels, range(1, n + 1))
    keep = np.where(labels > 0, sizes[labels - 1] >= CUTOUT_KEEP_FRAC * sizes.max(),
                    False)
    arr[:, :, 3] = np.where(keep, arr[:, :, 3], 0)
    return Image.fromarray(arr)


def cutout_image(image):
    """Foreground cutout -> RGBA. Walks CUTOUT_MODELS, returns the first whose
    mask found a real subject; if none reaches CUTOUT_MIN_FRAC returns the
    best found, and raises when no model is usable (so the job says why)."""
    from rembg import remove
    rgb = image.convert("RGB")
    best, errors = None, []
    for model in CUTOUT_MODELS:
        try:
            out = remove(rgb, session=_session(model))
        except Exception as e:  # checkpoint missing / download not allowed
            errors.append("%s: %s" % (model, str(e)[:120]))
            continue
        if out.mode != "RGBA":
            out = out.convert("RGBA")
        frac = _alpha_fraction(out)
        if best is None or frac > best[0]:
            best = (frac, out)
        if frac >= CUTOUT_MIN_FRAC:
            return _clean_cutout(out)
    if best is None:
        raise RuntimeError("no cutout model available (%s)" % "; ".join(errors))
    return _clean_cutout(best[1])


def _blend_highlights(src_rgba, dst_rgb):
    """Apply StableDelight's diffuse estimate only where it removed glare:
    mask = clip((lum(src) - lum(dst)) / T, 0, 1), object pixels only; a pixel
    the model did not darken keeps the source value. Keeps the alpha."""
    s = np.asarray(src_rgba).astype(np.float32)
    d = np.asarray(dst_rgb.resize(src_rgba.size, Image.LANCZOS)).astype(np.float32)
    lum = lambda a: 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]
    m = np.clip((lum(s) - lum(d)) / max(SPECULAR_BLEND_T, 1e-6), 0.0, 1.0)
    m = (m * (s[:, :, 3] > 0))[:, :, None]
    out = s.copy()
    out[:, :, :3] = s[:, :, :3] * (1.0 - m) + d * m
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def _specular_set(cut, report, log):
    """Reduce specular highlights on every cutout, in ONE StableDelight
    subprocess (the model loads once for the whole set). Returns {name: RGBA};
    a photo that could not be delighted keeps its cutout and records why."""
    if SPECULAR == "off":
        report["specular"] = "off (WEBUI_PREP_SPECULAR=off)"
        return cut
    if not os.path.isfile(DELIGHT_PY):
        why = "no isolated venv at %s" % DELIGHT_PY
        report["skipped"] += [{"step": "specular", "photo": n,
                               "reason": "backend unavailable: %s" % why}
                              for n in cut]
        report["specular"] = "skipped: %s" % why
        return cut
    import shutil
    import tempfile
    d = tempfile.mkdtemp(prefix="bwprep-")
    idir, odir = os.path.join(d, "in"), os.path.join(d, "out")
    os.makedirs(idir)
    os.makedirs(odir)
    for n, im in cut.items():
        im.convert("RGB").save(os.path.join(idir, os.path.splitext(n)[0] + ".png"))
    try:
        r = subprocess.run([DELIGHT_PY, os.path.abspath(__file__),
                            "--delight-apply-batch", idir, odir],
                           capture_output=True, text=True, timeout=DELIGHT_TIMEOUT)
        ok_run = r.returncode == 0
        tail = (r.stdout + r.stderr).strip().splitlines()
    except subprocess.TimeoutExpired:
        ok_run, tail = False, ["timeout > %ds" % DELIGHT_TIMEOUT]
    out = {}
    for n, im in cut.items():
        op = os.path.join(odir, os.path.splitext(n)[0] + ".png")
        if ok_run and os.path.isfile(op):
            out[n] = _blend_highlights(im, Image.open(op))
        else:
            out[n] = im
            report["skipped"].append(
                {"step": "specular", "photo": n,
                 "reason": "StableDelight: %s" % (tail[-1] if tail else "failed")[:200]})
    report["specular"] = ("applied" if ok_run else "failed") + \
        " (blend T=%.0f, %d/%d)" % (SPECULAR_BLEND_T,
                                    sum(1 for n in out if out[n] is not cut[n]),
                                    len(cut))
    shutil.rmtree(d, ignore_errors=True)
    log("specular: %s" % report["specular"])
    return out


def _harmonize_set(items):
    """Match every photo's foreground colour/exposure to the set reference
    (Reinhard statistical transfer). items = [(name, RGBA)] -> same shape."""
    stats = []
    for _name, im in items:
        a = np.asarray(im).astype(np.float32)
        m = a[:, :, 3] > 128
        stats.append(None if not m.any()
                     else (a[:, :, :3][m].mean(0), a[:, :, :3][m].std(0) + 1e-6))
    valid = [s for s in stats if s]
    if len(valid) < 2:
        return items, "skipped: <2 photos with a foreground"
    ref_mean = np.median(np.stack([s[0] for s in valid]), axis=0)
    ref_std = np.median(np.stack([s[1] for s in valid]), axis=0)
    out = []
    for (name, im), st in zip(items, stats):
        if st is None:
            out.append((name, im))
            continue
        a = np.asarray(im).astype(np.float32)
        a[:, :, :3] = np.clip((a[:, :, :3] - st[0]) / st[1] * ref_std + ref_mean,
                              0, 255)
        out.append((name, Image.fromarray(a.astype(np.uint8))))
    return out, "applied"


def _sheet(entries, path):
    """before/after sheet: original | cutout (step 1) | final (step 3).
    entries = [(name, orig_rgb, cut_rgba, final_rgba)]."""
    def tile(im):
        v = im.convert("RGBA").copy()
        v.thumbnail((320, 320))
        bg = Image.new("RGB", v.size, (70, 70, 70))
        bg.paste(v, (0, 0), v)
        return bg
    rows = []
    for _n, orig, cut, final in entries:
        row = [tile(orig), tile(cut), tile(final)]
        sh = Image.new("RGB", (sum(i.width for i in row) + 40,
                               max(i.height for i in row) + 20), (20, 20, 20))
        x = 10
        for i in row:
            sh.paste(i, (x, 10 + (sh.height - 20 - i.height) // 2))
            x += i.width + 10
        rows.append(sh)
    out = Image.new("RGB", (max(r.width for r in rows),
                            sum(r.height for r in rows)), (12, 12, 12))
    y = 0
    for r in rows:
        out.paste(r, (0, y))
        y += r.height
    out.save(path)


def preprocess_job(jdir, names, log=print):
    """Run the 3-step stage over a job's photos. Returns the report dict (also
    stored in status.json["preprocess"]). A per-photo failure never raises:
    that photo is left at its last good step and the reason is recorded."""
    report = {"enabled": True, "photos": {}, "skipped": [], "outputs": {},
              "sheet": None, "harmonize": None, "specular": None,
              "models": {"cutout": CUTOUT_MODELS[0], "specular": SPECULAR,
                         "harmonize": HARMONIZE}}
    outdir = os.path.join(jdir, "preprocessed")
    os.makedirs(outdir, exist_ok=True)
    origs, cut, order = {}, {}, []
    for name in names:
        report["photos"][name] = info = {"steps": {}}
        try:
            image = Image.open(os.path.join(jdir, name))
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGB")
        except Exception as e:
            info["error"] = "unreadable: %s" % str(e)[:120]
            report["skipped"].append({"step": "cutout", "photo": name,
                                      "reason": info["error"]})
            continue
        origs[name] = image.convert("RGB")
        try:
            cut[name] = cutout_image(image)
        except Exception as e:
            info["error"] = "cutout failed: %s" % str(e)[:160]
            report["skipped"].append({"step": "cutout", "photo": name,
                                      "reason": info["error"]})
            continue
        info["steps"]["cutout"] = {"alpha_frac": round(_alpha_fraction(cut[name]), 4)}
        order.append(name)
    spec = _specular_set(cut, report, log) if cut else {}
    if HARMONIZE and len(order) >= 2:
        final, report["harmonize"] = _harmonize_set([(n, spec[n]) for n in order])
        final = dict(final)
    else:
        final = {n: spec[n] for n in order}
        report["harmonize"] = "off" if not HARMONIZE else "skipped: <2 usable photos"
    for name in order:
        rp = os.path.join(outdir, os.path.splitext(name)[0] + ".png")
        final[name].save(rp)
        report["outputs"][name] = os.path.relpath(rp, jdir)
    if order:
        sp = os.path.join(outdir, "sheet.png")
        _sheet([(n, origs[n], cut[n], final[n]) for n in order], sp)
        report["sheet"] = os.path.relpath(sp, jdir)
    report["count"] = len(report["outputs"])
    log("preprocessing: %d/%d photos, sheet=%s, skipped=%d"
        % (report["count"], len(names), report["sheet"], len(report["skipped"])))
    return report


def _cli():
    """Entry point run INSIDE the isolated StableDelight venv:
    python trellis_preprocess.py --delight-apply-batch IN_DIR OUT_DIR"""
    if len(sys.argv) == 4 and sys.argv[1] == "--delight-apply-batch":
        import torch
        import torch.hub
        pred = torch.hub.load(
            os.path.expanduser("~/Repositories/third-parties/StableDelight"),
            "StableDelight_turbo", source="local", trust_repo=True)
        idir, odir = sys.argv[2], sys.argv[3]
        for fn in sorted(os.listdir(idir)):
            if fn.lower().endswith(".png"):
                img = Image.open(os.path.join(idir, fn))
                with torch.inference_mode():
                    out = pred(img)
                out.convert("RGB").save(os.path.join(odir, fn))
        return
    sys.exit("usage: trellis_preprocess.py --delight-apply-batch IN_DIR OUT_DIR")


if __name__ == "__main__":
    _cli()
