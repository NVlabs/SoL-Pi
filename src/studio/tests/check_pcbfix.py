# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Optional PCB fixture regression. Run with the PCB Python environment (OCP)."""
import runpy
import unittest
from pathlib import Path


FIXQC = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                           "workflows/engineering/skills/native/pcb-fixture/scripts/fixqc.py"))


class FixtureReferenceTests(unittest.TestCase):
    def test_flat_and_nested_step_references(self):
        paths = [
            ["board 1", "=>[0:1:1:70]"],
            ["board 1", "LAN_CON1", "=>[0:1:1:29]"],
            ["board 1", "LAN_CON1_2", "", "=>[0:1:1:31]"],
            ["board 1", "LAN_CON10", "=>[0:1:1:29]"],
            ["board 1", "USB-UART1"],
            ["board 1", "module", "BAT1"],
        ]
        leaves = [{"name": FIXQC["_part_name"](p), "path": p} for p in paths]
        asm = {"body": 0, "leaves": leaves}
        lookup = FIXQC["leaves_of"]
        self.assertEqual(leaves[0]["name"], paths[0][-1])
        self.assertEqual(lookup(asm, "LAN_CON1"), leaves[1:3])
        self.assertEqual(lookup(asm, "USB-UART1"), [leaves[4]])
        self.assertEqual(lookup(asm, "BAT1"), [leaves[5]])
        self.assertEqual(lookup(asm, "module"), [])
        self.assertEqual(lookup(asm, "board 1"), [])


if __name__ == "__main__":
    unittest.main()
