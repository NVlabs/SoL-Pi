# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Exercise W01's resident Blender without starting the Godot editor."""
import atexit
import os
from pathlib import Path
import runpy
import shutil
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch

from client import ROOT


class GodotSourceTests(unittest.TestCase):
    def test_refresh_external_edit_and_keep_session_edit(self):
        with tempfile.TemporaryDirectory(prefix="w01_source_") as folder:
            ws = Path(folder)
            script = ROOT / "workflows/godot/harness/studio_gv3.py"
            previous = signal.getsignal(signal.SIGTERM)
            self.addCleanup(signal.signal, signal.SIGTERM, previous)
            with patch.object(sys, "argv", [str(script), str(ws), str(ws / "calls.jsonl")]), \
                 patch.object(sys, "path", sys.path.copy()), \
                 patch.dict(os.environ, GV3_BLENDER=os.environ.get("STUDIO_BLENDER", "blender")):
                studio = runpy.run_path(str(script))
            atexit.unregister(studio["_shutdown"])
            try:
                self.check_source(studio, ws)
            finally:
                studio["_shutdown"]()

    def check_source(self, studio, ws):
        # Two revisions of one prop. Both edits arrive at the same filesystem path.
        reply = studio["blender_req"]({"cwd": str(ws), "code": """
import bpy, os
cube = bpy.data.objects['Cube']
cube['lod_switch_m'] = [10., 20.]
for x in [1, 2]:
    cube.location.x = x
    bpy.context.view_layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(str(x) + '.blend'), copy=True)
"""})
        self.assertTrue(reply.get("ok"), reply)
        link = studio["_link"]
        link.update(cfg=dict(source="kit.blend", preview="camera.tscn", build="outputs/make.sh"),
                    preview=dict(cams=[], sun=None, floor=None))

        def replace(version):
            target = ws / "kit.blend"
            shutil.copyfile(ws / f"{version}.blend", target)
            stamp = (1700000000 + version) * 10**9
            os.utime(target, ns=(stamp, stamp))
            # The build has consumed this revision. Only the resident source is under test.
            link["sig"] = studio["chain_files"]()

        def position():
            probe = studio["source_probe"]()
            self.assertTrue(probe["ok"], probe)
            return probe["props"][0]["pos"][0]

        replace(1)
        self.assertEqual(position(), 1)
        replace(2)
        self.assertEqual(position(), 2)
        replace(1)
        message = studio["blender"]("print('position', bpy.data.objects['Cube'].location.x)")
        self.assertIn("position 1.0", message[0].text)
        studio["blender"]("bpy.data.objects['Cube'].location.x = 7\nbpy.context.view_layer.update()")
        replace(2)
        self.assertEqual(position(), 7)
        studio["blender"](revert=True)
        self.assertEqual(position(), 2)
