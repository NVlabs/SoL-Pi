# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Print Studio (w14 family: OpenSCAD -> STL -> OrcaSlicer G-code for two printers). One stdio MCP server "studio"
per run, host side.
usage: python3 studio_print.py <workspace> <log.jsonl>
Required on PATH: openscad, orca-slicer, gcodeqc, python3.
Tools
  chain_start(build)  link your build script, run it on the host (OpenSCAD -> STL -> OrcaSlicer, however your script
                      chains them) and wait, then return the read-back QC of every STL and G-code under outputs/:
                      mesh facts + mid-height section loops, G-code header / layers / settings vs inputs/profiles,
                      wall loops with circle fits in the model frame, one sheet of printed layers
  look()              the same QC now; re-runs the linked build first if inputs or scripts changed
  openscad(argv)      one OpenSCAD 2021.01 command in the workspace root (e.g. render a test STL or echo values)
  orca(argv)          one OrcaSlicer 2.5.3 CLI command in the workspace root (slice a test STL with the profiles)
Engine calls that change a chain file trigger the build + QC. QC = gcodeqc.py of the native print-slicing skill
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
TMP = Path(tempfile.mkdtemp(prefix="studio_print_", dir=os.environ.get("TMPDIR")))
chain = SK.Chain(WS, LOG)
server = FastMCP("studio")
MAX_LINE = 3000


def qc_blocks(head, rec):
    sheet = TMP / f"sheet_{int(time.time() * 1000)}.png"
    rc, lines = SK.run_engine([sys.executable, str(PACK / "skills/native/print-slicing/scripts/gcodeqc.py"), "qc", "--outputs", "outputs", "--inputs", "inputs", "--sheet", str(sheet),
                               "--json"], WS, CALL_TIMEOUT)
    txt = "\n".join(lines)
    try:
        res = json.loads(txt[txt.index("{"):])
    except ValueError:
        rec["qc"] = "error"
        return [SK.text(head + [f"QC failed (rc={rc}):"] + lines[-20:])]
    rec["qc"] = "ok"
    out = head + [f"QC of outputs/: {len(res.get('meshes', {}))} STL, {len(res.get('gcode', {}))} G-code "
                  "(G-code read back in the model frame of the STL with the same stem; settings compared with "
                  "inputs/profiles/<printer>/ matched by printer_model):"]
    out.append(f"profiles: {json.dumps(res.get('profiles'))}")
    for kind in ("meshes", "gcode"):
        for name, v in res.get(kind, {}).items():
            s = json.dumps(v, default=str, separators=(",", ":"))
            out.append(f"{kind[:-1] if kind == 'meshes' else kind} {name}: " + (s if len(s) <= MAX_LINE else
                                                                             s[:MAX_LINE] + " ...[truncated]"))
    if head and head[0].startswith("build #"):
        # the QC of several files is long: repeat which build it follows at the end, where a tail reader looks
        out.append(f"end of QC after {head[0].split(':')[0]}")
    blocks = [SK.text(out)]
    if res.get("sheet") and Path(res["sheet"]).is_file():
        blocks.append(SK.image(res["sheet"]))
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
    the whole OpenSCAD -> STL -> OrcaSlicer chain has finished, then return the read-back QC of every STL and G-code
    under outputs/: mesh facts (watertight, bodies, bbox, volume) with the mid-height section loops; per G-code the
    header (generator, printer model, dialect, layers, max Z), extrusion per feature, CONFIG_BLOCK vs
    inputs/profiles/<printer>/ (normal OrcaSlicer rewrites included), and the printed wall loops of two layers in the
    model frame of the same-stem STL (circle fits: printed hole/boss diameters), plus one sheet of printed layers.
    Afterwards any change to inputs/ or to a script under outputs/ re-runs the build at the next studio call. Does not
    write any script for you."""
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
    """QC of every STL and G-code under outputs/ now (same facts and sheet as chain_start). If inputs or scripts
    changed since the last build, the linked build re-runs first (host waits)."""
    t0 = time.time()
    rec = {"tool": "look"}
    head = []
    if chain.stale(preview=True):
        res = chain.run_build(BUILD_TIMEOUT)
        rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
        head = chain.build_lines(res, "files changed")
    return finish(rec, t0, qc_blocks(head, rec))


def _engine(tool, exe, argv):
    t0 = time.time()
    argv = [str(a) for a in (argv or [])]
    if argv and argv[0] == exe:
        argv = argv[1:]
    rec = {"tool": tool, "n_args": len(argv)}
    rc, lines = SK.run_engine([exe] + argv, WS, CALL_TIMEOUT)
    rec["rc"] = rc
    return after_call(rec, t0, lines[-150:] + ([f"[{exe} exit code {rc}]"] if rc else []))


def openscad(argv: list[str]):
    """Run OpenSCAD 2021.01 (headless; BOSL2 on OPENSCADPATH) in the workspace root with these arguments and return its
    output, e.g. ["-o", "outputs/test.stl", "-D", "bore_d=7.2", "outputs/clip.scad"] or
    ["-o", "outputs/_try/values.echo", "outputs/clip.scad"] to see echo() values. A leading "openscad" is
    accepted. If it changed a chain file, the build + QC follow."""
    return _engine("openscad", "openscad", argv)


def orca(argv: list[str]):
    """Run the OrcaSlicer 2.5.3 command line in the workspace root and return its output, e.g.
    ["--load-settings", "inputs/profiles/bbl_x1c/machine.json;inputs/profiles/bbl_x1c/process.json",
     "--load-filaments", "inputs/profiles/bbl_x1c/filament.json", "--slice", "0", "--outputdir", "outputs/_try",
     "outputs/test.stl"] (writes outputs/_try/plate_1.gcode). A leading "orca-slicer" is accepted. --datadir, 3MF
    project input and post-processing scripts are refused. If it changed a chain file, the build + QC follow."""
    return _engine("orca", "orca-slicer", argv)


for _fn in (chain_start, look, openscad, orca):
    server.tool(structured_output=False)(_fn)

if __name__ == "__main__":
    server.run("stdio")
