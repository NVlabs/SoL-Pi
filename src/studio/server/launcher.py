#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Choose one stdio MCP service without importing any of the optional engines."""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Profiles sharing an adapter use a distinct STUDIO_CHAIN to register their tools.
PROFILES = {
    "core": ("server/studio_mcp.py", None),
    "w01": ("godot/harness/studio_gv3.py", None),
    "w02": ("gis/harness/studio_gis.py", None),
    "w03": ("robot/harness/studio_f2.py", "cm"),
    "w04": ("aec/harness/studio_aec.py", None),
    "w05": ("mol/studio/studio_mol.py", None),
    "w06": ("robot/harness/studio_f2.py", "bm"),
    "w07": ("pcb/harness/studio_pcb.py", None),
    "w08": ("web/harness/studio_f1.py", "bt"),
    "w09": ("web/harness/studio_f1.py", "ap"),
    "w10": ("engineering/studio/studio_video.py", None),
    "w10-code": ("engineering/studio/studio_video.py", "film"),
    "w11": ("engineering/studio/studio_sciviz.py", None),
    "w12": ("authoring/studio/studio_w12b.py", None),
    "w12a": ("authoring/studio/studio_w12.py", None),
    "w13": ("authoring/studio/studio_w13.py", None),
    "w14": ("engineering/studio/studio_print.py", None),
    "w15": ("engineering/studio/studio_photonics.py", None),
    "w16": ("engineering/studio/studio_terrain.py", None),
    **{f"w{i}": (f"authoring/studio/studio_w{i}.py", None) for i in range(17, 21)},
    "pcbfix": ("engineering/studio/studio_pcbfix.py", None),
    "workbook": ("workbook/studio/w17_workbook_server.py", None),
    "delivery": ("delivery/studio/w17_delivery_server.py", None),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", nargs="?", default="core", type=str.lower, choices=PROFILES)
    parser.add_argument("--list", action="store_true", help="show profiles and entrypoints, then exit")
    parser.add_argument("--render", action="store_true", help="w10-code only: render once from sources, then exit")
    parser.add_argument("--workspace", type=Path, default=os.environ.get("STUDIO_WORKSPACE") or ".")
    parser.add_argument("--evidence-dir", type=Path, default=os.environ.get("STUDIO_EVIDENCE_DIR"))
    args = parser.parse_args()
    if args.render and args.profile != "w10-code":
        parser.error("--render requires w10-code")
    if args.list:
        for name, (script, chain) in PROFILES.items():
            print(f"{name:10} {script}" + (f" [{chain}]" if chain else ""))
        return

    ws = args.workspace.resolve()
    if not ws.is_dir():
        parser.error(f"workspace directory does not exist: {ws}")
    ev = (args.evidence_dir or ws / ".studio").resolve()
    ev.mkdir(exist_ok=True, parents=True)
    env = os.environ.copy()
    env.update(STUDIO_WORKSPACE=str(ws), STUDIO_EVIDENCE_DIR=str(ev), PYTHONDONTWRITEBYTECODE="1")
    python = sys.executable
    # Domain tools may need their own python3 ahead of the MCP interpreter.
    # Retain the caller's order, including a wrapper's bin rather than its backend.
    requested = env.get("STUDIO_PY") or python
    bindir = os.path.dirname(os.path.abspath(requested)) if os.path.dirname(requested) else None
    path = env.get("PATH", os.defpath)
    if bindir and bindir not in path.split(os.pathsep):
        env["PATH"] = os.pathsep.join((bindir, path))
    env["STUDIO_PY"] = python
    for dest, source, default in (
        ("BLENDER", "STUDIO_BLENDER", "blender"), ("GV3_BLENDER", "STUDIO_BLENDER", "blender"),
        ("NODE", "STUDIO_NODE", "node"), ("KIT_PYTHON", "STUDIO_PY", python),
        ("PW_MODULE", "STUDIO_PW_MODULE", "playwright"),
        ("CORPUS_CHROMIUM", "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", ""),
    ):
        if env.get(source) or default:
            env.setdefault(dest, env.get(source) or default)
    script, chain = PROFILES[args.profile]
    if chain:
        env["STUDIO_CHAIN"] = chain
    if args.profile == "core":
        argv = [str(ROOT / script)]
    else:
        argv = [str(ROOT / "workflows" / script), str(ws), str(ev / f"{args.profile}_calls.jsonl")]
    if args.profile == "w10-code":
        argv.append("--render" if args.render else "--film")
    os.chdir(ws)
    os.execvpe(python, [python, "-u", *argv], env)


if __name__ == "__main__":
    main()
