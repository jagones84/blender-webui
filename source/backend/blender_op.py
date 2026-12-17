#!/usr/bin/env python3
"""Blender Web UI v2 - bpy job runner.

Executed by the real Blender binary, headless:
  blender -b <current.blend> --python blender_op.py -- <job.json> <result.json>

Performs ONE generic operation on the working scene, saves the .blend,
re-exports the glTF viewport model (visible objects only, so viewport
visibility toggles / isolate are reflected in the web viewport) and writes
a JSON result with the full object list (the web Outliner state).
"""
import bpy
import json
import math
import os
import sys


# ---------------------------------------------------------------- state ---

def material_props(obj):
    if not obj.data or getattr(obj.data, "materials", None) is None:
        return None
    if not obj.data.materials or not obj.data.materials[0]:
        return None
    m = obj.data.materials[0]
    props = {"name": m.name,
             "color": [round(c, 3) for c in m.diffuse_color[:3]],
             "alpha": round(m.diffuse_color[3], 3)}
    bsdf = None
    if m.use_nodes and m.node_tree:
        bsdf = m.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        props["metallic"] = round(bsdf.inputs["Metallic"].default_value, 3)
        props["roughness"] = round(bsdf.inputs["Roughness"].default_value, 3)
        ec = bsdf.inputs["Emission Color"].default_value
        props["emission"] = [round(c, 3) for c in ec[:3]]
        props["emission_strength"] = round(
            bsdf.inputs["Emission Strength"].default_value, 3)
        props["alpha"] = round(bsdf.inputs["Alpha"].default_value, 3)
    return props


def state_dump():
    objs = []
    for o in bpy.context.scene.objects:
        objs.append({
            "name": o.name,
            "type": o.type,
            "location": [round(v, 3) for v in o.location],
            "rotation": [round(math.degrees(v), 1) for v in o.rotation_euler],
            "scale": [round(v, 3) for v in o.scale],
            "color": (material_props(o) or {}).get("color"),
            "material": material_props(o),
            "hide_viewport": bool(o.hide_viewport),
            "hide_render": bool(o.hide_render),
            "selected": bool(o.select_get()),
            "lens": (round(o.data.lens, 1) if o.type == "CAMERA" else None),
            "modifiers": [{"name": md.name, "type": md.type}
                          for md in getattr(o, "modifiers", [])],
        })
    active = bpy.context.view_layer.objects.active
    scene = bpy.context.scene
    world = None
    if scene.world:
        world = [round(c, 3) for c in scene.world.color[:3]]
    return {
        "objects": objs,
        "active": active.name if active else None,
        "object_count": len(objs),
        "engine": scene.render.engine,
        "samples_cycles": int(scene.cycles.samples) if hasattr(scene, "cycles") else None,
        "resolution": [scene.render.resolution_x, scene.render.resolution_y],
        "world_color": world,
        "film_transparent": bool(scene.render.film_transparent),
        # Animation range/fps: Render ▸ Render Animation and the timeline
        # scrub need them (Blender: scene.frame_start/frame_end/render.fps).
        "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end),
        "frame_current": int(scene.frame_current),
        "fps": int(scene.render.fps),
    }


def select_only(name):
    bpy.ops.object.select_all(action="DESELECT")
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError("object not found: %s" % name)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj


