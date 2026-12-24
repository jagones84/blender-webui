"""Genuine multi-view TRELLIS.2 reconstruction by per-view velocity blending.

The released TRELLIS.2 inference is single-image. Its trained multi-image
conditioning (trellis2/datasets/components.py MultiImageConditionedMixin) feeds
1..4 frames of ONE rendered orbit, which a phone gallery is not. The technique
that *does* work without an orbit is the one visualbruno/ComfyUI-Trellis2 (MIT)
uses in its Trellis2*MultiViewGenerator nodes: at every Euler step the model is
run once per labelled canonical view (front/right/left/back) and the per-voxel
velocity predictions are blended by how directly each voxel faces that view's
camera. This module ports that orchestration against the Microsoft pipeline (no
ComfyUI runtime needed) and returns one decoded mesh.

Preprocessing matters and is done here, not by the caller: image_cond_model
only resizes a PIL image, so a raw cutout keeps the subject wherever it was
posed in the photo. The pipeline's `preprocess_image` square-crops *exactly*
on the subject alpha bbox and composites on black, so the subject touches
every frame edge — and that flush framing ghosts the per-voxel blend (measured
on a fixed seed: tight crop -> doubled/dropped rotor). `_preprocess_padded`
instead crops to the subject bbox expanded by `pad_frac` on every side: the
subject stays centred and framed consistently but never touches the edge, and
the blend comes out coherent (measured pad 0.50 -> a clean model matching the
source).
"""
import time

import numpy as np
import torch
from easydict import EasyDict as edict
from tqdm import tqdm

from trellis2.pipelines.samplers.base import Sampler  # noqa: F401
from trellis2.pipelines.samplers.flow_euler import FlowEulerSampler
from trellis2.pipelines.samplers.classifier_free_guidance_mixin import (
    ClassifierFreeGuidanceSamplerMixin)
from trellis2.pipelines.samplers.guidance_interval_mixin import (
    GuidanceIntervalSamplerMixin)
from trellis2.modules.sparse import SparseTensor

# Canonical object faces. 'front' = the camera looks at the object's front,
# 'right' = the camera sits on the object's right side, etc.
VIEW_SLOTS = ("front", "back", "left", "right")


