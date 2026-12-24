# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Photonics Studio (w15 family: gdsfactory -> GDS -> KLayout batch DRC with the SiEPIC EBeam deck). One stdio MCP
server "studio" per run, host side.
usage: python3 studio_photonics.py <workspace> <log.jsonl>
Required on PATH: python3 with gdsfactory, klayout, siepic-drc, layqc.
Tools
  chain_start(build)  link your build script, run it on the host (layout script -> GDS -> DRC, however your script
                      chains them) and wait, then return the read-back QC of every GDS under outputs/: DBU/grid,
                      hierarchy and placements, layers, SiEPIC pins, bend circle fits, narrowest Si gaps, the items of
                      its DRC report (outputs/**/<stem>.lyrdb) with locations, a picture with the DRC markers
  look()              the same QC now; re-runs the linked build first if inputs or scripts changed
  klayout(argv)       one KLayout 0.30.14 batch command in the workspace root (-b / -zz is added if missing)
  siepic_drc(layout, report, topcell)  the frozen SiEPIC EBeam deck on one layout -> .lyrdb + per-category counts
Engine calls that change a chain file trigger the build + QC. QC = layqc.py of the native photonics-layout skill
(identical measurements)."""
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
BUILD_TIMEOUT = int(os.environ.get("STUDIO_BUILD_TIMEOUT", "1800"))
CALL_TIMEOUT = int(os.environ.get("STUDIO_CALL_TIMEOUT", "900"))
TMP = Path(tempfile.mkdtemp(prefix="studio_phot_", dir=os.environ.get("TMPDIR")))
chain = SK.Chain(WS, LOG, script_suffixes=(".sh", ".py", ".json", ".csv", ".txt", ".yaml", ".yml", ".toml", ".rb",
                                           ".drc", ".lydrc", ".lym"))
server = FastMCP("studio")
MAX_GDS = 4


def layouts():
    out = WS / "outputs"
    if not out.is_dir():
        return []
    g = [p for p in sorted(out.rglob("*")) if p.suffix.lower() in (".gds", ".oas") and p.is_file()
         and not any(part.startswith("_") or part.startswith(".") for part in p.relative_to(out).parts)]
    return g[:MAX_GDS]


def report_for(gds):
    cands = [p for p in (WS / "outputs").rglob(gds.stem + ".lyrdb")
             if not any(part.startswith("_") for part in p.relative_to(WS / "outputs").parts)]
    return cands[0] if cands else None


def qc_blocks(head, rec):
    gl = layouts()
    if not gl:
        rec["qc"] = "no layout"
        return [SK.text(head + ["QC: no .gds/.oas under outputs/ yet"])]
    out = head + [f"QC of outputs/: {len(gl)} layout(s) (layqc, KLayout Python module 0.30.14):"]
    img = None
    for i, g in enumerate(gl):
        rel = g.relative_to(WS).as_posix()
        rdb = report_for(g)
        png = TMP / f"qc_{int(time.time() * 1000)}_{i}.png"
        cmd = [sys.executable, str(PACK / "skills/native/photonics-layout/scripts/layqc.py"), rel] + (["--rdb", rdb.relative_to(WS).as_posix()] if rdb else []) + \
            (["--png", str(png)] if img is None else [])
        rc, lines = SK.run_engine(cmd, WS, CALL_TIMEOUT)
        out += [f"--- {rel}" + (f" (DRC report {rdb.relative_to(WS).as_posix()})" if rdb else
                                " (no <stem>.lyrdb DRC report under outputs/ yet)")]
        out += lines[-120:] + ([f"[layqc exit code {rc}]"] if rc else [])
        if img is None and png.is_file():
            img = png
    if head and head[0].startswith("build #"):
        out.append(f"end of QC after {head[0].split(':')[0]}")
    rec["qc"] = "ok"
    blocks = [SK.text(out)]
    if img is not None:
        blocks.append(SK.image(img))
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
    the whole chain (layout script -> GDS -> SiEPIC DRC) has finished, then return the read-back QC of every GDS under
    outputs/: DBU and grid, cell hierarchy with the placements in the top cell, layers, SiEPIC pins (PinRec path
    centre / direction / width + label), bends (circle fits: centreline radius, width, local minimum radius), the
    narrowest Si-Si gaps, and the items of its DRC report (outputs/**/<stem>.lyrdb: category, cell, location), plus a
    picture (whole cell + zoom on the first DRC marker / narrowest gap / first bend). Afterwards any change to inputs/
    or to a script under outputs/ re-runs the build at the next studio call. Does not write any script for you."""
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
    """QC of every GDS under outputs/ now (same facts and picture as chain_start). If inputs or scripts changed since
    the last build, the linked build re-runs first (host waits)."""
    t0 = time.time()
    rec = {"tool": "look"}
    head = []
    if chain.stale(preview=True):
        res = chain.run_build(BUILD_TIMEOUT)
        rec["build_rc"], rec["build_secs"] = res["rc"], res["secs"]
        head = chain.build_lines(res, "files changed")
    return finish(rec, t0, qc_blocks(head, rec))


def klayout(argv: list[str]):
    """Run KLayout 0.30.14 in batch mode in the workspace root and return its output, e.g. ["-b", "-v"] or
    ["-b", "-r", "outputs/_try/measure.rb", "-rd", "gds=outputs/wg_route.gds"] (Ruby or Python macro / DRC script with
    -rd name=value variables). "-b" is added if neither -b nor -zz is given (no GUI on the host). A leading "klayout" is
    accepted. If it changed a chain file, the build + QC follow."""
    t0 = time.time()
    argv = [str(a) for a in (argv or [])]
    if argv and argv[0] == "klayout":
        argv = argv[1:]
    if "-b" not in argv and "-zz" not in argv:
        argv = ["-b"] + argv
    rec = {"tool": "klayout", "n_args": len(argv)}
    rc, lines = SK.run_engine(["klayout"] + argv, WS, CALL_TIMEOUT)
    rec["rc"] = rc
    return after_call(rec, t0, lines[-150:] + ([f"[klayout exit code {rc}]"] if rc else []))


def siepic_drc(layout: str, report: str = "", topcell: str = ""):
    """Run the frozen SiEPIC EBeam PDK DRC deck (unmodified, KLayout 0.30.14 batch) on one layout of the workspace and
    return the violation count per category; the report (.lyrdb, default outputs/_try/<stem>.lyrdb) can be read with
    look() / layqc --rdb. Same as `siepic-drc LAYOUT REPORT [TOPCELL]` in the shell. If it changed a chain file, the
    build + QC follow."""
    t0 = time.time()
    rec = {"tool": "siepic_drc"}
    try:
        lay = chain.rel(layout)
        rep = chain.rel(report or f"outputs/_try/{Path(layout).stem}.lyrdb")
    except ValueError as e:
        return finish(rec, t0, [SK.text([str(e)])])
    rc, lines = SK.run_engine(["siepic-drc", lay, rep] + ([topcell] if topcell else []), WS, CALL_TIMEOUT)
    rec["rc"] = rc
    return after_call(rec, t0, lines[-60:] + [f"report: {rep}"] + ([f"[siepic-drc exit code {rc}]"] if rc else []))


for _fn in (chain_start, look, klayout, siepic_drc):
    server.tool(structured_output=False)(_fn)

if __name__ == "__main__":
    server.run("stdio")
