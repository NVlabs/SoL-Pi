# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import importlib.util
import json
from multiprocessing.connection import Client
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import pdfplumber
import pypdfium2

from client import ROOT, image, images, session, text


def pdf_text(path):
    with pdfplumber.open(path) as doc:
        return "".join(page.extract_text() for page in doc.pages)


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_build_is_sticky_until_repaired(self):
        async with session("w17") as (s, ws):
            source = ws / "outputs/report.typ"
            pdf = source.with_suffix(".pdf")
            source.write_text("Revision 101")
            first = await s.call_tool("chain_start", {})
            self.assertFalse(first.isError, text(first))
            self.assertIn("101", pdf_text(pdf))
            source.write_text("Revision 202")
            second = await s.call_tool("look", {})
            self.assertFalse(second.isError, text(second))
            self.assertIn("202", pdf_text(pdf))
            self.assertNotEqual(images(first), images(second))
            last_good = pdf.read_bytes()
            source.write_text("Revision 303 #does-not-exist()")
            for tool, args in (("look", {}), ("look", {}), ("page", {"n": 1}), ("svg", {"file": "inputs/a.svg"})):
                failed = await s.call_tool(tool, args)
                self.assertTrue(failed.isError, text(failed))
                self.assertIn("FAILED", text(failed))
                self.assertIn("STALE", text(failed))
                self.assertFalse(images(failed))
                self.assertEqual(pdf.read_bytes(), last_good)
            records = [json.loads(line) for line in (ws / ".studio/w17_calls.jsonl").read_text().splitlines()]
            self.assertEqual([r["build_number"] for r in records], [1, 2, 3, 3, 3, 3])
            for r in records[2:]:
                self.assertFalse(r["ok"])
                self.assertNotEqual(r["attempt_sig"], r["success_sig"])
                self.assertEqual(r["success_sig"], records[1]["success_sig"])
                self.assertEqual(r["n_images"], 0)
            source.write_text("Revision 404")
            repaired = await s.call_tool("page", {"n": 1})
            self.assertFalse(repaired.isError, text(repaired))
            self.assertIn("sync #4", text(repaired))
            self.assertIn("404", pdf_text(pdf))
            self.assertIn("404", text(repaired))
            self.assertEqual(len(images(repaired)), 1)

    async def test_retry_and_revert_after_failed_partial_write(self):
        async with session("w17") as (s, ws):
            script = ws / "outputs/make.sh"
            good = "typst compile outputs/a.typ outputs/a.pdf"
            (ws / "outputs/a.typ").write_text("Expected")
            script.write_text(good)
            self.assertFalse((await s.call_tool("chain_start", {})).isError)
            script.write_text("echo partial > outputs/a.pdf; exit 8")
            for tool in ("look", "chain_start", "look"):
                failed = await s.call_tool(tool, {})
                self.assertTrue(failed.isError)
                self.assertIn("rc=8", text(failed))
                self.assertFalse(images(failed))
            script.write_text(good)
            repaired = await s.call_tool("look", {})
            self.assertIn("sync #4", text(repaired))
            self.assertIn("Expected", pdf_text(ws / "outputs/a.pdf"))

    async def test_inkscape_typst_rebuild_changes_real_pdf(self):
        async with session("w17") as (s, ws):
            (ws / "outputs/cover.typ").write_text(
                '#set page(width: 140pt, height: 100pt, margin: 10pt)\n#image("mark.svg",width:120pt)\n')
            for tool, color in (("chain_start", (0, 68, 204)), ("look", (204, 51, 0))):
                (ws / "inputs/mark.svg").write_text(
                    '<svg id="root" xmlns="http://www.w3.org/2000/svg" width="120" height="80" viewBox="0 0 120 80">'
                    '<rect id="square" width="120" height="80" fill="#%02X%02X%02X"/></svg>' % color)
                result = await s.call_tool(tool, {})
                self.assertFalse(result.isError, text(result))
                self.assertEqual(len(images(result)), 1)
                doc = pypdfium2.PdfDocument(ws / "outputs/cover.pdf")
                page = doc[0].render().to_pil().convert("RGB")
                doc.close()
                actual = page.getpixel((page.width // 2, page.height // 2))
                self.assertLessEqual(max(abs(a - b) for a, b in zip(actual, color)), 2)
            for tool, args in (("svg", {"file": "inputs/mark.svg"}), ("page", {"n": 1})):
                result = await s.call_tool(tool, args)
                self.assertFalse(result.isError, text(result))
                self.assertEqual(len(images(result)), 1)

    async def test_overview_includes_page_seven_and_has_pagination(self):
        async with session("w17") as (s, ws):
            source = ws / "outputs/big.typ"
            def write_page_seven(value):
                pages = [f"Page {n} " + (value if n == 7 else "") for n in range(1, 14)]
                source.write_text("#set page(width: 210pt, height: 130pt, margin: 10pt)\n" +
                                  "\n#pagebreak()\n".join(pages))
            write_page_seven("before")
            first = await s.call_tool("chain_start", {})
            self.assertIn("1-12 of 13", text(first))
            self.assertIn("all:2", text(first))
            write_page_seven("after")
            second = await s.call_tool("look", {})
            self.assertNotEqual(images(first), images(second))
            self.assertLessEqual(max(image(second).size), 1600)
            page = await s.call_tool("page", {"n": 7})
            self.assertIn("after", text(page))
            last = await s.call_tool("look", {"view": "pdf:2"})
            self.assertIn("13-13 of 13", text(last))
            self.assertEqual(len(images(last)), 1)
            invalid = await s.call_tool("look", {"view": "pdf:3"})
            self.assertTrue(invalid.isError)
            self.assertFalse(images(invalid))

    async def test_build_keeps_domain_python_ahead_of_mcp_python(self):
        with tempfile.TemporaryDirectory() as domain:
            domain_python = Path(domain, "python3")
            domain_python.write_text("#!/bin/sh\necho domain-python\n")
            domain_python.chmod(0o755)
            path = os.pathsep.join((domain, str(Path(sys.executable).parent), os.environ["PATH"]))
            async with session("w16", PATH=path) as (s, ws):
                (ws / "outputs/make.sh").write_text("python3 -V > selected; exit 8")
                reply = await s.call_tool("chain_start", {})
                self.assertTrue(reply.isError)
                self.assertIn("rc=8", text(reply))
                self.assertEqual((ws / "selected").read_text().strip(), "domain-python")

    @unittest.skipUnless(importlib.util.find_spec("duckdb"), "w18 needs DuckDB")
    async def test_sql_returns_rows_and_a_table_image(self):
        # The bundled runtime has no workflows/authoring/env/fonts; sql() must not depend on it.
        async with session("w18") as (s, ws):
            reply = await s.call_tool("sql", {"query": "select 42 as answer, 'ok' as note"})
            self.assertFalse(reply.isError, text(reply))
            self.assertIn("answer", text(reply))
            self.assertIn("42", text(reply))
            self.assertEqual(len(images(reply)), 1)

    async def test_engineering_holds_failed_build(self):
        async with session("w10") as (s, ws):
            script = ws / "outputs/make.sh"
            script.write_text("echo run >> count; exit 7")
            for tool in ("chain_start", "look", "look"):
                failed = await s.call_tool(tool, {})
                self.assertTrue(failed.isError)
                self.assertIn("STALE", text(failed))
                self.assertFalse(images(failed))
            self.assertEqual((ws / "count").read_text(), "run\n")
            script.write_text("echo fixed >> count")
            result = await s.call_tool("look", {})
            self.assertNotIn("STALE", text(result))
            self.assertEqual((ws / "count").read_text(), "run\nfixed\n")

    async def test_engineering_restart_requires_link_before_preview(self):
        async with session("w10") as (s, ws):
            # No Studio build history. Standalone QC must still be reachable.
            result = await s.call_tool("look", {})
            self.assertFalse(result.isError)
            self.assertIn("no delivered video", text(result))
        for profile in ("w10", "w11", "w14", "w15", "w16", "pcbfix"):
            with self.subTest(profile=profile):
                async with session(profile) as (s, ws):
                    logs = ws / "outputs/_studio"
                    logs.mkdir(exist_ok=True)
                    (logs / "build_001.log").write_text("previous build")
                    (ws / "outputs/make.sh").write_text("echo attempt >> count; exit 7")
                    for _ in range(2):
                        result = await s.call_tool("look", {})
                        self.assertTrue(result.isError)
                        self.assertIn("STALE", text(result))
                        self.assertIn("chain_start", text(result))
                        self.assertFalse(images(result))
                    self.assertFalse((ws / "count").exists())
                    failed = await s.call_tool("chain_start", {})
                    self.assertTrue(failed.isError)
                    self.assertIn("rc=7", text(failed))
                    self.assertEqual((ws / "count").read_text(), "attempt\n")

    async def test_paired_adapters_stop_before_rendering_stale_outputs(self):
        for profile in ("w02", "w04", "w07"):
            with self.subTest(profile=profile):
                async with session(profile) as (s, ws):
                    (ws / "outputs/make.sh").write_text("echo broken; exit 9")
                    for tool in ("chain_start", "look", "look"):
                        failed = await s.call_tool(tool, {})
                        self.assertTrue(failed.isError, text(failed))
                        self.assertIn("STALE", text(failed))
                        self.assertIn("broken", text(failed))
                        self.assertFalse(images(failed))


BLENDER = os.environ.get("STUDIO_BLENDER") or shutil.which("blender")


@unittest.skipUnless(BLENDER, "needs Blender")
class LinkedBlenderSaveTests(unittest.TestCase):
    """w06 and w08 save the chain's .blend after every scene edit. A save must never replace a newer file on disk."""

    def blender(self, *args):
        out = subprocess.run([BLENDER, "-b", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return out.stdout

    def test_auto_save_keeps_edits_saved_by_other_tools(self):
        for server in ("robot/harness/blender_server.py", "web/harness/blender_server.py"):
            with self.subTest(server=server), tempfile.TemporaryDirectory() as tmp:
                ws, blend, addr, key = Path(tmp), Path(tmp, "scene.blend"), Path(tmp, "addr"), secrets.token_hex(16)
                self.blender("--factory-startup", "--python-expr",
                             f"import bpy; bpy.ops.wm.save_mainfile(filepath={str(blend)!r})")
                proc = subprocess.Popen([BLENDER, "-b", "--factory-startup", "--python",
                                         str(ROOT / "workflows" / server), "--", str(addr), key],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
                try:
                    for _ in range(1200):
                        if addr.exists() or proc.poll() is not None:
                            break
                        time.sleep(0.05)
                    host, port = addr.read_text().split(":")
                    with Client((host, int(port)), authkey=bytes.fromhex(key)) as conn:
                        conn.send({"cwd": str(ws), "open": str(blend), "code": None})
                        self.assertTrue(conn.recv()["ok"])
                        # Another tool moves the cube and saves the file while the session holds the old scene.
                        time.sleep(0.05)
                        self.blender(str(blend), "--factory-startup", "--python-expr",
                                     "import bpy; bpy.data.objects['Cube'].location.x = 3.0; bpy.ops.wm.save_mainfile()")
                        conn.send({"cwd": str(ws), "code": "bpy.data.objects['Cube'].rotation_euler.z = 0.5",
                                   "fingerprint": True, "link_save": str(blend)})
                        reply = conn.recv()
                        self.assertTrue(reply["ok"], reply["text"])
                        self.assertTrue(reply["info"].get("auto_saved"), reply)
                        self.assertTrue(any("changed on disk" in n for n in reply["notes"]), reply["notes"])
                        conn.send({"op": "quit"})
                finally:
                    try:
                        proc.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                found = self.blender(str(blend), "--factory-startup", "--python-expr",
                                     "import bpy; o = bpy.data.objects['Cube']; "
                                     "print('CUBE', round(o.location.x, 3), round(o.rotation_euler.z, 3))")
                self.assertIn("CUBE 3.0 0.5", found)
