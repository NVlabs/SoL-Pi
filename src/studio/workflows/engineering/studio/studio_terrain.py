# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Terrain Studio (w16 family: GDAL -> Blender). One stdio MCP server "studio" per run, host side.
usage: python3 studio_terrain.py <workspace> <log.jsonl>
Required on PATH: GDAL tools + GIS python3, blender.
Tools
  chain_start(build)   link your build script, run it on the host (GDAL mosaic -> Blender render -> georeference, however
                       your script chains them) and wait, then return QC of outputs/dem_mosaic.tif + outputs/relief.tif:
                       one sheet (relief | Lambert model | ray-marched shadows) + fact lines
  look()               the same QC now; re-runs the linked build first if inputs or scripts changed
  blender(code, blend) bpy code in background Blender (factory scene or a workspace .blend); printed output returns
  gdal(argv)           one GDAL/PROJ command-line tool (gdalinfo, gdalwarp, ...) in the workspace; output returns
Blender/GDAL calls that change a chain file trigger the build + QC. QC = reliefqc.py of the native terrain-relief skill
(identical measurements), run with the GIS python."""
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

QC = PACK / "skills/native/terrain-relief/scripts/reliefqc.py"
WS = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])
BUILD_TIMEOUT = int(os.environ.get("STUDIO_BUILD_TIMEOUT", "3000"))
CALL_TIMEOUT = int(os.environ.get("STUDIO_CALL_TIMEOUT", "900"))
TMP = Path(tempfile.mkdtemp(prefix="studio_terrain_", dir=os.environ.get("TMPDIR")))
chain = SK.Chain(WS, LOG)
server = FastMCP("studio")
GDAL_TOOLS = {"gdalinfo", "gdalwarp", "gdal_translate", "gdaldem", "gdalbuildvrt", "gdallocationinfo", "gdaltransform",
              "gdalsrsinfo", "gdal_calc", "gdal_merge", "gdal_fillnodata", "gdal", "projinfo", "cs2cs", "ogrinfo",
              "ogr2ogr", "gdal_rasterize"}


def qc_blocks(head, rec):
    sheet = TMP / f"sheet_{int(time.time() * 1000)}.png"
    rc, lines = SK.run_engine(["python3", str(QC), "qc", "--outputs", "outputs", "--inputs", "inputs", "--sheet",
                               str(sheet), "--json"], WS, CALL_TIMEOUT)
    txt = "\n".join(lines)
    try:
        res = json.loads(txt[txt.index("{"):])
    except ValueError:
        rec["qc"] = "error"
        return [SK.text(head + [f"QC failed (rc={rc}):"] + lines[-20:])]
    rec["qc"] = "ok" if not res.get("error") else res["error"]
    if (WS / "inputs/view.json").is_file():
        out = head + ["QC of outputs/dem_before.tif, dem_after.tif, view_before.png, view_after.png (camera from "
                      "inputs/view.json; model skylines, Lambert shading and shadows from YOUR DEMs, spec sun):"]
    else:
        out = head + ["QC of outputs/dem_mosaic.tif + outputs/relief.tif (Lambert model and shadows from YOUR mosaic, "
                      "spec sun / exaggeration):"]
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
    the whole GDAL -> Blender chain has finished, then return the QC of outputs/dem_mosaic.tif and outputs/relief.tif:
    grid facts (CRS, pixel size, -tap alignment, size, valid fraction, height range), relief grid/encoding, the
    correlation and gain of the relief against a Lambert model from your mosaic and against controls (sun opposite,
    N/S flip, cos(lat) x-slopes, exaggeration 1), cast-shadow pixels and how dark they are, plus one sheet image.
    Perspective view tasks (inputs/view.json) instead get: DEM grid facts, the camera derived from view.json (map
    position, ground height, meridian convergence, grid heading, focal length in px), rendered vs model skylines of
    view_before/view_after (row error, best horizontal shift), shading of the visible terrain vs the spec sun, cast
    shadows, whether the cut shows on the skyline, and a sheet with both renders and skylines. Afterwards any change to inputs/ or to a script under outputs/ re-runs the build at the next studio call. Does not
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
    """QC of the task outputs now (relief map: dem_mosaic.tif + relief.tif; perspective view: dem_before/dem_after +
    view_before/view_after; same facts and sheet as chain_start). If inputs or
    scripts changed since the last build, the linked build re-runs first (host waits)."""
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
    prints (errors included). Blender's Python has numpy but not GDAL. Use it to test mesh building, sun orientation
    (`sun.matrix_world.to_3x3() @ Vector((0,0,1))`), camera framing or a small test render. If a chain file changed by
    the end of the call, the linked build re-runs and the QC comes back."""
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


def gdal(argv: list[str]):
    """Run one GDAL/PROJ command-line tool in the workspace root and return its output, e.g.
    ["gdalinfo", "-stats", "inputs/tiles/tile_east.tif"], ["gdallocationinfo", "-valonly", "-wgs84",
    "outputs/dem_mosaic.tif", "9.52", "47.14"], ["gdalsrsinfo", "-o", "proj4", "EPSG:32632"]. Allowed: gdalinfo,
    gdalwarp, gdal_translate, gdaldem, gdalbuildvrt, gdallocationinfo, gdaltransform, gdalsrsinfo, gdal_calc,
    gdal_merge, gdal_fillnodata, gdal, projinfo, cs2cs, ogrinfo, ogr2ogr, gdal_rasterize. If it changed a chain file,
    the build + QC follow."""
    t0 = time.time()
    argv = [str(a) for a in (argv or [])]
    rec = {"tool": "gdal", "argv0": argv[0] if argv else None, "n_args": len(argv)}
    if not argv or argv[0] not in GDAL_TOOLS:
        rec["error"] = "not allowed"
        return finish(rec, t0, [SK.text([f"allowed tools: {sorted(GDAL_TOOLS)}"])])
    rc, lines = SK.run_engine(argv, WS, CALL_TIMEOUT)
    rec["rc"] = rc
    return after_call(rec, t0, lines[-150:] + ([f"[exit code {rc}]"] if rc else []))


for _fn in (chain_start, look, blender, gdal):
    server.tool(structured_output=False)(_fn)

if __name__ == "__main__":
    server.run("stdio")