def export_glb(path):
    # Preserve the selection across the export: exporting needs a clean
    # deselect first, but the selection is scene state (the web Outliner
    # shows it and select_all ops persist it in the file). Without this,
    # state_dump after any mutating op would report everything deselected
    # (bug found in the 2026-12-17 audit, together with select_all not
    # persisting: see the select_all branch).
    _sel = [o.name for o in bpy.context.scene.objects if o.select_get()]
    _act = bpy.context.view_layer.objects.active
    _act = _act.name if _act else None
    bpy.ops.object.select_all(action="DESELECT")
    # use_visible: objects hidden in the viewport (eye off / isolated away)
    # are excluded from the web viewport model, coherent with the scene.
    # Safety net (bug found 2026-12-15): if EVERY mesh is hidden, use_visible
    # would export an empty 132-byte GLB and the web viewport would silently
    # show nothing while claiming the scene loaded. In that case ignore the
    # hiding and export everything, so the model can never vanish silently.
    # Render backdrops from photo->model builds — one huge flat plane
    # under a small model (e.g. "Ground" 40x40 under a 4-unit trimmer) —
    # are NOT part of the model: they exist so the Cycles render has a
    # studio floor. In the web viewer they dominate the framing and read
    # as a foreign white slab, so they are excluded from the VIEWPORT
    # export only (they stay in the .blend and in renders). Conservative
    # geometric rule: a mesh is a backdrop when its world bbox is flat
    # (thinnest side <= 1% of its horizontal extent) AND its horizontal
    # extent is >= 3x the largest horizontal extent of any non-flat
    # mesh. If every mesh is flat, nothing is excluded.
    _backdrop_hidden = []
    try:
        import mathutils

        def _wbbox(o):
            pts = [o.matrix_world @ mathutils.Vector(c) for c in o.bound_box]
            xs = [p.x for p in pts]; ys = [p.y for p in pts]; zs = [p.z for p in pts]
            return (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))

        def _hext(s):
            return max(s[0], s[1])

        def _flat(s):
            return _hext(s) > 0 and min(s) <= 0.01 * _hext(s)

        _sizes = {o.name: _wbbox(o)
                  for o in bpy.context.scene.objects if o.type == "MESH"}
        _solid_ext = 0.0
        for _s in _sizes.values():
            if not _flat(_s):
                _solid_ext = max(_solid_ext, _hext(_s))
        if _solid_ext > 0:
            for _n, _s in _sizes.items():
                if _flat(_s) and _hext(_s) >= 3.0 * _solid_ext:
                    _o = bpy.data.objects.get(_n)
                    if _o is not None and not _o.hide_viewport:
                        _o.hide_viewport = True
                        _backdrop_hidden.append(_o)
    except Exception:
        for _o in _backdrop_hidden:
            _o.hide_viewport = False
        _backdrop_hidden = []
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    any_visible = False
    for o in meshes:
        try:
            if o.visible_get():
                any_visible = True
                break
        except Exception:
            if not o.hide_viewport:
                any_visible = True
                break
    # Atomic write: export to a temp file and rename, so a concurrent
    # /files/current.glb read can never fetch a truncated GLB.
    tmp_path = path + ".tmp.glb"
    # export_apply=True: the viewport model must look like the render.
    # With the exporter default (False) unapplied modifiers — e.g. the
    # BEVEL on every part of a photo->model build — vanish from the
    # viewport, which showed sharp blocks while the render was beveled
    # (bug 2026-12-17). Export-time evaluation only: the .blend and its
    # modifiers are not touched.
    bpy.ops.export_scene.gltf(filepath=tmp_path, export_format="GLB",
                              use_visible=any_visible, export_apply=True)
    os.replace(tmp_path, path)
    for _name in _sel:
        _o = bpy.data.objects.get(_name)
        if _o is not None:
            _o.select_set(True)
    if _act and bpy.data.objects.get(_act) is not None:
        bpy.context.view_layer.objects.active = bpy.data.objects[_act]
    for _o in _backdrop_hidden:
        _o.hide_viewport = False


# -------------------------------------------------------------- materials ---

def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def get_or_create_material(obj):
    if not obj.data or getattr(obj.data, "materials", None) is None:
        raise ValueError("object has no material slots: %s" % obj.name)
    if obj.data.materials and obj.data.materials[0]:
        return obj.data.materials[0]
    mat = bpy.data.materials.new(name="WebUI_Material")
    if len(obj.data.materials):
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)
    if not mat.use_nodes:
        mat.use_nodes = True
    return mat


def apply_material(obj, p):
    mat = get_or_create_material(obj)
    bsdf = None
    if mat.use_nodes and mat.node_tree:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if "color" in p and p["color"]:
        r, g, b = hex_to_rgb(p["color"])
        a = float(p.get("alpha", mat.diffuse_color[3]))
        mat.diffuse_color = (r, g, b, a)
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (r, g, b, 1.0)
    if bsdf:
        if "metallic" in p:
            bsdf.inputs["Metallic"].default_value = float(p["metallic"])
        if "roughness" in p:
            bsdf.inputs["Roughness"].default_value = float(p["roughness"])
        if "emission" in p and p["emission"]:
            r, g, b = hex_to_rgb(p["emission"])
            bsdf.inputs["Emission Color"].default_value = (r, g, b, 1.0)
        if "emission_strength" in p:
            bsdf.inputs["Emission Strength"].default_value = float(
                p["emission_strength"])
        if "alpha" in p:
            a = float(p["alpha"])
            bsdf.inputs["Alpha"].default_value = a
            mat.diffuse_color[3] = a
            if a < 1.0:
                try:
                    mat.surface_render_method = "DITHERED"
                except Exception:
                    try:
                        mat.blend_method = "BLEND"
                    except Exception:
                        pass
    return mat.name


