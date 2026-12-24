# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Re-export the web asset from this .blend:  blender -b <file>.blend --python <this script>
Writes __ASSET_REL__ (relative to the .blend's folder) as glTF binary: every object (no lights: the page lights
itself), the cameras, materials and textures, and the animation sampled at every frame of the scene's frame range in
SCENE mode (one shared time base: the first frame of the range is t = 0, so objects that start moving later keep their
timing), +Y up."""
import os

import bpy

OUT = bpy.path.abspath("//__ASSET_REL__")
os.makedirs(os.path.dirname(OUT), exist_ok=True)
bpy.ops.export_scene.gltf(
    filepath=OUT, export_format="GLB", use_selection=False, export_yup=True,
    export_cameras=True, export_lights=False, export_apply=False,
    export_animations=True, export_animation_mode="SCENE", export_frame_range=True,
    export_force_sampling=True, export_anim_slide_to_zero=True)
print("wrote", OUT)
