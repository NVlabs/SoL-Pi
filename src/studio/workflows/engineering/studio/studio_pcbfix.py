# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""PCB Fixture Studio (w07 cradle family: KiCad 9 -> STEP / IPC-D-356 -> build123d cradle). One stdio MCP server
"studio" per run, host side.
usage: python3 studio_pcbfix.py <workspace> <log.jsonl>
Required on PATH: kicad-cli, kpython, fixqc, python3.
Tools
  chain_start(build)  link your build script, run it on the host (kicad-cli exports -> cradle model, however your
                      script chains them) and wait, then return the read-back QC of outputs/cradle.step against
                      outputs/board.step and the board's IPC-D-356 pads: interference and clearance per part,
                      connector keep-outs, pogo channels (through, bore centre / diameter), locating pins per mounting
                      hole, seat support and pocket walls, plus one sheet (two plan sections and a side section)
  look()              the same QC now; re-runs the linked build first if inputs or scripts changed
  kicad(argv)         one kicad-cli 9.0.9 command in the workspace root (exports, version, help)
Engine calls that change a chain file trigger the build + QC. QC = fixqc.py of the native pcb-fixture skill
(identical measurements)."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP

HERE = Path(__file__).resolve().parent
PACK = HERE.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import studiokit as SK  # noqa: E402

WS = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])
BUILD_TIMEOUT = int(os.environ.get("STUDIO_BUILD_TIMEOUT", "3000"))
CALL_TIMEOUT = int(os.environ.get("STUDIO_CALL_TIMEOUT", "900"))
TMP = Path(tempfile.mkdtemp(prefix="studio_pcbfix_", dir=os.environ.get("TMPDIR")))
chain = SK.Chain(WS, LOG)
server = FastMCP("studio")


def qc_blocks(head, rec):
    stamp = int(time.time() * 1000)
    sheet = TMP / f"sheet_{stamp}.png"
    js = TMP / f"qc_{stamp}.json"
    rc, lines = SK.run_engine([sys.executable, str(PACK / "skills/native/pcb-fixture/scripts/fixqc.py"), "qc", "--ws", ".", "--sheet", str(sheet), "--json", str(js)], WS, CALL_TIMEOUT)
    rec["qc"] = "ok" if js.is_file() else "error"
    out = head + [f"QC (fixqc qc, rc={rc}) of outputs/cradle.step vs outputs/board.step and the IPC-D-356 pads of the "
                  "board named in inputs/cradle.json (STEP frame, mm):"] + lines[-120:]
    if head and head[0].startswith("build #"):
        out.append(f"end of QC after {head[0].split(':')[0]}")
    blocks = [SK.text(out)]
    if sheet.is_file():
        blocks.append(SK.image(str(sheet)))
        rec["n_images"] = 1
    return blocks


def finish(rec, t0, blocks):
    rec["secs"] = round(time.time() - t0, 2)
    rec.setdefault("n_images", 0)
    chain.log(rec)
    return blocks


def after_call(rec, t0, out):
    if chain.stale():
        res = chain.run_build(BUILD_TIMEOUT)
        rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
        return finish(rec, t0, [SK.text(out)] + qc_blocks(chain.build_lines(res, "files changed"), rec))
    return finish(rec, t0, [SK.text(out)])


def chain_start(build: str = "outputs/make.sh"):
    """Link your build script (run on the host as `bash <build>` from the workspace root), run it now and wait until
    the whole chain (kicad-cli STEP / IPC-D-356 exports -> your cradle model -> outputs/cradle.step) has finished,
    then return the read-back QC: cradle solids / validity / volume; overlap with the board body; per board part the
    overlap and the minimum distance (closest first); each connector's mating keep-out from inputs/cradle.json; each
    pogo target pad: channel free over the full depth, bore centre offset and diameter from ray fits; each mounting
    hole: pin present; seat support per quadrant and pocket wall length per side; and one sheet image. Afterwards any
    change to inputs/ or to a script under outputs/ re-runs the build at the next studio call. Does not write any
    script for you."""
    t0 = time.time()
    rec = {"tool": "chain_start", "build": build}
    try:
        b = chain.rel(build)
    except ValueError as e:
        return finish(rec, t0, [SK.text([str(e)])])
    if not (WS / b).is_file():
        rec["error"] = "missing build"
        return finish(rec, t0, [SK.text([f"{b} does not exist yet: write your build script first, then link it"])])
    chain.build = b
    res = chain.run_build(BUILD_TIMEOUT)
    rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
    head = chain.build_lines(res, "chain_start") + [f"linked: changes to inputs/ or scripts under outputs/ re-run "
                                                   f"`bash {b}` at the next studio call"]
    return finish(rec, t0, qc_blocks(head, rec))


def look():
    """QC of outputs/cradle.step now (same facts and sheet as chain_start). If inputs or scripts changed since the
    last build, the linked build re-runs first (host waits)."""
    t0 = time.time()
    rec = {"tool": "look"}
    head = []
    if chain.stale(preview=True):
        res = chain.run_build(BUILD_TIMEOUT)
        rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
        head = chain.build_lines(res, "files changed")
    return finish(rec, t0, qc_blocks(head, rec))


def kicad(argv: list[str]):
    """Run one KiCad 9.0.9 kicad-cli command in the workspace root and return its output, e.g. ["version"],
    ["pcb", "export", "step", "--subst-models", "-f", "-o", "outputs/_try/board.step", "inputs/board/X.kicad_pcb"],
    ["pcb", "export", "ipcd356", "-o", "outputs/_try/board.d356", "inputs/board/X.kicad_pcb"] or
    ["pcb", "export", "pos", "--format", "csv", "--units", "mm", "-o", "outputs/_try/pos.csv", "inputs/board/X.kicad_pcb"].
    A leading "kicad-cli" is accepted. If it changed a chain file, the build + QC follow."""
    t0 = time.time()
    argv = [str(a) for a in (argv or [])]
    if argv and argv[0] == "kicad-cli":
        argv = argv[1:]
    rec = {"tool": "kicad", "n_args": len(argv)}
    rc, lines = SK.run_engine(["kicad-cli"] + argv, WS, CALL_TIMEOUT)
    rec["rc"] = rc
    return after_call(rec, t0, lines[-150:] + ([f"[kicad-cli exit code {rc}]"] if rc else []))


for _fn in (chain_start, look, kicad):
    server.tool(structured_output=False)(_fn)

if __name__ == "__main__":
    server.run("stdio")
