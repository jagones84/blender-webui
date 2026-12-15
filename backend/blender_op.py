#!/usr/bin/env python3
"""Blender Web UI - bpy job runner.

Executed by the real Blender binary, headless:
  blender -b <current.blend> --python blender_op.py -- <job.json> <result.json>

Performs ONE generic operation on the working scene, saves the .blend,
re-exports the glTF viewport model when the scene changed, and writes a
JSON result with the full object list (the web Outliner state).
"""
import bpy
import json
import math
import os
import sys


def state_dump():
    objs = []
    for o in bpy.context.scene.objects:
        color = None
        if o.type == "MESH" and o.data and o.data.materials:
            m = o.data.materials[0]
            if m:
                color = [round(c, 3) for c in m.diffuse_color[:3]]
        objs.append({
            "name": o.name,
            "type": o.type,
            "location": [round(v, 3) for v in o.location],
            "rotation": [round(math.degrees(v), 1) for v in o.rotation_euler],
            "scale": [round(v, 3) for v in o.scale],
            "color": color,
        })
    active = bpy.context.view_layer.objects.active
    return {
        "objects": objs,
        "active": active.name if active else None,
        "object_count": len(objs),
        "engine": bpy.context.scene.render.engine,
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
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB")


def ensure_render_setup(scene):
    """Imported scenes may lack camera/lights: add neutral ones for render."""
    if not any(o.type == "CAMERA" for o in scene.objects):
        cam_data = bpy.data.cameras.new("WebUI_Camera")
        cam = bpy.data.objects.new("WebUI_Camera", cam_data)
        scene.collection.objects.link(cam)
        cam.location = (14, -14, 9)
        # point at origin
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


def do_render(params, runtime_dir):
    scene = bpy.context.scene
    ensure_render_setup(scene)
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
                    d.use = d.type in (dtype, "CPU") and d.type == dtype
                device_used = dtype
                break
        except Exception:
            continue
    scene.render.engine = "CYCLES"
    scene.cycles.device = "GPU" if device_used != "CPU" else "CPU"
    scene.cycles.samples = int(params.get("samples", 64))
    scene.cycles.use_denoising = True
    scene.render.resolution_x = int(params.get("width", 960))
    scene.render.resolution_y = int(params.get("height", 540))
    scene.render.resolution_percentage = 100
    out = os.path.join(runtime_dir, "render.png")
    scene.render.filepath = out
    bpy.ops.render.render(write_still=True)
    gpu_names = [d.name for d in cycles_prefs.devices if d.use]
    return {"render_path": out, "device_type": device_used, "gpu_devices": gpu_names}


def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def set_color(obj, hexcolor):
    r, g, b = hex_to_rgb(hexcolor)
    mat = None
    if obj.data and getattr(obj.data, "materials", None) is not None:
        if obj.data.materials and obj.data.materials[0]:
            mat = obj.data.materials[0]
        else:
            mat = bpy.data.materials.new(name="WebUI_Material")
            if obj.data.materials:
                obj.data.materials[0] = mat
            else:
                obj.data.materials.append(mat)
    if mat is None:
        raise ValueError("object has no material slot: %s" % obj.name)
    mat.diffuse_color = (r, g, b, 1.0)
    if mat.use_nodes:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (r, g, b, 1.0)
    return mat.name


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    job_path, result_path = argv[0], argv[1]
    with open(job_path) as f:
        job = json.load(f)
    op = job.get("op")
    p = job.get("params", {})
    runtime_dir = os.path.dirname(os.path.abspath(job_path))
    current_blend = bpy.data.filepath
    result = {"ok": True, "op": op}
    changed = False
    try:
        if op == "state":
            pass
        elif op == "export":
            export_glb(os.path.join(runtime_dir, "current.glb"))
        elif op == "open_scene":
            src = p["path"]
            bpy.ops.wm.open_mainfile(filepath=src)
            changed = True
            result["opened"] = src
        elif op == "import_file":
            src = p["path"]
            ext = os.path.splitext(src)[1].lower()
            before = set(o.name for o in bpy.context.scene.objects)
            if ext == ".glb" or ext == ".gltf":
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
            new = [o.name for o in bpy.context.scene.objects if o.name not in before]
            result["imported_objects"] = new
            changed = True
        elif op == "add_primitive":
            kind = p["kind"]
            loc = tuple(p.get("location", [0, 0, 0]))
            if kind == "cube":
                bpy.ops.mesh.primitive_cube_add(location=loc)
            elif kind == "sphere":
                bpy.ops.mesh.primitive_uv_sphere_add(location=loc)
            elif kind == "cylinder":
                bpy.ops.mesh.primitive_cylinder_add(location=loc)
            elif kind == "plane":
                bpy.ops.mesh.primitive_plane_add(location=loc)
            elif kind == "cone":
                bpy.ops.mesh.primitive_cone_add(location=loc)
            elif kind == "text":
                bpy.ops.object.text_add(location=loc)
                bpy.context.object.data.body = p.get("text", "Text")
            else:
                raise ValueError("unknown primitive: %s" % kind)
            result["created"] = bpy.context.object.name
            changed = True
        elif op == "select":
            select_only(p["name"])
        elif op == "transform":
            obj = select_only(p["name"])
            if "location" in p:
                obj.location = p["location"]
            if "rotation" in p:
                obj.rotation_euler = [math.radians(v) for v in p["rotation"]]
            if "scale" in p:
                obj.scale = p["scale"]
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
        elif op == "set_color":
            obj = select_only(p["name"])
            result["material"] = set_color(obj, p["color"])
            changed = True
        elif op == "render":
            result.update(do_render(p, runtime_dir))
        elif op == "save_copy":
            bpy.ops.wm.save_as_mainfile(filepath=p["path"])
            result["saved"] = p["path"]
            # keep editing the working copy afterwards
            bpy.ops.wm.open_mainfile(filepath=current_blend)
        else:
            raise ValueError("unknown op: %s" % op)

        if changed:
            bpy.ops.wm.save_mainfile(filepath=current_blend)
            export_glb(os.path.join(runtime_dir, "current.glb"))
        result["state"] = state_dump()
    except Exception as e:
        result = {"ok": False, "op": op, "error": "%s: %s" % (type(e).__name__, e)}
    with open(result_path, "w") as f:
        json.dump(result, f)


main()
