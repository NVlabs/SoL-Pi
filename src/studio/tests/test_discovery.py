# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""MCP contract checks. A successful handshake does not exercise a domain renderer."""
import asyncio
import inspect
import json
import subprocess
import unittest

from client import LAUNCH, ROOT, session

EXPECTED = {
    "core": "blender web mujoco",
    "w01": "chain_start blender look",
    "w02": "chain_start qgis map look",
    "w03": "chain_start cad mujoco look",
    "w04": "chain_start python look",
    "w05": "chain_start blender pymol look",
    "w06": "chain_start blender mujoco look",
    "w07": "chain_start cad look",
    "w08": "chain_start blender web look",
    "w09": "chain_start aseprite web look",
    "w10": "chain_start look blender",
    "w10-code": "preview deliver",
    "w11": "chain_start look blender pvpython",
    "w12": "chain_start look entity ray",
    "w12a": "chain_start look frames ray",
    "w13": "chain_start look spice",
    "w14": "chain_start look openscad orca",
    "w15": "chain_start look klayout siepic_drc",
    "w16": "chain_start look blender gdal",
    "w17": "chain_start look page svg",
    "w18": "chain_start look sql",
    "w19": "chain_start look slide graph",
    "w20": "chain_start look page notes",
    "pcbfix": "chain_start look kicad",
    "workbook": "chain_start look page svg workbook_check",
    "delivery": "chain_start look page svg workbook_check delivery_check",
}

SCHEMAS = {
    "core": "schema/studio_tools.json",
    "w10-code": "schema/studio_film_tools.json",
    "w17": "schema/studio_w17_tools.json",
    "workbook": "workflows/workbook/studio/studio_w17_workbook_tools.json",
    "delivery": "workflows/delivery/studio/studio_w17_delivery_tools.json",
}


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_stdio_services(self):
        listing = subprocess.check_output([str(LAUNCH), "--list"], text=True)
        self.assertCountEqual((row.split()[0] for row in listing.splitlines()), EXPECTED)
        slots = asyncio.Semaphore(4)

        async def check(profile):
            async with slots, session(profile) as (client, _):
                tools = (await client.list_tools()).tools
            self.assertCountEqual([t.name for t in tools], EXPECTED[profile].split(), profile)
            if profile in SCHEMAS:
                # Python 3.13+ strips docstring indentation; compare descriptions without it.
                live = {t.name: (inspect.cleandoc(t.description or ""), t.inputSchema) for t in tools}
                frozen = json.loads((ROOT / SCHEMAS[profile]).read_text())["tools"]
                self.assertEqual(live, {t["name"]: (inspect.cleandoc(t["description"] or ""), t["inputSchema"])
                                        for t in frozen}, profile)

        results = await asyncio.gather(*(check(p) for p in EXPECTED), return_exceptions=True)
        for name, result in zip(EXPECTED, results):
            with self.subTest(profile=name):
                if isinstance(result, BaseException):
                    raise result
