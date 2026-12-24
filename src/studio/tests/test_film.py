# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""End-to-end W10 code checks with real browser frames, AAC, FFmpeg and stdio."""
import json
import math
import os
from pathlib import Path
import tempfile
import shutil
import subprocess
import unittest

from client import LAUNCH, images, session, text


SPEC = dict(width=320, height=180, fps=24, frames=24, rate=44100, cues=[0.5])
SCENE = """
import * as T from "three";
export default function stage(canvas, cfg) {
  const g = new T.WebGLRenderer({canvas, antialias: true});
  const s = new T.Scene(), c = new T.PerspectiveCamera(45, canvas.width/canvas.height,.1,20);
  c.position.z = 4;
  const box = new T.Mesh(new T.BoxGeometry(), new T.MeshNormalMaterial());
  s.add(box);
  return t => {
    box.rotation.set(t, t * 3, 0);
    box.position.x = t - cfg.cues[0];
    g.render(s, c);
  };
}
"""
SCORE = """
import numpy as np
def score(t, cfg):
    u = np.minimum(t, cfg["cues"][0])
    return .3 * np.column_stack([np.sin(2*np.pi*(t*f + 100*u)) for f in (220,330)])
"""


def project(ws):
    (ws / "inputs/timeline.json").write_text(json.dumps(SPEC))
    (ws / "outputs/scene.mjs").write_text(SCENE)
    (ws / "outputs/score.py").write_text(SCORE)


def receipt(ws):
    return json.loads((ws / "outputs/film/receipt.json").read_text())


def stream(path):
    return subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map",
                                    "0:v:0", "-c", "copy", "-f", "hash", "-hash", "sha256", "-"])


class RendererIdentityTests(unittest.TestCase):
    def test_browser_identity_depends_on_contents(self):
        browser_script = LAUNCH.parent.parent / "workflows/engineering/studio/film_browser.cjs"
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "outputs").mkdir()
            (ws / "outputs/scene.mjs").write_text(SCENE)
            executable = ws / "browser"
            executable.write_bytes(b"first")

            def identity():
                return subprocess.check_output(
                    ["node", browser_script, "identity"], cwd=ws,
                    env={**os.environ, "CORPUS_CHROMIUM": str(executable)},
                )

            initial = identity()
            executable.chmod(0o700)
            self.assertEqual(identity(), initial)
            executable.write_bytes(b"other")
            self.assertNotEqual(identity(), initial)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg and FFprobe")
class FilmTests(unittest.IsolatedAsyncioTestCase):
    async def test_picture_reuse_and_clean_reproduction(self):
        async with session("w10-code") as (s, ws):
            project(ws)
            final = ws / "outputs/film/final.mp4"
            p = await s.call_tool("preview", {})
            self.assertEqual(len(images(p)), 1, text(p))
            self.assertFalse(final.exists())
            first = await s.call_tool("deliver", {})
            self.assertIn("full |", text(first))
            self.assertEqual(len(images(first)), 1)
            a, video = receipt(ws), stream(final)
            edited = await s.call_tool("deliver", {"gain_db": -6})
            self.assertIn("audio |", text(edited))
            self.assertFalse(images(edited))
            b = receipt(ws)
            self.assertEqual(stream(final), video)
            self.assertEqual(a["video_sha256"], b["video_sha256"])
            self.assertEqual(b["samples"], 44100)
            self.assertAlmostEqual(20*math.log10(b["rms"]/a["rms"]), -6, delta=.1)
            self.assertEqual(json.loads((ws / "inputs/level.json").read_text()), -6)
            again = await s.call_tool("deliver", {"gain_db": -6})
            self.assertIn("audio |", text(again))
            self.assertEqual(receipt(ws)["final_sha256"], b["final_sha256"])
            shutil.rmtree(final.parent)
            subprocess.run([LAUNCH, "w10-code", "--workspace", ws, "--render"], check=True,
                           capture_output=True)
            self.assertEqual(receipt(ws)["mode"], "full")
            self.assertEqual(receipt(ws)["final_sha256"], b["final_sha256"])
            async with session("w10-code", STUDIO_WORKSPACE=str(ws)) as (restarted, _):
                fresh = await restarted.call_tool("deliver", {})
                self.assertIn("full |", text(fresh))
                self.assertEqual(receipt(ws)["final_sha256"], b["final_sha256"])

    async def test_invalidation_and_failure(self):
        async with session("w10-code") as (s, ws):
            project(ws)
            scene = ws / "outputs/scene.mjs"
            score = ws / "outputs/score.py"
            silent = ws / "outputs/film/silent.mp4"

            async def check(mode, **args):
                r = await s.call_tool("deliver", args)
                self.assertIn(mode + " |", text(r))
                self.assertFalse(r.isError)
                return receipt(ws)

            a = await check("full")
            score.write_text(SCORE.replace("220", "440"))
            b = await check("audio")
            self.assertNotEqual(a["final_sha256"], b["final_sha256"])
            self.assertEqual(b["video_sha256"], a["video_sha256"])
            scene.write_text(SCENE.replace("t * 3", "t * 6"))
            c = await check("full")
            self.assertNotEqual(b["video_sha256"], c["video_sha256"])
            # 25/24 s is exactly 50000 samples, but is not an integer number of milliseconds.
            (ws / "inputs/timeline.json").write_text(json.dumps(dict(SPEC, cues=[.1], rate=48000, frames=25)))
            d = await check("full")
            self.assertNotEqual(c["video_sha256"], d["video_sha256"])
            self.assertEqual(d["samples"], 50000)
            silent.write_bytes(b"tampered")
            e = await check("full")
            self.assertEqual(e["video_sha256"], d["video_sha256"])
            await check("full", fresh=True)
            score.write_text("def score(t,cfg): return t")
            for _ in range(2):
                failed = await s.call_tool("deliver", {"gain_db": -12})
                self.assertTrue(failed.isError)
                self.assertIn("STALE", text(failed))
                self.assertFalse(images(failed))
                self.assertFalse((ws / "inputs/level.json").exists())
            score.write_text(SCORE)
            await check("full")
            scene.write_text("throw Error('bad scene')")
            for tool in ("preview", "deliver"):
                failed = await s.call_tool(tool, {})
                self.assertTrue(failed.isError)
                self.assertIn("bad scene", text(failed))
                self.assertFalse(images(failed))

    async def test_no_clobber(self):
        async with session("w10-code") as (s, ws):
            project(ws)
            folder = ws / "outputs/film"
            folder.mkdir()
            final = folder / "final.mp4"
            final.write_bytes(b"unrelated")
            result = await s.call_tool("deliver", {})
            self.assertTrue(result.isError)
            self.assertEqual(final.read_bytes(), b"unrelated")
            self.assertFalse(images(result))