class MultiViewEulerSampler(
        GuidanceIntervalSamplerMixin,
        ClassifierFreeGuidanceSamplerMixin,
        FlowEulerSampler):
    """Flow-Euler sampler that blends per-view velocity predictions, weighted
    by how directly each voxel faces that view's camera. Ported from
    FlowEulerMultiViewGuidanceIntervalSampler (ComfyUI-Trellis2, MIT)."""

    def __init__(self, sigma_min=1e-5, resolution=512):
        super().__init__(sigma_min)
        self.resolution = resolution

    def _weights_sparse(self, coords, views, front_axis, blend_temperature):
        z = (coords[:, 1].float() / self.resolution) * 2 - 1.0
        x = (coords[:, 3].float() / self.resolution) * 2 - 1.0
        if front_axis == 'z':
            vv = {'front': torch.stack([torch.zeros_like(z), z], 1),
                  'back': torch.stack([torch.zeros_like(z), -z], 1),
                  'right': torch.stack([x, torch.zeros_like(x)], 1),
                  'left': torch.stack([-x, torch.zeros_like(x)], 1)}
        else:
            vv = {'front': torch.stack([x, torch.zeros_like(x)], 1),
                  'back': torch.stack([-x, torch.zeros_like(x)], 1),
                  'right': torch.stack([torch.zeros_like(z), z], 1),
                  'left': torch.stack([torch.zeros_like(z), -z], 1)}
        scores = [vv[v].sum(1) if v in vv
                  else torch.full_like(z, -10.0) for v in views]
        return torch.softmax(torch.stack(scores, 1) * blend_temperature, 1)

    def _weights_dense(self, shape, device, views, front_axis,
                       blend_temperature):
        D, H, Wd = shape[2], shape[3], shape[4]
        gz, gy, gx = torch.meshgrid(
            torch.linspace(-1, 1, D, device=device),
            torch.linspace(-1, 1, H, device=device),
            torch.linspace(-1, 1, Wd, device=device), indexing='ij')
        vs = ({'front': gz, 'back': -gz, 'right': gx, 'left': -gx}
              if front_axis == 'z'
              else {'front': gx, 'back': -gx, 'right': gz, 'left': -gz})
        scores = [vs[v] if v in vs else torch.full_like(gz, -10.0)
                  for v in views]
        return torch.softmax(torch.stack(scores, 0) * blend_temperature, 0)

    @torch.no_grad()
    def sample_once(self, model, x_t, t, t_prev, conds, views,
                    front_axis='z', blend_temperature=1.0, **kwargs):
        is_sparse = hasattr(x_t, 'coords')
        weights = (self._weights_sparse(x_t.coords, views, front_axis,
                                        blend_temperature) if is_sparse
                   else self._weights_dense(x_t.shape, x_t.device, views,
                                            front_axis, blend_temperature))
        accum = 0
        for i, v in enumerate(views):
            c = conds[v]
            pred = self._inference_model(model, x_t, t, cond=c['cond'],
                                         neg_cond=c['neg_cond'], **kwargs)
            if is_sparse:
                v_feats = pred.feats if hasattr(pred, 'feats') else pred
                accum = accum + v_feats * weights[:, i].unsqueeze(1)
            else:
                accum = accum + pred * weights[i].unsqueeze(0).unsqueeze(0)
        pred_v = x_t.replace(feats=accum) if is_sparse else accum
        pred_x_0, _ = self._v_to_xstart_eps(x_t=x_t, t=t, v=pred_v)
        return edict({"pred_x_prev": x_t - (t - t_prev) * pred_v,
                      "pred_x_0": pred_x_0})

    @torch.no_grad()
    def sample(self, model, noise, conds, views, steps=12, rescale_t=1.0,
               verbose=True, tqdm_desc="Sampling MultiView", front_axis='z',
               blend_temperature=1.0, **kwargs):
        sample = noise
        t_seq = np.linspace(1, 0, steps + 1)
        t_seq = rescale_t * t_seq / (1 + (rescale_t - 1) * t_seq)
        t_seq = t_seq.tolist()
        ret = edict({"samples": None})
        for t, t_prev in tqdm(list((t_seq[i], t_seq[i + 1])
                                   for i in range(steps)),
                              desc=tqdm_desc, disable=not verbose):
            out = self.sample_once(model, sample, t, t_prev, conds, views,
                                   front_axis=front_axis,
                                   blend_temperature=blend_temperature,
                                   **kwargs)
            sample = out.pred_x_prev
        ret.samples = sample
        return ret


def _preprocess_padded(im, pad_frac):
    """Foreground cutout -> RGB subject on black, cropped to the subject bbox
    expanded by pad_frac on every side (a margin the tight pipeline crop has
    not). The pipeline's own preprocess_image crops the square *exactly* to the
    bbox, so the subject touches every edge; that breaks the per-voxel blend
    (measured: tight crop -> ghosted / distorted, margin -> coherent)."""
    import numpy as np
    from PIL import Image
    if im.mode != "RGBA":
        im = im.convert("RGBA")
    arr = np.array(im)
    ys, xs = np.where(arr[:, :, 3] > 0.8 * 255)
    if len(xs) == 0:
        return im.convert("RGB")
    cx, cy = (xs.min() + xs.max()) / 2.0, (ys.min() + ys.max()) / 2.0
    half = max(xs.max() - xs.min(), ys.max() - ys.min()) / 2.0 * (1.0 + pad_frac)
    crop = im.crop((int(cx - half), int(cy - half),
                    int(cx + half), int(cy + half)))
    a = np.array(crop).astype(np.float32) / 255.0
    return Image.fromarray((a[:, :, :3] * a[:, :, 3:4] * 255).astype(np.uint8))


def _prep_conds(pipe, imgs, resolution, device, preprocess=True, pad_frac=0.0):
    """Build per-view conditioning from cleaned images, on the pipeline device.

    preprocess=False feeds the cleaned cutout straight to the condition encoder
    (which only resizes); preprocess=True with pad_frac=0 runs the pipeline's
    preprocess_image (square crop exactly on the subject bbox + black
    composite); pad_frac>0 crops with that fractional margin instead."""
    def prep(im):
        if not preprocess:
            return im
        if pad_frac > 0:
            return _preprocess_padded(im, pad_frac)
        return pipe.preprocess_image(im)
    return {v: {k: t.to(device) for k, t in
                pipe.get_cond([prep(im)], resolution).items()}
            for v, im in imgs.items()}


