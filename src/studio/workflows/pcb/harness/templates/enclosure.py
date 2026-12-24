#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Case around the populated board in outputs/board.step (written by studio chain_start as a starting point; edit freely).
usage: python3 outputs/enclosure.py BOARD.kicad_pcb outputs/board.step  -> outputs/enclosure_base.step, enclosure_lid.step
Everything stays in KiCad's STEP coordinates (x = pcb x, y = -pcb y, z up from the board's bottom face)."""
import sys

from build123d import Box, Pos, export_step, import_step

# ---- EDIT: parameters ------------------------------------------------------------------------------------------------
GAP = 1.0             # populated board -> inside of the case
WALL = FLOOR = ROOF = 1.6
SPLIT_ABOVE_BOARD = 1.0   # parting plane height above the board's top face
# ----------------------------------------------------------------------------------------------------------------------


def box(x0, y0, z0, x1, y1, z1):
    return Pos((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2) * Box(x1 - x0, y1 - y0, z1 - z0)


def main(pcb, step):
    solids = list(import_step(step).solids())
    bbs = [s.bounding_box() for s in solids]
    board = max(range(len(solids)), key=lambda i: bbs[i].size.X * bbs[i].size.Y)   # the PCB: largest in xy
    lo = [min(b.min.X for b in bbs), min(b.min.Y for b in bbs), min(b.min.Z for b in bbs)]
    hi = [max(b.max.X for b in bbs), max(b.max.Y for b in bbs), max(b.max.Z for b in bbs)]
    c0 = [lo[0] - GAP, lo[1] - GAP, lo[2] - GAP]
    c1 = [hi[0] + GAP, hi[1] + GAP, hi[2] + GAP]
    o0 = [c0[0] - WALL, c0[1] - WALL, c0[2] - FLOOR]
    o1 = [c1[0] + WALL, c1[1] + WALL, c1[2] + ROOF]
    z_split = bbs[board].max.Z + SPLIT_ABOVE_BOARD

    base = box(*o0[:2], o0[2], *o1[:2], z_split) - box(*c0, *c1[:2], z_split + 1)
    lid = box(*o0[:2], z_split, *o1) - box(*c0[:2], z_split - 1, *c1)
    # ---- EDIT: supports, openings, windows ... (cut from / add to `base` and `lid`) ----------------------------------

    export_step(base, "outputs/enclosure_base.step")
    export_step(lid, "outputs/enclosure_lid.step")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "outputs/board.step")
