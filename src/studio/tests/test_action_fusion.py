# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Acceptance tests for the automatic Studio workflow adapters."""
import importlib.util
import inspect
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

BASE = Path(__file__).resolve().parents[1] / "integrations" / "action-fusion"


def without_doc_indent(schema):
    """Python 3.13+ strips docstring indentation from the descriptions FastMCP serves; compare without it."""
    return {**schema, "tools": [{**t, "description": inspect.cleandoc(t.get("description") or "")} for t in schema["tools"]]}


def load_adapter(folder, module):
    spec = importlib.util.spec_from_file_location(module, BASE / folder / f"{module}.py")
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    return adapter


class OfficeReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.adapter = load_adapter("office", "service")

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name) / "ws"
        self.ws.mkdir()
        self.report = self.ws / "report.md"
        self.evidence = Path(tmp.name) / "evidence"

    def emit(self, net=792, verified=True):
        status = "PASS" if verified else "FAIL"
        receipt = dict(task="pg", source="sales.csv", status=status,
                       checks={"items_csv": verified},
                       facts={"totals": {"net": net, "units": 4, "discount": 8}})
        result, _ = self.adapter.report_step(receipt, {"status": status}, "A",
                                              str(self.ws), str(self.evidence))
        return result["status"]

    def test_tool_schema(self):
        run = subprocess.run([sys.executable, "-I", "-B", str(BASE / "office/service.py"), "--schema"],
                             capture_output=True, text=True, check=True)
        tool, = json.loads(run.stdout)["tools"]
        self.assertEqual(tool, json.loads((BASE / "office/schema.json").read_text())["tools"][0])
        self.assertEqual(tool["name"], "run_workflow")
        self.assertEqual(tool["inputSchema"]["required"], ["source"])
        self.assertIsNone(tool["inputSchema"]["properties"]["report"]["default"])

    def test_workflow_default_and_explicit_opt_out(self):
        import os
        from unittest.mock import patch

        rows = []
        receipt = dict(task="pg", source="sales.csv", status="PASS", checks={"items_csv": True},
                       facts={"totals": {"net": 792, "units": 4, "discount": 8}})

        def invoke(**options):
            raw = self.adapter.respond("A", chain_fn=lambda source: ({"final": {}}, []),
                                       root_fn=lambda: str(self.ws), post_fn=rows.append, **options)
            return json.loads(raw)["verification"]

        with patch.object(self.adapter, "readback", return_value=(receipt, 0)), \
             patch.object(self.adapter.V, "compact", return_value={"status": "PASS"}), \
             patch.dict(os.environ, {"STUDIO_NATIVE_DIR": str(self.evidence)}):
            off = invoke(report=False)
            self.assertNotIn("report", off)
            self.assertIn("report=false", off["completion"]["report"])
            self.assertFalse(self.report.exists())
            first = invoke()
            self.assertEqual(first["report"]["status"], "written")
            self.assertEqual(first["completion"], rows[-1]["c"]["completion"])
            self.assertEqual(first["completion"]["verified"], ["items_csv"])
            self.assertIn("reuse", first["completion"]["next"])
            self.assertEqual(rows[-1]["c"]["report_arg"], "omitted")
            self.assertIn("792 cents", self.report.read_text())
            self.assertEqual(invoke(report=True)["report"]["status"], "unchanged")
            self.report.write_text("Reviewed by me")
            manual = invoke()
            self.assertEqual(manual["report"]["status"], "not_written")
            self.assertIn("report.md", " ".join(manual["completion"]["unknown"]))
            self.assertEqual(self.report.read_text(), "Reviewed by me")

    def test_completion_failure_and_unavailable_verifier(self):
        fail = {"status": "FAIL", "checks": {"source": True, "totals": False}}
        report = {"status": "not_written", "reason": "verification did not PASS"}
        status = self.adapter.completion(fail, fail, report, True, str(self.ws))
        self.assertEqual(status["verified"], ["source"])
        self.assertEqual(status["failed"], ["totals"])
        self.assertIn("failed", status["next"])
        missing = self.adapter.completion({}, {}, None, True, str(self.ws))
        self.assertTrue(missing["unknown"])
        self.assertFalse(missing["verified"])
        self.assertTrue(missing["state"].startswith("unknown"))

    def test_idempotent_refresh_and_edits(self):
        self.assertEqual(self.emit(), "written")
        self.assertIn("792 cents", self.report.read_text())
        before = self.report.stat()
        self.assertEqual(self.emit(), "unchanged")
        self.assertEqual(self.report.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.emit(234), "replaced")
        self.assertIn("234 cents", self.report.read_text())
        self.report.write_text("Keep my notes")
        self.assertEqual(self.emit(), "not_written")
        self.assertEqual(self.report.read_text(), "Keep my notes")

    def test_failure_and_symlink_leave_files_intact(self):
        self.assertEqual(self.emit(verified=False), "not_written")
        self.assertFalse(self.report.exists())
        target = self.ws.parent / "other.md"
        target.write_text("untouched")
        self.report.symlink_to(target)
        self.assertEqual(self.emit(), "not_written")
        self.assertTrue(self.report.is_symlink())
        self.assertEqual(target.read_text(), "untouched")


