# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""SciViz Studio (w11 family: ParaView -> Blender). One stdio MCP server "studio" per run, host side.
usage: python3 studio_sciviz.py <workspace> <log.jsonl>
Required on PATH: pvpython, pvbatch, vizqc, blender.
Tools
  chain_start(build)   link your build script, run it on the host (ParaView extraction -> Blender render -> colour bar,
                       however your script chains them) and wait, then return the QC of every surface / view / colour
                       bar named in inputs/spec.json: fact lines + one sheet (yours | model | diff per view)
  look()               the same QC now; re-runs the linked build first if inputs or scripts changed
  blender(code, blend) bpy code in background Blender (factory scene or a workspace .blend); printed output returns
  pvpython(code)       Python code in ParaView's pvpython (paraview.simple, vtkmodules, numpy, scipy, matplotlib) in
                       the workspace root; printed output returns
Blender/pvpython calls that change a chain file trigger the build + QC. QC = vizqc.py of the native sciviz-figures
skill (identical measurements), run with pvpython."""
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

QC = PACK / "skills/native/sciviz-figures/scripts/vizqc.py"
WS = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])
BUILD_TIMEOUT = int(os.environ.get("STUDIO_BUILD_TIMEOUT", "3000"))
CALL_TIMEOUT = int(os.environ.get("STUDIO_CALL_TIMEOUT", "900"))
TMP = Path(tempfile.mkdtemp(prefix="studio_sciviz_", dir=os.environ.get("TMPDIR")))
chain = SK.Chain(WS, LOG)
server = FastMCP("studio")


def qc_blocks(head, rec):
    sheet = TMP / f"sheet_{int(time.time() * 1000)}.png"
    rc, lines = SK.run_engine(["pvpython", str(QC), "qc", "--outputs", "outputs", "--inputs", "inputs", "--sheet",
                               str(sheet), "--json"], WS, CALL_TIMEOUT)
    txt = "\n".join(lines)
    try:
        res = json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
    except ValueError:
        rec["qc"] = "error"
        return [SK.text(head + [f"QC failed (rc={rc}):"] + lines[-20:])]
    rec["qc"] = "ok" if not res.get("error") else res["error"]
    out = head + ["QC of the surfaces, views and colour bar in inputs/spec.json (field values at YOUR surface points; "
                  "model images rasterised from YOUR surface through the spec camera, colour table and range):"]
    for k, v in res.items():
        if k != "sheet" and v is not None:
            out.append(f"{k}: {json.dumps(v, default=str)}")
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
    the whole ParaView -> Blender chain has finished, then return the QC of every output named in inputs/spec.json:
    for each surface its point/triangle counts, area, bbox, point arrays, the field value at your points against the
    iso value, your colour array against the field sampled at your points (for time series: error per time step and
    the best-matching step); for each view its size/mode/bit depth, silhouette IoU against a model image rasterised
    from your surface with the spec camera, opaque pixels on the border, median/p95 colour error in DN against the
    spec colour mapping and against wrong-pipeline models (sRGB values used as linear, decoded twice, data range);
    for the colour bar the best line matching the table (orientation, coverage, which end is low); plus one sheet
    image. Afterwards any change to inputs/ or to a script under outputs/ re-runs the build at the next studio call.
    Does not write any script for you."""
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
    """QC of the outputs named in inputs/spec.json now (same facts and sheet as chain_start). If inputs or scripts
    changed since the last build, the linked build re-runs first (host waits)."""
    t0 = time.time()
    rec = {"tool": "look"}
    head = []
    if chain.stale(preview=True):
        res = chain.run_build(BUILD_TIMEOUT)
        rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
        head = chain.build_lines(res, "files changed")
    return finish(rec, t0, qc_blocks(head, rec))


def blender(code: str, blend: str | None = None):
    """Run bpy Python in background Blender 4.5 (factory scene, or `blend` = a workspace .blend) and return what it
    prints (errors included). Blender's Python has numpy but not VTK/ParaView. Use it to test mesh building, colour
    attributes (`color_srgb` vs `color`), the view transform, camera matrices (`cam.matrix_world.to_3x3() @
    Vector((0,0,-1))`), sensor fit / field of view or a small test render. If a chain file changed by the end of the
    call, the linked build re-runs and the QC comes back."""
    t0 = time.time()
    rec = {"tool": "blender", "blend": blend, "code_chars": len(code or "")}
    cmd = ["blender", "-b"]
    if blend:
        try:
            cmd.append(str(WS / chain.rel(blend)))
        except ValueError as e:
            return finish(rec, t0, [SK.text([str(e)])])
    else:
        cmd.append("--factory-startup")
    script = TMP / f"call_{int(time.time() * 1000)}.py"
    script.write_text(code or "")
    cmd += ["--python-exit-code", "1", "--python", str(script)]
    rc, lines = SK.run_engine(cmd, WS, CALL_TIMEOUT)
    lines = [ln for ln in lines if not ln.startswith(("Blender 4.", "Read blend:", "Blender quit"))]
    rec["rc"] = rc
    return after_call(rec, t0, lines[-120:] + ([f"[blender exit code {rc}]"] if rc else []))


def pvpython(code: str):
    """Run Python code with ParaView 5.13's pvpython in the workspace root and return what it prints (errors
    included): paraview.simple (readers, Calculator, Contour, ResampleWithDataset, UpdatePipeline(time=...),
    SaveData), vtkmodules, numpy, scipy, matplotlib. Use it to inspect arrays, ranges and time steps of the inputs,
    try a filter, or check a written .vtp. If a chain file changed by the end of the call, the build + QC follow."""
    t0 = time.time()
    rec = {"tool": "pvpython", "code_chars": len(code or "")}
    script = TMP / f"pv_{int(time.time() * 1000)}.py"
    script.write_text(code or "")
    rc, lines = SK.run_engine(["pvpython", str(script)], WS, CALL_TIMEOUT)
    rec["rc"] = rc
    return after_call(rec, t0, lines[-150:] + ([f"[pvpython exit code {rc}]"] if rc else []))


for _fn in (chain_start, look, blender, pvpython):
    server.tool(structured_output=False)(_fn)

if __name__ == "__main__":
    server.run("stdio")
