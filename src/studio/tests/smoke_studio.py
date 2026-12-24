# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""SoL-Studio server self-test (no model): starts server/studio_mcp.py over stdio with the official MCP client, checks that
tools/list equals schema/studio_tools.json and exercises every adapter once on a throwaway workspace.

usage: python3 tests/smoke_studio.py [<out.json>]
env: as the bridge passes it (STUDIO_BLENDER, STUDIO_NODE, STUDIO_MJ_PYTHON, PLAYWRIGHT_BROWSERS_PATH, NODE_PATH, MUJOCO_GL...)
"""
import asyncio
import base64
import hashlib
import io
import json
import os
import sys
import time
import tempfile
from pathlib import Path

from PIL import Image

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = os.path.dirname(os.path.abspath(__file__))
REL = os.path.dirname(HERE)
run = Path(REL, '.local', 'smoke')
run.mkdir(exist_ok=True, parents=True)
scratch = Path(tempfile.mkdtemp(dir=run))
WS, OUT = str(scratch / 'workspace'), os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else str(scratch / 'result.json')
print(f'Smoke report: {OUT}', flush=True)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
os.makedirs(WS, exist_ok=True)
os.makedirs(os.path.join(WS, 'outputs'), exist_ok=True)
open(os.path.join(WS, 'outputs/page.html'), 'w').write("""<!doctype html><html><body style="margin:0"><canvas id=c width=320 height=200></canvas><script>
const c=document.getElementById('c'),g=c.getContext('2d');window.cameraNames=['main'];
window.renderAt=(t,cam)=>{g.fillStyle='#fff';g.fillRect(0,0,320,200);g.fillStyle='#2a6';g.fillRect(20+60*t,80,40,40);};
window.renderAt(0);</script></body></html>""")
os.makedirs(os.path.join(WS, 'outputs/phys/inputs'), exist_ok=True)
open(os.path.join(WS, 'outputs/phys/world.py'), 'w').write('''import mujoco
XML = """<mujoco><option timestep="0.002"/><worldbody><light pos="0 0 3"/><geom type="plane" size="3 3 .1" rgba=".8 .8 .8 1"/>
<camera name="video" pos="0 -4 1.5" xyaxes="1 0 0 0 0.35 1"/>
<body name="ball" pos="0 0 1"><freejoint/><geom type="sphere" size=".15" rgba="1 .2 .2 1"/></body>
<body name="hand" mocap="true" pos="-1 0 .3"><geom type="box" size=".1 .1 .1" rgba=".2 .2 1 1" contype="0" conaffinity="0"/></body>
</worldbody></mujoco>"""
class W:
    def __init__(self):
        self.model = mujoco.MjModel.from_xml_string(XML)
        self.data = mujoco.MjData(self.model)
        # make_world owns the initial state. Resolve camera and geom poses at
        # t=0 without advancing the simulation or changing the replay contract.
        mujoco.mj_forward(self.model, self.data)
    def apply_input(self, name, value):
        self.data.mocap_pos[0] = value
def make_world(seed=0):
    return W()
''')
open(os.path.join(WS, 'outputs/phys/inputs/default.json'), 'w').write(json.dumps({'actions': [{'t': 0.5, 'name': 'hand_target', 'value': [1, 0, 0.3]}]}))

CASES = [
    ('blender_build_look', 'blender', {'code': "import bpy\nbpy.ops.wm.read_factory_settings(use_empty=True)\n"
        "bpy.ops.mesh.primitive_cube_add(location=(0,0,0.5))\nbpy.ops.mesh.primitive_plane_add(size=8)\n"
        "c=bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'));bpy.context.scene.collection.objects.link(c)\n"
        "c.location=(5,-5,4);c.rotation_euler=(1.05,0,0.785);bpy.context.scene.camera=c\n"
        "bpy.context.scene.render.resolution_x, bpy.context.scene.render.resolution_y = 854, 480\n"
        "bpy.ops.wm.save_as_mainfile(filepath='work/smoke.blend')\n"
        "bpy.ops.export_scene.gltf(filepath='outputs/scene.glb', export_cameras=False)\nprint('built')",
        'look': {'times': [0, 1], 'camera': 'Cam'}}, 1),
    ('blender_glb_camera_path', 'blender', {'code': '', 'file': 'outputs/scene.glb',
        'look': {'times': [0, 0.5], 'camera': 'outputs/camera_path.json'}}, 1),
    ('blender_bad_camera', 'blender', {'code': '', 'look': {'times': [0], 'camera': 'Nope'}}, 0),
    ('web_screenshot', 'web', {'path': 'outputs/page.html', 'look': True}, 1),
    ('web_timed', 'web', {'path': 'outputs/page.html', 'look': {'times': [0, 1, 2], 'camera': 'main'}}, 1),
    ('mujoco_world_look', 'mujoco', {'model': 'outputs/phys/world.py', 'code': 'print(model.nbody, world is not None)',
        'look': {'times': [0, 0.5, 1.0]}}, 1),
    ('mujoco_free_cam', 'mujoco', {'look': {'times': [0.2], 'camera': 'free', 'size': [320, 240]}}, 1),
    ('schema_reject', 'mujoco', {'look': {'time': 1}}, 0),
]


def inspect_image(data, count):
    # All smoke cases have <=3 frames in one row. Exclude the time labels and
    # separators, otherwise an empty viewport would appear to have content.
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        width = (im.width - 6 * (count - 1)) // count
        ranges = []
        for i in range(count):
            left = (width + 6) * i
            tile = im.crop((left, 22, left + width, im.height)).convert('RGB')
            ranges.append(max(high - low for low, high in tile.getextrema()))
        return {'size': im.size, 'frame_ranges': ranges,
                'valid': im.format == 'PNG' and max(im.size) <= 1600 and min(ranges) > 0}


async def main():
    os.makedirs(os.path.join(WS, 'work'), exist_ok=True)
    json.dump({'convention': 'blender', 'width': 854, 'height': 480, 'frames': [
        {'t': 0.0, 'position': [5, -5, 4], 'quaternion_wxyz': [0.7865, 0.4402, 0.1823, 0.3934], 'fov_y_deg': 40},
        {'t': 0.5, 'position': [6, 0, 3], 'quaternion_wxyz': [0.5609, 0.4305, 0.4305, 0.5609], 'fov_y_deg': 40}]},
        open(os.path.join(WS, 'outputs/camera_path.json'), 'w'))
    env = dict(os.environ)
    env['STUDIO_WORKSPACE'] = WS
    env['STUDIO_EVIDENCE_DIR'] = os.path.join(os.path.dirname(OUT), 'smoke_evidence')
    params = StdioServerParameters(command=sys.executable, args=['-u', os.path.join(REL, 'server/studio_mcp.py')], env=env, cwd=WS)
    res = {'cases': [], 'started': time.time()}
    schema = json.load(open(os.path.join(REL, 'schema/studio_tools.json')))
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            version = (await s.initialize()).serverInfo.version
            res['version'] = version
            tl = await s.list_tools()
            live = {t.name: {'description': t.description, 'inputSchema': t.inputSchema} for t in tl.tools}
            res['schema_match'] = version == schema['version'] and all(live.get(t['name']) == {'description': t['description'], 'inputSchema': t['inputSchema']}
                                      for t in schema['tools']) and len(live) == len(schema['tools'])
            for label, tool, args, want_images in CASES:
                t0 = time.time()
                out = await s.call_tool(tool, args)
                imgs = [c for c in out.content if c.type == 'image']
                txt = '\n'.join(c.text for c in out.content if c.type == 'text')
                expected_error = {'blender_bad_camera': "no camera named 'Nope'",
                                  'schema_reject': 'invalid arguments'}.get(label)
                rec = {'case': label, 'tool': tool, 'is_error': bool(out.isError), 'n_images': len(imgs), 'secs': round(time.time() - t0, 2),
                       'text_head': txt[:500], 'ok': len(imgs) == want_images and bool(out.isError) == bool(expected_error)
                       and (not expected_error or expected_error in txt)}
                if label == 'blender_build_look':
                    glb = Path(WS, 'outputs/scene.glb')
                    rec['ok'] &= glb.is_file() and glb.read_bytes()[:4] == b'glTF' and 'built' in txt
                for i, im in enumerate(imgs):
                    b = base64.b64decode(im.data)
                    p = os.path.join(os.path.dirname(OUT), f'smoke_{label}_{i}.png')
                    open(p, 'wb').write(b)
                    look = args.get('look')
                    count = len(look['times']) if isinstance(look, dict) else 1
                    checks = inspect_image(b, count)
                    rec['ok'] &= checks['valid']
                    rec.setdefault('images', []).append({'file': p, 'bytes': len(b), 'sha256': hashlib.sha256(b).hexdigest(), **checks})
                res['cases'].append(rec)
                print(json.dumps({k: rec[k] for k in ('case', 'is_error', 'n_images', 'secs', 'ok')}), flush=True)
    res['all_ok'] = res['schema_match'] and all(c['ok'] for c in res['cases'])
    json.dump(res, open(OUT, 'w'), indent=1)
    print('ALL_OK' if res['all_ok'] else 'NOT_OK')
    return 0 if res['all_ok'] else 1


sys.exit(asyncio.run(main()))