def _sample_sparse_mv(pipe, s, conds, views, res, params, front_axis, bt):
    fm = pipe.models['sparse_structure_flow_model']
    reso, ch = fm.resolution, fm.in_channels
    noise = torch.randn(1, ch, reso, reso, reso).to(pipe.device)
    p = {**pipe.sparse_structure_sampler_params, **params}
    if pipe.low_vram:
        fm.to(pipe.device)
    z = s.sample(fm, noise, conds, views, front_axis=front_axis,
                 blend_temperature=bt, tqdm_desc="MV sparse structure",
                 **p).samples
    if pipe.low_vram:
        fm.cpu()
    dec = pipe.models['sparse_structure_decoder']
    if pipe.low_vram:
        dec.to(pipe.device)
    decoded = dec(z) > 0
    if pipe.low_vram:
        dec.cpu()
    if res != decoded.shape[2]:
        r = decoded.shape[2] // res
        decoded = torch.nn.functional.max_pool3d(decoded.float(), r, r, 0) > .5
    return torch.argwhere(decoded)[:, [0, 2, 3, 4]].int()


def _sample_shape_cascade_mv(pipe, s, lr_conds, hr_conds, views, fm_lr, fm_hr,
                             lr_res, hr_res, coords, params, max_tokens,
                             front_axis, bt):
    std = torch.tensor(pipe.shape_slat_normalization['std'])[None].to(
        pipe.device)
    mean = torch.tensor(pipe.shape_slat_normalization['mean'])[None].to(
        pipe.device)
    p = {**pipe.shape_slat_sampler_params, **params}
    noise = SparseTensor(feats=torch.randn(
        coords.shape[0], fm_lr.in_channels).to(pipe.device), coords=coords)
    if pipe.low_vram:
        fm_lr.to(pipe.device)
    slat = s.sample(fm_lr, noise, lr_conds, views, front_axis=front_axis,
                    blend_temperature=bt, tqdm_desc="MV shape SLat (512)",
                    **p).samples
    if pipe.low_vram:
        fm_lr.cpu()
    slat = slat * std + mean
    if pipe.low_vram:
        pipe.models['shape_slat_decoder'].to(pipe.device)
        pipe.models['shape_slat_decoder'].low_vram = True
    hr_coords = pipe.models['shape_slat_decoder'].upsample(
        slat, upsample_times=4)
    if pipe.low_vram:
        pipe.models['shape_slat_decoder'].cpu()
        pipe.models['shape_slat_decoder'].low_vram = False
    while True:
        q = torch.cat([hr_coords[:, :1],
                       ((hr_coords[:, 1:] + 0.5) / lr_res
                        * (hr_res // 16)).int()], dim=1)
        coords = q.unique(dim=0)
        if coords.shape[0] < max_tokens or hr_res == 1024:
            break
        hr_res -= 128
    noise = SparseTensor(feats=torch.randn(
        coords.shape[0], fm_hr.in_channels).to(pipe.device), coords=coords)
    if pipe.low_vram:
        fm_hr.to(pipe.device)
    slat = s.sample(fm_hr, noise, hr_conds, views, front_axis=front_axis,
                    blend_temperature=bt, tqdm_desc="MV shape SLat (%d)"
                    % hr_res, **p).samples
    if pipe.low_vram:
        fm_hr.cpu()
    slat = slat * std + mean
    return slat, hr_res


def _sample_shape_mv(pipe, s, conds, views, model, coords, params, front_axis,
                     bt):
    std = torch.tensor(pipe.shape_slat_normalization['std'])[None].to(
        pipe.device)
    mean = torch.tensor(pipe.shape_slat_normalization['mean'])[None].to(
        pipe.device)
    m = pipe.models[model]
    if pipe.low_vram:
        m.to(pipe.device)
    slat = s.sample(m, SparseTensor(feats=torch.randn(
        coords.shape[0], m.in_channels).to(pipe.device), coords=coords),
        conds, views, front_axis=front_axis, blend_temperature=bt,
        **{**pipe.shape_slat_sampler_params, **params}).samples
    if pipe.low_vram:
        m.cpu()
    return slat * std + mean


def _sample_tex_mv(pipe, s, conds, views, model, shape_slat, params, front_axis,
                   bt):
    std = torch.tensor(pipe.shape_slat_normalization['std'])[None].to(
        shape_slat.device)
    mean = torch.tensor(pipe.shape_slat_normalization['mean'])[None].to(
        shape_slat.device)
    shape_slat = (shape_slat - mean) / std
    fm = pipe.models[model]
    ch = fm.in_channels if isinstance(fm, torch.nn.Module) else fm[0].in_channels
    noise = shape_slat.replace(feats=torch.randn(
        shape_slat.coords.shape[0],
        ch - shape_slat.feats.shape[1]).to(pipe.device))
    p = {**pipe.tex_slat_sampler_params, **params}
    if pipe.low_vram:
        fm.to(pipe.device)
    slat = s.sample(fm, noise, conds, views, concat_cond=shape_slat,
                    front_axis=front_axis, blend_temperature=bt,
                    tqdm_desc="MV texture SLat", **p).samples
    if pipe.low_vram:
        fm.cpu()
    tstd = torch.tensor(pipe.tex_slat_normalization['std'])[None].to(
        slat.device)
    tmean = torch.tensor(pipe.tex_slat_normalization['mean'])[None].to(
        slat.device)
    return slat * tstd + tmean


def reconstruct(pipe, imgs, pipeline_type="1024_cascade", front_axis="z",
                blend_temperature=1.0, steps=12, preprocess=True,
                pad_frac=0.0, verbose=True):
    """Reconstruct ONE mesh from several already-cut-out views (RGBA PIL).

    imgs maps a canonical slot name in VIEW_SLOTS to the cutout for that view;
    at least 'front' is required. `pipeline_type` selects the detail lever
    ('512', '1024', '1024_cascade', '1536_cascade'). `preprocess`/`pad_frac`
    choose the per-view framing (_prep_conds). Returns the decoded mesh (a
    MeshWithVoxel) ready for trellis_photo_worker._export_mesh_glb.
    """
    views = [v for v in VIEW_SLOTS if v in imgs]
    if not views:
        raise ValueError("reconstruct needs at least one view")
    ss_res = {'512': 32, '1024': 64, '1024_cascade': 32,
              '1536_cascade': 32}[pipeline_type]

    sampler = MultiViewEulerSampler(sigma_min=1e-5, resolution=512)
    c512 = _prep_conds(pipe, imgs, 512, pipe.device, preprocess, pad_frac)
    if pipeline_type == '512':
        conds, c1024 = c512, None
    else:
        conds = c1024 = _prep_conds(pipe, imgs, 1024, pipe.device, preprocess,
                                    pad_frac)

    def use_res(model_name):
        r = getattr(pipe.models[model_name], 'resolution', None)
        sampler.resolution = int(r) if r else sampler.resolution

    t0 = time.time()
    use_res('sparse_structure_flow_model')
    coords = _sample_sparse_mv(pipe, sampler, c512, views, ss_res, {},
                               front_axis, blend_temperature)
    if pipeline_type == '512':
        use_res('shape_slat_flow_model_512')
        shape_slat = _sample_shape_mv(pipe, sampler, c512, views,
                                      'shape_slat_flow_model_512', coords,
                                      {'steps': steps}, front_axis,
                                      blend_temperature)
        res = 512
    elif pipeline_type == '1024':
        use_res('shape_slat_flow_model_1024')
        shape_slat = _sample_shape_mv(pipe, sampler, c1024, views,
                                      'shape_slat_flow_model_1024', coords,
                                      {'steps': steps}, front_axis,
                                      blend_temperature)
        res = 1024
    else:
        hr = 1024 if pipeline_type == '1024_cascade' else 1536
        use_res('shape_slat_flow_model_1024')
        shape_slat, res = _sample_shape_cascade_mv(
            pipe, sampler, c512, c1024, views,
            pipe.models['shape_slat_flow_model_512'],
            pipe.models['shape_slat_flow_model_1024'],
            512, hr, coords, {'steps': steps}, 49152, front_axis,
            blend_temperature)

    if verbose:
        print("[mv] shape done %.0fs res=%d" % (time.time() - t0, res),
              flush=True)
    tex_model = ('tex_slat_flow_model_512' if pipeline_type == '512'
                 else 'tex_slat_flow_model_1024')
    use_res(tex_model)
    tex_slat = _sample_tex_mv(pipe, sampler, conds, views, tex_model,
                              shape_slat, {'steps': steps}, front_axis,
                              blend_temperature)
    torch.cuda.empty_cache()
    mesh = pipe.decode_latent(shape_slat, tex_slat, res)[0]
    if verbose:
        print("[mv] decoded %.0fs" % (time.time() - t0), flush=True)
    return mesh