class VisualStartTest(unittest.TestCase):
    # Use a subprocess so FastMCP's module registrations do not affect other services.
    def test_tool_schema(self):
        server = BASE / "visual/service_c.py"
        live = subprocess.check_output([sys.executable, "-B", "-I", str(server), "--schema"])
        self.assertEqual(without_doc_indent(json.loads(live)),
                         without_doc_indent(json.loads(server.with_name("schema.json").read_text())))
        tool = next(t for t in json.loads(live)["tools"] if t["name"] == "chain_start")
        params = tool["inputSchema"]
        self.assertEqual(params["required"], ["source", "exporter", "target"])
        for k in ["templates", "scene", "script"]:
            self.assertIn(k, params["properties"])
            self.assertIsNone(params["properties"][k]["default"])

    def test_configurable_scaffold_and_edited_file(self):
        from textwrap import dedent
        with TemporaryDirectory() as tmp:
            ws = Path(tmp)
            code = dedent("""
                import runpy, sys
                from pathlib import Path
                server, work = sys.argv[1:]
                sys.argv = [server, "--schema"]
                ns = runpy.run_path(server)
                ns["S"].WS = root = Path(work)
                scene = {"width": 333, "height": 185, "scale": 4, "ground_y": 138,
                         "sky": "#eefaff", "ground": "#235789", "speed": 17, "anchor_x": 29}
                cfg = dict(source="asset/cat.aseprite", target="out/page.html",
                           exporter="export.sh", asset="out/strip.png")
                def render():
                    block, mode, _ = ns["scene_block"](scene)
                    log = dict(scene=mode, wrote=[], replaced=[], unchanged=[], kept=[],
                               kept_why={}, checks={}, edit_block_kept=False)
                    ns["_templates"](cfg, block, log, [], cfg["exporter"], cfg["target"])
                    return log
                a = render()
                assert len(a["wrote"]) == 3 and a["scene_applied"]
                b = render()
                assert len(b["unchanged"]) == 3
                js = root/"out/sketch.js"
                assert "333" in js.read_text() and "#235789" in js.read_text()
                assert "asset/cat.aseprite" in (root/"export.sh").read_text()
                assert a["checks"]["written_readback"]
                assert "Math.floor" in js.read_text()
                # Leaving out scene on repeat keeps the agent's configuration.
                empty = dict(scene=None, wrote=[], replaced=[], unchanged=[], kept=[],
                             kept_why={}, checks={}, edit_block_kept=False)
                old = js.read_bytes()
                ns["_templates"](cfg, None, empty, [], cfg["exporter"], cfg["target"])
                assert js.read_bytes() == old and empty["edit_block_kept"]
                js.write_text("// hand edit")
                scene["width"] = 602
                c = render()
                assert not c["scene_applied"] and c["kept"] == ["out/sketch.js"]
                # Preserve the linked file and name the link itself in the receipt.
                original = js.with_name("notes.js")
                js.rename(original)
                js.symlink_to(original.name)
                d = render()
                assert d["kept"] == ["out/sketch.js"] and not d["scene_applied"]
                assert js.is_symlink() and original.read_text() == "// hand edit"
                for bad in ({"ground":"blue"}, {"width":-2}, {"unrecognized": 1}):
                    try: ns["scene_block"](bad)
                    except ValueError: continue
                    raise AssertionError(bad)
            """)
            subprocess.run([sys.executable, "-I", "-B", "-c", code, str(BASE / "visual/service_c.py"), tmp],
                           check=True)
            self.assertEqual((ws / "out/sketch.js").read_text(), "// hand edit")

    def test_ordinary_calls_scaffold_and_opt_out(self):
        # Exercise the service dispatch and real file writes without requiring the CLI engines.
        from textwrap import dedent
        code = dedent("""
            import runpy, sys
            from pathlib import Path
            from unittest.mock import patch
            server, work = sys.argv[1:]
            sys.argv = [server, "--schema"]
            ns = runpy.run_path(server)
            ns["S"].WS = root = Path(work).resolve()
            def invoke(subdir, **opts):
                prefix = subdir + "/"
                ns['chain_start'](source=prefix+"sheet.aseprite", exporter=prefix+"export.sh",
                                  target=prefix+"index.html", **opts)
            reloads = []
            def preview(path, times, camera, size, force_reload=False):
                reloads.append(force_reload)
            def pair(view, lines, rec):
                ns['S'].page_look("index.html", [], None, None)
                return []
            with patch.object(ns['S'], 'sync', return_value={}), \
                 patch.object(ns['S'], 'set_view', return_value={}), \
                 patch.object(ns['S'], 'page_look', preview), \
                 patch.object(ns['S'], 'pair_blocks', pair):
                invoke("automatic")
                assert reloads == [True] and ns['S'].page_look is preview
                invoke("custom", templates=False)
                assert reloads == [True, False]
                for name in ["export.sh", "index.html", "sketch.js"]:
                    assert (root / "automatic" / name).is_file(), name
                    assert not (root / "custom" / name).exists(), name
                page = root / "automatic/index.html"
                page.write_text("My custom page")
                invoke("automatic")
                assert reloads == [True, False, False]
                assert page.read_text() == "My custom page"
                linked = root / "linked"
                linked.mkdir()
                for file, target in [("export.sh", "other.sh"), ("index.html", "other.html")]:
                    (linked / file).symlink_to(target)
                invoke("linked")
                assert (linked / "export.sh").is_symlink() and (linked / "index.html").is_symlink()
                assert not (linked / "other.sh").exists() and not (linked / "other.html").exists()
        """)
        with TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, "-I", "-B", "-c", code, str(BASE / "visual/service_c.py"), tmp],
                           check=True)

    def test_completion_tracks_current_files(self):
        # A production page can match a source that is still missing artwork.
        from textwrap import dedent
        code = dedent("""
            import runpy, sys
            server = sys.argv[1]
            sys.argv = [server, "--schema"]
            api = runpy.run_path(server)
            check = api["status_lines"]
            api["SV"].CONTRACT = dict(source="work/art.aseprite", atlas_png="app/frames.png",
                                      page="app/index.html", exporter="pack.sh")
            api["S"]._link.update(cfg=dict(source="work/art.aseprite", asset="app/frames.png",
                                           target="app/index.html", exporter="pack.sh"), ex={"ok": True})
            pending = dict(source="mismatch", atlas="ok", canvas="ok")
            done = dict(pending, source="ok")
            text, a = check(1, {"stages": pending}, None, 0)
            assert a["next"] == "source_linked" and "aseprite" in " ".join(text).lower()
            assert a["labels"]["atlas"] == a["labels"]["canvas"] == "verified"
            text, b = check(2, {"stages": done}, (1, pending), 0)
            assert b["next"] is None and b["delta"] == {"source": "mismatch->ok"}
            text, c = check(3, {"stages": done}, (2, done), 2)
            assert c["next"] is None and not c["delta"] and c["unchanged_since"] == 2
            stale = dict(done, atlas="mismatch", canvas="incomplete")
            text, d = check(4, {"stages": stale, "first": {"atlas": "stale export"}}, (3, done), 0)
            assert d["next"] and "atlas" in d["delta"] and "canvas" in d["delta"]
            assert d["labels"]["canvas"] != "verified" and d["labels"]["atlas"] != "verified"
            text, e = check(5, {"stages": dict(done, canvas="mismatch")}, (4, stale), 0)
            assert e["next"] == "page" and e["labels"]["source"] == "verified"
            text, f = check(6, {}, (5, done), 0)
            assert not f["labels"] and not f["next"]
        """)
        subprocess.run([sys.executable, "-I", "-B", "-c", code, str(BASE / "visual/service_c.py")],
                       check=True, stdout=subprocess.DEVNULL)