# ---------------------------------------------------------------- render ----

def ensure_render_setup(scene):
    """Imported scenes may lack camera/lights: add neutral ones for render."""
    if not any(o.type == "CAMERA" for o in scene.objects):
        cam_data = bpy.data.cameras.new("WebUI_Camera")
        cam = bpy.data.objects.new("WebUI_Camera", cam_data)
        scene.collection.objects.link(cam)
        cam.location = (14, -14, 9)
        direction = -cam.location
        cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        scene.camera = cam
    elif scene.camera is None:
        scene.camera = next(o for o in scene.objects if o.type == "CAMERA")
    if not any(o.type == "LIGHT" for o in scene.objects):
        ld = bpy.data.lights.new("WebUI_Sun", "SUN")
        lo = bpy.data.objects.new("WebUI_Sun", ld)
        scene.collection.objects.link(lo)
        lo.rotation_euler = (math.radians(55), 0, math.radians(35))


def setup_cycles_gpu(scene):
    prefs = bpy.context.preferences
    cycles_prefs = prefs.addons["cycles"].preferences
    device_used = "CPU"
    for dtype in ("OPTIX", "CUDA"):
        try:
            cycles_prefs.compute_device_type = dtype
            cycles_prefs.get_devices()
            gpus = [d for d in cycles_prefs.devices if d.type == dtype]
            if gpus:
                for d in cycles_prefs.devices:
                    d.use = (d.type == dtype)
                device_used = dtype
                break
        except Exception:
            continue
    scene.cycles.device = "GPU" if device_used != "CPU" else "CPU"
    return device_used, [d.name for d in cycles_prefs.devices if d.use]


def apply_render_params(scene, p):
    engine = p.get("engine") or scene.render.engine
    if engine in ("CYCLES", "BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        # Blender 5.3 enum is back to plain BLENDER_EEVEE (no _NEXT)
        scene.render.engine = "BLENDER_EEVEE" if engine.startswith(
            "BLENDER_EEVEE") else "CYCLES"
    if "samples" in p:
        s = int(p["samples"])
        scene.cycles.samples = s
        try:
            scene.eevee.taa_render_samples = s
        except Exception:
            pass
    if "width" in p:
        scene.render.resolution_x = int(p["width"])
    if "height" in p:
        scene.render.resolution_y = int(p["height"])
    scene.render.resolution_percentage = 100
    if "world_color" in p and p["world_color"]:
        if scene.world is None:
            scene.world = bpy.data.worlds.new("WebUI_World")
        scene.world.color = hex_to_rgb(p["world_color"])
        if scene.world.use_nodes:
            bg = scene.world.node_tree.nodes.get("Background")
            if bg:
                bg.inputs[0].default_value = (
                    *hex_to_rgb(p["world_color"]), 1.0)
    if "film_transparent" in p:
        scene.render.film_transparent = bool(p["film_transparent"])


def do_render(p, runtime_dir, out_name="render.png"):
    scene = bpy.context.scene
    ensure_render_setup(scene)
    apply_render_params(scene, p)
    device_used, gpu_names = "n/a (Eevee GPU via OpenGL/Vulkan)", []
    if scene.render.engine == "CYCLES":
        device_used, gpu_names = setup_cycles_gpu(scene)
        scene.cycles.use_denoising = True
    out = os.path.join(runtime_dir, out_name)
    scene.render.filepath = out
    scene.render.image_settings.file_format = "PNG"
    bpy.ops.render.render(write_still=True)
    return {"render_path": out, "engine": scene.render.engine,
            "device_type": device_used, "gpu_devices": gpu_names,
            "resolution": [scene.render.resolution_x,
                           scene.render.resolution_y]}


# One click of "Render Animation" must never launch an unbounded job: the
# frame range is clamped to this many frames. Blender renders the whole
# range, but the Web UI runs one headless Blender per action, so it bounds
# the job (2 s at 24 fps) and says so in the status line.
ANIM_MAX_FRAMES = 24


def do_render_animation(p, runtime_dir):
    """Render the active scene's animation (Blender: Render ▸ Render
    Animation, Ctrl-F12). Frames are written as a PNG sequence under
    outputs/anim/ so the Web UI can play them back (View Animation)."""
    import glob
    scene = bpy.context.scene
    ensure_render_setup(scene)
    apply_render_params(scene, p)
    device_used, gpu_names = "n/a (Eevee GPU via OpenGL/Vulkan)", []
    if scene.render.engine == "CYCLES":
        device_used, gpu_names = setup_cycles_gpu(scene)
        scene.cycles.use_denoising = True
    f0 = int(p.get("frame_start") or scene.frame_start)
    f1 = int(p.get("frame_end") or scene.frame_end)
    if f1 < f0:
        f1 = f0
    try:
        max_frames = max(1, int(p.get("max_frames") or ANIM_MAX_FRAMES))
    except (TypeError, ValueError):
        max_frames = ANIM_MAX_FRAMES
    clamped = (f1 - f0 + 1) > max_frames
    if clamped:
        f1 = f0 + max_frames - 1
    scene.frame_start, scene.frame_end = f0, f1
    outdir = os.path.join(runtime_dir, "anim")
    os.makedirs(outdir, exist_ok=True)
    for old in glob.glob(os.path.join(outdir, "frame_*.png")):
        try:
            os.remove(old)
        except OSError:
            pass
    scene.render.filepath = os.path.join(outdir, "frame_")
    scene.render.image_settings.file_format = "PNG"
    bpy.ops.render.render(animation=True)
    frames = sorted(os.path.basename(x)
                    for x in glob.glob(os.path.join(outdir, "frame_*.png")))
    info = {"frames": frames, "count": len(frames),
            "frame_start": f0, "frame_end": f1, "clamped": clamped,
            "max_frames": max_frames, "fps": int(scene.render.fps),
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x,
                           scene.render.resolution_y]}
    # Persisted so the sequence survives a page reload (GET /api/anim reads
    # it): View Animation plays the last really rendered sequence.
    with open(os.path.join(outdir, "info.json"), "w") as f:
        json.dump(info, f)
    info["anim_dir"] = outdir
    info["device_type"] = device_used
    info["gpu_devices"] = gpu_names
    return info


