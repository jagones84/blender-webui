"""Blender headless: import a TRELLIS.2 GLB, frame it, save .blend,
render render.png (Cycles, GPU OptiX). Args after --:
glb_path blend_path render_path. Called by trellis_photo_worker.py."""
import math
import sys

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
glb_path, blend_path, render_path = argv[0], argv[1], argv[2]

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb_path)

scene = bpy.context.scene
meshes = [o for o in scene.objects if o.type == "MESH"]
if not meshes:
    raise RuntimeError("no mesh imported from %s" % glb_path)

# Frame on the 1-99 percentile box of ALL mesh vertices (world space).
# A plain bound-box union is ruined by auxiliary geometry (a ground
# plane has few vertices but a huge extent); percentiles follow the
# dense subject instead. For a single-mesh TRELLIS output this is
# simply the mesh box, slightly inset.
import numpy as np

_pts = []
for o in meshes:
    vs = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
    o.data.vertices.foreach_get("co", vs)
    vs = vs.reshape(-1, 3)
    mw = np.array(o.matrix_world)
    _pts.append(vs @ mw[:3, :3].T + mw[:3, 3])
pts = np.concatenate(_pts) if len(_pts) > 1 else _pts[0]
mins = Vector(np.percentile(pts, 0.5, axis=0))
maxs = Vector(np.percentile(pts, 99.5, axis=0))
center = (mins + maxs) / 2.0
radius = max((maxs - mins).length / 2.0, 0.1)

cam_data = bpy.data.cameras.new("Camera")
cam = bpy.data.objects.new("Camera", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
direction = Vector((1.0, -1.4, 0.85)).normalized()
cam.location = center + direction * (radius * 2.9)
cam.rotation_euler = (center - cam.location).to_track_quat(
    "-Z", "Y").to_euler()
cam_data.clip_end = radius * 20.0

sun_data = bpy.data.lights.new("Sun", "SUN")
sun_data.energy = 3.0
sun = bpy.data.objects.new("Sun", sun_data)
sun.rotation_euler = (math.radians(55), math.radians(10),
                      math.radians(35))
scene.collection.objects.link(sun)

world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
bg.inputs[0].default_value = (0.92, 0.92, 0.92, 1.0)
bg.inputs[1].default_value = 1.0

bpy.ops.wm.save_as_mainfile(filepath=blend_path)

prefs = bpy.context.preferences.addons["cycles"].preferences
prefs.compute_device_type = "OPTIX"
prefs.get_devices()
for d in prefs.devices:
    d.use = d.type != "CPU"
scene.cycles.device = "GPU"
scene.cycles.samples = 64
scene.cycles.use_denoising = True
scene.render.engine = "CYCLES"
scene.render.resolution_x = 512
scene.render.resolution_y = 512
scene.render.filepath = render_path
scene.render.image_settings.file_format = "PNG"
bpy.ops.render.render(write_still=True)
print("TRELLIS_RENDER_OK", render_path)
