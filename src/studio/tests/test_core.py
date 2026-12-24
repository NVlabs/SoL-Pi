# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from client import ROOT, image, images, session, text


class CoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_web_only_reloads_changed_dependencies(self):
        for profile in ("core", "w08"):
            with self.subTest(profile=profile):
                async with session(profile) as (s, ws):
                    source = ws / "inputs/data.js"
                    source.write_text("window.value=101;")
                    (ws / "outputs/index.html").write_text(
                        '<body style="font:60px Arial"><script src="../inputs/data.js"></script>'
                        '<script>document.body.append(window.value); window.count=0</script>')
                    args = dict(path="outputs/index.html", js="[window.value, ++window.count]", size=[320, 180])
                    first = await s.call_tool("web", args)
                    self.assertFalse(first.isError, text(first))
                    self.assertEqual(json.loads(text(first))["js_result"], [101, 1])
                    stamp = source.stat()
                    (ws / "inputs/unrelated.js").write_text("void 0")
                    kept = await s.call_tool("web", args)
                    self.assertEqual(json.loads(text(kept))["js_result"], [101, 2])
                    source.write_text("window.value=202;")
                    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    changed = await s.call_tool("web", args)
                    self.assertEqual(json.loads(text(changed))["js_result"], [202, 1])
                    self.assertNotEqual(images(first), images(changed))
                    source.unlink()
                    missing = await s.call_tool("web", args)
                    self.assertEqual(json.loads(text(missing))["js_result"], [None, 1])
                    source.write_text("window.value=303;")
                    restored = await s.call_tool("web", args)
                    self.assertEqual(json.loads(text(restored))["js_result"], [303, 1])
                    rejected = await s.call_tool("web", {"path": str(ROOT / "VERSION")})
                    self.assertTrue(rejected.isError)

    async def test_web_hangs_are_isolated_and_recoverable(self):
        async with session(STUDIO_WEB_TIMEOUT_S="1") as (s, ws):
            (ws / "page.html").write_text("<script>window.revision=202;</script>")
            args = {"path": "page.html", "js": "window.revision", "look": False}
            self.assertEqual(json.loads(text(await s.call_tool("web", args)))["js_result"], 202)
            self.assertIn("ready", text(await s.call_tool("mujoco", {"code": "print('ready')"})))
            for js in ("new Promise(() => {})", "(() => {while (true) {}})()"):
                task = asyncio.create_task(s.call_tool("web", dict(args, js=js)))
                await asyncio.sleep(0.15)
                other = await s.call_tool("mujoco", {"code": "print('still responsive')"})
                self.assertIn("still responsive", text(other))
                self.assertFalse(task.done(), "Chromium blocked the other engine")
                timeout = await asyncio.wait_for(task, 8)
                self.assertTrue(timeout.isError, text(timeout))
                self.assertIn("timeout", text(timeout))
                self.assertFalse(images(timeout))
                recovered = await s.call_tool("web", args)
                self.assertEqual(json.loads(text(recovered))["js_result"], 202)

    async def test_blender_export_settings_survive_success_and_exception(self):
        async with session() as (s, ws):
            init = """sc = bpy.context.scene
sc.render.image_settings.file_format = 'TIFF'
sc.render.image_settings.color_mode = 'RGBA'
sc.render.image_settings.color_depth = '16'
sc.frame_set(7, subframe=0.5)
sc.world = None
sc.render.filepath = '//export/frame'
"""
            read = """print('STATE',sc.render.image_settings.file_format,sc.render.image_settings.color_mode,
sc.render.image_settings.color_depth,sc.frame_current,sc.frame_subframe,sc.camera.name,
sc.world,sc.render.filepath,len(bpy.data.cameras),len(bpy.data.worlds))"""
            first = await s.call_tool("blender", {"code": init + read})
            self.assertFalse(first.isError, text(first))
            original = text(first).splitlines()[0]
            self.assertIn("STATE TIFF RGBA 16 7 0.5 Camera None //export/frame", original)
            (ws / "broken.json").write_text('{"frames":[]}')
            for camera in ("Camera", "broken.json", "Nope"):
                r = await s.call_tool("blender", {"look": {"times": [0.125], "camera": camera, "size": [240, 160]}})
                self.assertEqual(bool(r.isError), camera != "Camera", text(r))
                self.assertEqual(len(images(r)), int(camera == "Camera"))
                if camera == "broken.json":
                    self.assertIn("min()", text(r))
                after = await s.call_tool("blender", {"code": read})
                self.assertEqual(text(after).splitlines()[0], original)

    async def test_sheet_dimensions_for_tall_and_wide_frames(self):
        async with session() as (s, ws):
            for w, h, n in ((94, 1777, 16), (1920, 104, 3), (451, 877, 7)):
                (ws / "sheet.html").write_text(
                    f'<canvas width="{w}" height="{h}"></canvas><script>'
                    'window.renderAt=()=>{let c=document.querySelector("canvas");'
                    'c.getContext("2d").fillRect(0,0,c.width,c.height)}</script>')
                result = await s.call_tool("web", {"path": "sheet.html", "look": {"times": list(range(n))}})
                self.assertFalse(result.isError, text(result))
                self.assertLessEqual(max(image(result).size), 1600)

    async def test_mujoco_sees_model_edits_beside_large_folders(self):
        # Folders that sort before the model and hold thousands of files used to fill the signature limit.
        async with session() as (s, ws):
            for folder in ("node_modules/pkg", ".git/objects"):
                (ws / folder).mkdir(parents=True)
                for i in range(2100):
                    (ws / folder / f"f{i}").write_text("x")
            scene = ws / "scene.xml"
            scene.write_text('<mujoco><worldbody><geom name="a" type="sphere" size="0.1"/></worldbody></mujoco>')
            first = await s.call_tool("mujoco", {"model": "scene.xml", "code": "print(model.ngeom)"})
            self.assertFalse(first.isError, text(first))
            self.assertEqual(text(first).splitlines()[-1].strip(), "1")
            scene.write_text('<mujoco><worldbody><geom name="a" type="sphere" size="0.1"/>'
                             '<geom name="b" type="box" size="0.1 0.1 0.1" pos="0.5 0 0"/></worldbody></mujoco>')
            second = await s.call_tool("mujoco", {"model": "scene.xml", "code": "print(model.ngeom)"})
            self.assertFalse(second.isError, text(second))
            self.assertNotIn("model unchanged", text(second))
            self.assertEqual(text(second).splitlines()[-1].strip(), "2")

    async def test_runaway_engine_code_times_out_and_recovers(self):
        engines = ["mujoco"] + (["blender"] if shutil.which(os.environ.get("STUDIO_BLENDER") or "blender") else [])
        async with session(STUDIO_ENGINE_TIMEOUT_S="3") as (s, ws):
            for tool in engines:
                with self.subTest(tool=tool):
                    self.assertIn("ready", text(await s.call_tool(tool, {"code": "print('ready')"})))
                    stuck = await asyncio.wait_for(s.call_tool(tool, {"code": "while True: pass"}), 60)
                    self.assertTrue(stuck.isError, text(stuck))
                    self.assertIn("no reply in 3 s", text(stuck))
                    again = await asyncio.wait_for(s.call_tool(tool, {"code": "print('back')"}), 120)
                    self.assertFalse(again.isError, text(again))
                    self.assertIn("back", text(again))
            # The stopped engines exited; only the restarted ones are still running.
            ledger = [json.loads(line) for line in (ws / ".studio/server.jsonl").read_text().splitlines()]
            for tool in engines:
                pids = [r["pid"] for r in ledger if r.get("event") == "engine_start" and r.get("engine") == tool]
                self.assertEqual(len(pids), 2, tool)
                with self.assertRaises(ProcessLookupError, msg=tool):
                    os.kill(pids[0], 0)


class SmokeExitTests(unittest.TestCase):
    def test_unavailable_blender_cannot_pass(self):
        env = {**os.environ, "STUDIO_BLENDER": str(ROOT / "tests/no-such-blender")}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory, "report.json")
            proc = subprocess.run([sys.executable, str(ROOT / "tests/smoke_studio.py"), str(out)],
                                  env=env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertTrue(out.exists(), proc.stderr)
            report = json.loads(out.read_text())
            self.assertFalse(report["all_ok"])
            self.assertEqual([c["case"] for c in report["cases"] if not c["ok"]],
                             ["blender_build_look", "blender_glb_camera_path", "blender_bad_camera"])