def do_render_audio(p, runtime_dir):
    """Blender: Render ▸ Render Audio — "Mix the scene's audio to a sound
    file". Real mixdown via bpy; honest error when the scene carries no
    audio (a plain 3D scene has none)."""
    scene = bpy.context.scene
    seq = getattr(scene, "sequence_editor", None)
    has_sound = False
    if seq is not None:
        try:
            has_sound = any(s.type == "SOUND" for s in seq.sequences)
        except Exception:
            has_sound = False
    if not has_sound:
        raise ValueError("nessun audio nella scena: il Video Sequencer non "
                         "contiene suoni da mixare")
    out = os.path.join(runtime_dir, "scene_audio.wav")
    bpy.ops.sound.mixdown(filepath=out, container="WAV", codec="PCM")
    return {"audio_path": out, "file": os.path.basename(out)}


def do_snapshot(p, runtime_dir):
    """Render one still from a canonical viewpoint (front/top/right/persp)."""
    scene = bpy.context.scene
    ensure_render_setup(scene)
    # world-space bounding box of renderable objects
    import mathutils
    mins = mathutils.Vector((1e9, 1e9, 1e9))
    maxs = mathutils.Vector((-1e9, -1e9, -1e9))
    found = False
    for o in scene.objects:
        if o.type in ("MESH", "CURVE", "FONT", "SURFACE", "META") \
                and not o.hide_render:
            for corner in o.bound_box:
                w = o.matrix_world @ mathutils.Vector(corner)
                mins = mathutils.Vector(map(min, mins, w))
                maxs = mathutils.Vector(map(max, maxs, w))
                found = True
    if not found:
        raise ValueError("no renderable geometry for snapshot")
    center = (mins + maxs) / 2.0
    size = (maxs - mins)
    maxdim = max(size) if max(size) > 0 else 10.0
    view = p.get("view", "persp")
    cam_data = bpy.data.cameras.new("WebUI_SnapCam")
    cam = bpy.data.objects.new("WebUI_SnapCam", cam_data)
    scene.collection.objects.link(cam)
    dist = maxdim * 2.2
    if view == "top":
        cam.location = center + mathutils.Vector((0, 0, dist))
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = maxdim * 1.15
    elif view == "front":
        cam.location = center + mathutils.Vector((0, -dist, 0))
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = maxdim * 1.15
    elif view == "right":
        cam.location = center + mathutils.Vector((dist, 0, 0))
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = maxdim * 1.15
    else:  # persp: same 3/4 direction as the default WebUI camera
        cam.location = center + mathutils.Vector(
            (maxdim * 0.9, -maxdim * 0.9, maxdim * 0.6))
    direction = center - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    if view == "top":
        cam.rotation_euler = mathutils.Vector(
            (0.0, -1.0, 0.0)).to_track_quat("-Z", "Y").to_euler() \
            if False else cam.rotation_euler
        # looking straight down: up vector ambiguity -> rotate 180 around Z
        # is handled by track quat with Y up; keep default result.
    old_cam = scene.camera
    scene.camera = cam
    try:
        res = do_render(p, runtime_dir, out_name="snapshot.png")
    finally:
        scene.camera = old_cam
        bpy.data.objects.remove(cam, do_unlink=True)
        bpy.data.cameras.remove(cam_data)
    res["view"] = view
    return res


