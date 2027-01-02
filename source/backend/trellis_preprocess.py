#!/usr/bin/env python3
"""Photo-set preprocessing stage for the TRELLIS.2 photo->model worker.

Turns a raw phone gallery into a scan-like coherent set BEFORE generation:
1. cutout    — clean RGBA (birefnet-general / BiRefNet MIT, fallbacks).
2. specular  — Shen & Zheng 2009 highlight reduction (numpy/scipy, CPU).
3. harmonize — one exposure/colour for the set (Reinhard et al. 2001).

Memory discipline between stages (invariant): the worker runs this whole stage
as a SUBPROCESS (`--stage JOB OUT`), so every model it loads is reclaimed when
the child exits and nothing preprocessing-related is resident while TRELLIS
generates. Outputs: <job>/preprocessed/<name>.png + sheet.png. Rationale, the
model choices and the measured A/B live in .trae/rules/photo-to-3d.md and
doc/FUNCTION_MATRIX.md.
"""
import json
import os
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
# specular: Shen2009 gates (fractions of the object). A pixel is specular only
# when its smallest channel is above BOTH Tv (mean+nu*std) and CLIP, so a
# light/white object is not flagged whole (measured on the LEGO set: without
# the clip the body is corrected and its diffuse white darkens).
SPECULAR = os.environ.get("WEBUI_PREP_SPECULAR", "shen")  # shen|force|off
SPEC_NU = float(os.environ.get("WEBUI_PREP_SPECULAR_NU", "0.5"))
SPEC_CLIP = float(os.environ.get("WEBUI_PREP_SPECULAR_CLIP", "0.80"))
SPEC_MIN_FRAC = float(os.environ.get("WEBUI_PREP_SPECULAR_MIN_FRAC", "0.002"))
SPEC_MAX_FRAC = float(os.environ.get("WEBUI_PREP_SPECULAR_MAX_FRAC", "0.30"))
SPEC_MAX_DROP = float(os.environ.get("WEBUI_PREP_SPECULAR_MAX_DROP", "0.30"))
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
    keep = np.where(labels > 0,
                    sizes[labels - 1] >= CUTOUT_KEEP_FRAC * sizes.max(), False)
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


def reduce_specular(rgba, nu=SPEC_NU, clip=SPEC_CLIP, min_frac=SPEC_MIN_FRAC,
                    max_frac=SPEC_MAX_FRAC, max_drop=SPEC_MAX_DROP):
    """Shen & Zheng (2009) specular highlight reduction, object only.

    The largest achromatic bright region (the highlight) and its surrounding
    ring give a per-channel coefficient k = (I_dom - I_ring) / (b_dom - b_ring)
    that is subtracted from the image, b = min(RGB) - max(mean+nu*std, clip).
    Returns (RGBA, info); info['applied'] is False with a reason when no
    significant highlight is found, so a matte photo is left untouched."""
    from scipy import ndimage
    arr = np.asarray(rgba).astype(np.float32) / 255.0
    rgb, alpha = arr[:, :, :3], arr[:, :, 3]
    obj = alpha > 0.5
    n_obj = int(obj.sum())
    if n_obj < 64:
        return rgba, {"applied": False, "reason": "empty cutout"}
    i_min = rgb.min(axis=2)
    tv = i_min[obj].mean() + nu * i_min[obj].std()
    thr = max(tv, clip)
    beta = np.where(obj & (i_min > thr), i_min - thr, 0.0).astype(np.float32)
    bmax = float(beta.max())
    if bmax <= 1e-3:
        return rgba, {"applied": False,
                      "reason": "no specular highlight (min-channel below Tv/clip)"}
    dom_mask = beta > 0.1 * bmax
    labels, n = ndimage.label(dom_mask)
    if n == 0:
        return rgba, {"applied": False, "reason": "no highlight region"}
    sizes = ndimage.sum(dom_mask, labels, range(1, n + 1))
    dom = labels == (1 + int(np.argmax(sizes)))
    frac = float(dom.sum()) / n_obj
    if frac < min_frac:
        return rgba, {"applied": False,
                      "reason": "highlight too small (%.4f < %.4f)" % (frac, min_frac)}
    if frac > max_frac:
        return rgba, {"applied": False,
                      "reason": "highlight covers the object (%.2f > %.2f)" % (frac, max_frac)}
    ring = ndimage.binary_dilation(dom, np.ones((5, 5), bool)) & ~dom & obj
    if ring.sum() < 16:
        return rgba, {"applied": False, "reason": "no surrounding region to fit"}
    b_dom, b_sur = float(beta[dom].mean()), float(beta[ring].mean())
    denom = b_dom - b_sur
    if abs(denom) < 1e-4:
        return rgba, {"applied": False, "reason": "degenerate coefficient"}
    k = np.clip((rgb[dom].mean(0) - rgb[ring].mean(0)) / denom, 0.0, None)
    if not np.all(np.isfinite(k)):
        return rgba, {"applied": False, "reason": "non-finite coefficient"}
    rgb_d = np.clip(rgb - np.minimum(k[None, None, :] * beta[:, :, None], max_drop),
                    0.0, 1.0)
    out = np.concatenate([rgb_d, alpha[:, :, None]], axis=2)
    info = {"applied": True, "highlight_frac": round(frac, 4),
            "k": [round(float(v), 3) for v in k],
            "mean_drop": round(float((rgb.max(2)[dom] - rgb_d.max(2)[dom]).mean()), 4)}
    return Image.fromarray((out * 255 + 0.5).astype(np.uint8)), info


