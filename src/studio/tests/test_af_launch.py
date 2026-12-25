# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Check the client-facing launch commands without invoking an external office engine."""
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "bin" / "solstudio-af"


class AdapterLaunchTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_tools_match_both_adapter_schemas(self):
        for profile in ("visual", "office"):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                project = folder / "project with spaces"
                project.mkdir()
                evidence = folder / "private evidence"
                env = {"PATH": os.environ["PATH"], "STUDIO_PY": sys.executable}
                if profile == "office":
                    # Discovery only. No operations or network requests are needed.
                    env.update(CX_PORT="1", CX_OPERATIONS="example")
                params = StdioServerParameters(
                    command=str(LAUNCHER), env=env, cwd=folder,
                    args=[profile, "--workspace", str(project), "--evidence-dir", str(evidence)],
                )
                async with stdio_client(params) as streams:
                    async with ClientSession(*streams) as client:
                        await client.initialize()
                        tools = (await client.list_tools()).tools
                schema = ROOT / "integrations" / "action-fusion" / profile / "schema.json"
                expected = json.loads(schema.read_text())["tools"]
                # Python 3.13+ strips docstring indentation; compare descriptions without it.
                self.assertEqual(
                    {t.name: (inspect.cleandoc(t.description or ""), t.inputSchema) for t in tools},
                    {t["name"]: (inspect.cleandoc(t["description"] or ""), t["inputSchema"]) for t in expected},
                )
                self.assertTrue(evidence.is_dir())
                self.assertEqual(list(project.iterdir()), [])

    def test_rejects_invalid_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            for profile, error in [("visual", "outside"), ("office", "CX_PORT"), ("other", "Expected")]:
                with self.subTest(profile=profile):
                    result = subprocess.run(
                        [str(LAUNCHER), profile, "--workspace", tmp, "--evidence-dir", tmp],
                        env={"PATH": os.environ["PATH"]}, capture_output=True, text=True,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(error, result.stderr)