# -------------------------------------------------------------- modifiers ---

def add_modifier(obj, p):
    mtype = p["mtype"]
    md = obj.modifiers.new(name=mtype.title().replace("_", " "), type=mtype)
    mp = p.get("params", {})
    if mtype == "BEVEL":
        if "width" in mp:
            md.width = float(mp["width"])
        if "segments" in mp:
            md.segments = int(mp["segments"])
    elif mtype == "SUBSURF":
        if "levels" in mp:
            md.levels = int(mp["levels"])
            md.render_levels = int(mp["levels"])
    elif mtype == "MIRROR":
        axis = mp.get("axis", "X")
        for i, a in enumerate("XYZ"):
            md.use_axis[i] = (a == axis)
    elif mtype == "ARRAY":
        if "count" in mp:
            md.count = int(mp["count"])
        off = mp.get("offset", [1.2, 0.0, 0.0])
        md.relative_offset_displace = tuple(float(v) for v in off)
    elif mtype == "SOLIDIFY":
        if "thickness" in mp:
            md.thickness = float(mp["thickness"])
        if "offset" in mp:
            md.offset = float(mp["offset"])
    elif mtype == "DECIMATE":
        if "ratio" in mp:
            md.ratio = max(0.0, min(1.0, float(mp["ratio"])))
    return md.name


# ------------------------------------------------------------------ main ----