def _harmonize_set(items):
    """Match every photo's foreground colour/exposure to the set reference
    (Reinhard statistical transfer). items = [(name, RGBA)] -> same shape."""
    stats = []
    for _name, im in items:
        a = np.asarray(im).astype(np.float32)
        m = a[:, :, 3] > 128
        stats.append(None if not m.any() else
                     (a[:, :, :3][m].mean(0), a[:, :, :3][m].std(0) + 1e-6))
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


def release():
    """Drop the foreground-model sessions so the preprocessing stage leaves
    NO model resident during generation (memory discipline between stages:
    each stage loads only what it needs and unloads before the next). Called
    by the worker after preprocessing, before the TRELLIS pipeline loads."""
    global _SESSIONS
    _SESSIONS.clear()
    import gc
    gc.collect()


def preprocess_job(jdir, names, log=print):
    """Run the 3-step stage over a job's photos. Returns the report dict (also
    stored in status.json["preprocess"]). A per-photo failure never raises:
    that photo is left at its last good step and the reason is recorded."""
    report = {"enabled": True, "photos": {}, "skipped": [], "outputs": {},
              "sheet": None, "harmonize": None, "specular": SPECULAR,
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
        if SPECULAR in ("shen", "force"):
            # "force" (John, 2027-01-02) drops only the minimum-highlight
            # gate: any detected highlight region is treated. It does NOT
            # remove broad coloured reflections on glossy paint (tree/sky
            # mirrored on a black car): for the dichromatic model those are
            # surface colour, not highlight — no step here can remove them.
            cut[name], s = reduce_specular(
                cut[name],
                min_frac=0.0 if SPECULAR == "force" else SPEC_MIN_FRAC)
            info["steps"]["specular"] = s
            if not s.get("applied"):
                report["skipped"].append({"step": "specular", "photo": name,
                                          "reason": s.get("reason", "not applied")})
        else:
            info["steps"]["specular"] = {"applied": False, "reason": "off"}
        order.append(name)
    if HARMONIZE and len(order) >= 2:
        final, report["harmonize"] = _harmonize_set([(n, cut[n]) for n in order])
        final = dict(final)
    else:
        final = {n: cut[n] for n in order}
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
    release()  # nothing from this stage stays resident into generation
    return report


if __name__ == "__main__":
    # --stage JOB_DIR REPORT_JSON : run the whole stage in this subprocess so
    # its memory is reclaimed on exit (memory discipline between stages).
    if len(sys.argv) == 4 and sys.argv[1] == "--stage":
        with open(os.path.join(sys.argv[2], "status.json")) as f:
            names = json.load(f).get("photos") or []
        rep = preprocess_job(sys.argv[2], names)
        with open(sys.argv[3], "w") as f:
            json.dump(rep, f)
        sys.exit(0)
    sys.exit("usage: trellis_preprocess.py --stage JOB_DIR REPORT_JSON")