MUTATING_HINT = True  # server decides snapshots; every op below that sets
                      # changed=True is persisted + re-exported


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    job_path, result_path = argv[0], argv[1]
    with open(job_path) as f:
        job = json.load(f)
    op = job.get("op")
    p = job.get("params", {})
    runtime_dir = os.path.dirname(os.path.abspath(job_path))
    outputs_dir = job.get("outputs_dir") or runtime_dir
    current_blend = bpy.data.filepath
    result = {"ok": True, "op": op}
    changed = False
    try:
        if op == "state":
            pass
        elif op == "export":
            export_glb(os.path.join(outputs_dir, "current.glb"))
        elif op == "open_scene":
            src = p["path"]
            bpy.ops.wm.open_mainfile(filepath=src)
            changed = True
            result["opened"] = src
        elif op == "import_file":
            src = p["path"]
            ext = os.path.splitext(src)[1].lower()
            # Opening a model file must show THAT model. The server
            # prepares the working scene from the default scene (Osprey)
            # before an import, and until 2026-12-17 the file was simply
            # ADDED to it: opening the trimmer .glb showed the Osprey
            # with the trimmer inside (164 objects instead of 30).
            # Empty the scene first — objects only: scene settings and
            # world of the base scene are kept on purpose (they give
            # imported files render settings/camera service defaults).
            bpy.ops.object.select_all(action="SELECT")
            bpy.ops.object.delete()
            before = set()
            if ext in (".glb", ".gltf"):
                bpy.ops.import_scene.gltf(filepath=src)
            elif ext == ".obj":
                bpy.ops.wm.obj_import(filepath=src)
            elif ext == ".stl":
                try:
                    bpy.ops.wm.stl_import(filepath=src)
                except AttributeError:
                    bpy.ops.import_mesh.stl(filepath=src)
            else:
                raise ValueError("unsupported import format: %s" % ext)
            result["imported_objects"] = [
                o.name for o in bpy.context.scene.objects
                if o.name not in before]
            changed = True
        elif op == "add_primitive":
            kind = p["kind"]
            loc = tuple(p.get("location", [0, 0, 0]))
            if kind == "cube":
                bpy.ops.mesh.primitive_cube_add(location=loc)
            elif kind == "uv_sphere":
                bpy.ops.mesh.primitive_uv_sphere_add(location=loc)
            elif kind == "ico_sphere":
                bpy.ops.mesh.primitive_ico_sphere_add(location=loc)
            elif kind == "cylinder":
                bpy.ops.mesh.primitive_cylinder_add(location=loc)
            elif kind == "cone":
                bpy.ops.mesh.primitive_cone_add(location=loc)
            elif kind == "plane":
                bpy.ops.mesh.primitive_plane_add(location=loc)
            elif kind == "torus":
                bpy.ops.mesh.primitive_torus_add(location=loc)
            elif kind == "grid":
                bpy.ops.mesh.primitive_grid_add(location=loc)
            elif kind == "monkey":
                bpy.ops.mesh.primitive_monkey_add(location=loc)
            elif kind == "text":
                bpy.ops.object.text_add(location=loc)
                bpy.context.object.data.body = p.get("text", "Text")
            elif kind == "empty":
                bpy.ops.object.empty_add(type="PLAIN_AXES", location=loc)
            elif kind == "camera":
                bpy.ops.object.camera_add(location=loc)
            elif kind in ("light_point", "light_sun", "light_spot",
                          "light_area"):
                bpy.ops.object.light_add(
                    type=kind.split("_", 1)[1].upper(), location=loc)
            else:
                raise ValueError("unknown primitive: %s" % kind)
            result["created"] = bpy.context.object.name
            changed = True
        elif op == "select":
            select_only(p["name"])
        elif op == "select_all":
            action = p.get("action", "DESELECT")
            if action not in ("SELECT", "DESELECT", "INVERT"):
                raise ValueError("bad select action: %s" % action)
            bpy.ops.object.select_all(action=action)
            # La selezione deve persistere nel working.blend: ogni job bpy
            # riparte dal file, senza changed=True l'effetto svanirebbe al
            # job successivo (bug trovato nell'audit 2026-12-17: Inverti
            # sembrava non fare nulla perche' ripartiva dalla selezione
            # vecchia salvata nel file).
            changed = True
        elif op == "transform":
            obj = select_only(p["name"])
            if "location" in p:
                obj.location = p["location"]
            if "rotation" in p:
                obj.rotation_euler = [math.radians(v) for v in p["rotation"]]
            if "scale" in p:
                obj.scale = p["scale"]
            changed = True
        elif op == "rename":
            obj = select_only(p["name"])
            obj.name = p["new_name"]
            result["created"] = obj.name
            changed = True
        elif op == "duplicate":
            select_only(p["name"])
            bpy.ops.object.duplicate()
            result["created"] = bpy.context.object.name
            changed = True
        elif op == "delete":
            select_only(p["name"])
            bpy.ops.object.delete()
            changed = True
        elif op == "apply_transform":
            obj = select_only(p["name"])
            bpy.ops.object.transform_apply(
                location=bool(p.get("location", False)),
                rotation=bool(p.get("rotation", False)),
                scale=bool(p.get("scale", False)))
            changed = True
        elif op == "clear_transform":
            obj = select_only(p["name"])
            what = p.get("what", "all")
            if what in ("location", "all"):
                obj.location = (0.0, 0.0, 0.0)
            if what in ("rotation", "all"):
                obj.rotation_euler = (0.0, 0.0, 0.0)
            if what in ("scale", "all"):
                obj.scale = (1.0, 1.0, 1.0)
            changed = True
        elif op == "shade":
            obj = select_only(p["name"])
            if obj.type != "MESH":
                raise ValueError("shade applies to meshes only")
            smooth = p.get("mode", "smooth") == "smooth"
            for poly in obj.data.polygons:
                poly.use_smooth = smooth
            changed = True
        elif op == "origin_to_geometry":
            select_only(p["name"])
            bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY",
                                      center="BOUNDS")
            changed = True
        elif op == "set_color":  # v1 compatibility
            obj = select_only(p["name"])
            result["material"] = apply_material(obj, {"color": p["color"]})
            changed = True
        elif op == "set_material":
            obj = select_only(p["name"])
            result["material"] = apply_material(obj, p)
            changed = True
        elif op == "add_modifier":
            obj = select_only(p["name"])
            result["modifier"] = add_modifier(obj, p)
            changed = True
        elif op == "apply_modifier":
            obj = select_only(p["name"])
            bpy.ops.object.modifier_apply(modifier=p["modifier"])
            changed = True
        elif op == "remove_modifier":
            obj = select_only(p["name"])
            bpy.ops.object.modifier_remove(modifier=p["modifier"])
            changed = True
        elif op == "set_visibility":
            obj = bpy.data.objects.get(p["name"])
            if obj is None:
                raise ValueError("object not found: %s" % p["name"])
            if "hide_viewport" in p:
                obj.hide_viewport = bool(p["hide_viewport"])
            if "hide_render" in p:
                obj.hide_render = bool(p["hide_render"])
            changed = True
        elif op == "isolate":
            target = bpy.data.objects.get(p["name"])
            if target is None:
                raise ValueError("object not found: %s" % p["name"])
            for o in bpy.context.scene.objects:
                if o is target:
                    o.hide_viewport = False
                    o.hide_render = False
                elif o.type in ("LIGHT", "CAMERA"):
                    # keep lights/camera functional: isolating the subject
                    # must not black out the render
                    continue
                else:
                    o.hide_viewport = True
                    o.hide_render = True
            result["isolated"] = target.name
            changed = True
        elif op == "show_all":
            for o in bpy.context.scene.objects:
                o.hide_viewport = False
                o.hide_render = False
            changed = True
        elif op == "set_world":
            scene = bpy.context.scene
            if "color" in p and p["color"]:
                if scene.world is None:
                    scene.world = bpy.data.worlds.new("WebUI_World")
                scene.world.color = hex_to_rgb(p["color"])
                if scene.world.use_nodes:
                    bg = scene.world.node_tree.nodes.get("Background")
                    if bg:
                        bg.inputs[0].default_value = (
                            *hex_to_rgb(p["color"]), 1.0)
            if "film_transparent" in p:
                scene.render.film_transparent = bool(p["film_transparent"])
            changed = True
        elif op == "set_render_settings":
            apply_render_params(bpy.context.scene, p)
            changed = True
        elif op == "render":
            result.update(do_render(p, outputs_dir))
        elif op == "render_animation":
            result.update(do_render_animation(p, outputs_dir))
        elif op == "render_audio":
            result.update(do_render_audio(p, outputs_dir))
        elif op == "snapshot":
            result.update(do_snapshot(p, outputs_dir))
        elif op == "save_copy":
            bpy.ops.wm.save_as_mainfile(filepath=p["path"])
            result["saved"] = p["path"]
            bpy.ops.wm.open_mainfile(filepath=current_blend)
        elif op == "new_scene":
            # File > New (Ctrl+N): load the startup file, exactly like
            # Blender's New. The working file stays data/current.blend.
            bpy.ops.wm.read_homefile()
            changed = True
        elif op == "batch_rename":
            # Edit > Batch Rename: plain find/replace over every object
            # name. Blender's own Batch Rename has more modes; this is the
            # honest, reproducible subset (no fake modes in the UI).
            find = p.get("find", "")
            if not find:
                raise ValueError("batch_rename needs a non-empty 'find'")
            repl = p.get("replace", "")
            renamed = 0
            for o in list(bpy.data.objects):
                if find in o.name:
                    o.name = o.name.replace(find, repl)
                    renamed += 1
            result["renamed"] = renamed
            changed = True
        elif op == "save":
            # Explicit Save (header "Salva" button / File menu): persist the
            # working scene to data/current.blend and confirm with a
            # timestamp. Ops already auto-save on change; this gives the
            # user a visible, deliberate save point.
            import datetime
            bpy.ops.wm.save_mainfile(filepath=current_blend)
            result["saved"] = current_blend
            result["saved_at"] = datetime.datetime.now().strftime("%H:%M:%S")
        else:
            raise ValueError("unknown op: %s" % op)

        if changed:
            bpy.ops.wm.save_mainfile(filepath=current_blend)
            export_glb(os.path.join(outputs_dir, "current.glb"))
        result["state"] = state_dump()
    except Exception as e:
        result = {"ok": False, "op": op, "error": "%s: %s" % (type(e).__name__, e)}
    with open(result_path, "w") as f:
        json.dump(result, f)


main()
