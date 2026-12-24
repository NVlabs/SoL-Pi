# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""the GIS studio MCP (one server per run; QGIS and the browser stay resident in one engine kernel).
Tools: chain_start, qgis, map, look.
chain_start(build) links the chain QGIS project (inputs/) -> the agent's build step (`bash outputs/make.sh`) -> the
MapLibre page (outputs/web/index.html); where make.sh / build.py do not exist yet it writes a minimal skeleton (never
overwrites). From then on any change of the chain's files -- inputs/ and outputs/ outside outputs/web/, through a
studio call or from the shell (seen at the next studio call) -- re-runs the build exactly as a user would and returns
ONE sheet (QGIS project | page, same top-down box; page at the view.json camera) + <= 10 fact lines
(lib/gissheet.py, the same code the cold CLI runs: harness/test_studio_gis.py checks parity). Build logs are not
returned, except the tail of a failing build.
usage: <env/mcp python> studio_gis.py <workspace> <log.jsonl>
env: the chain env (genv.sh), TMPDIR"""
import atexit
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from multiprocessing.connection import Client
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from build_status import require_current  # noqa: E402

WS = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])
ROOT = Path(__file__).resolve().parents[1]
GISPY = os.environ.get("GIS_PYTHON") or sys.executable
VWRUN = os.environ.get("GIS_VWRUN")
CALL_TIMEOUT = 900
TMP = Path(tempfile.mkdtemp(prefix="studio_", dir=os.environ.get("TMPDIR")))
server = FastMCP("studio")
_k = {"proc": None, "conn": None}
_link = {"build": None, "sig": None, "ex": None, "n_sync": 0}
SHOME = LOG.parent / "studio_home"   # QGIS / Chromium profiles of the studio's processes stay in the run folder
MANUAL_EXPORT = re.compile(r"tippecanoe|pmtiles\s+convert|ogr2ogr|gdal\.(Warp|Translate|VectorTranslate)|make\.sh")
PDAL_MSG = re.compile(r"(\(PDAL Error\)[^\n]*?No such file or directory)")
NOISE = re.compile(r"PDAL|pdal_plugin|QStandardPaths|FutureWarning|warnings\.warn|^\s*$")
MAKE_SH = """#!/bin/bash
# Rebuild outputs/web/ from inputs/ (run from anywhere).
set -euo pipefail
cd "$(dirname "$0")/.."
python outputs/build.py
"""
BUILD_PY = '''"""Build outputs/web/ (index.html + data) from inputs/. Run by outputs/make.sh."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IN, OUT = ROOT / "inputs", ROOT / "outputs/web"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    # read the QGIS project in IN, write the tiles, the style and index.html to OUT


if __name__ == "__main__":
    main()
'''


def sub_env():
    SHOME.mkdir(exist_ok=True)
    return dict({k: v for k, v in os.environ.items() if k != "DISPLAY"}, HOME=str(SHOME))


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")


# ------------------------------------------------------------------------------------------------ resident kernel
def _start():
    key = secrets.token_hex(16)
    af = TMP / "kernel.addr"
    af.unlink(missing_ok=True)
    logf = (LOG.parent / "gis_kernel.log").open("a")
    proc = subprocess.Popen(([VWRUN] if VWRUN else []) + [GISPY, str(ROOT / "lib/gis_kernel.py"), str(af), key, str(WS)],
                            stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=WS, start_new_session=True,
                            env=sub_env())
    for _ in range(2400):
        if af.exists():
            host, port = af.read_text().split(":")
            _k.update(proc=proc, conn=Client((host, int(port)), authkey=bytes.fromhex(key)))
            return
        if proc.poll() is not None:
            raise RuntimeError("the engine kernel exited during start (see gis_kernel.log next to the workspace)")
        time.sleep(0.05)
    raise RuntimeError("the engine kernel did not start in 120 s")


def kernel(req, timeout=CALL_TIMEOUT):
    try:
        if _k["proc"] is None or _k["proc"].poll() is not None:
            _start()
        _k["conn"].send(req)
        if not _k["conn"].poll(timeout):
            raise TimeoutError(f"no reply in {timeout} s (the engine kernel was restarted)")
        return _k["conn"].recv()
    except Exception as e:  # noqa
        _kill()
        return {"ok": False, "text": f"engine kernel error: {e!r}", "notes": [], "info": {}}


def _kill():
    p = _k["proc"]
    _k["proc"], _k["conn"] = None, None
    if p is not None and p.poll() is None:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
                p.wait(timeout=5)
                break
            except (ProcessLookupError, PermissionError):
                break
            except subprocess.TimeoutExpired:
                continue


# ------------------------------------------------------------------------------------------------ link / sync / sheet
def linked():
    return _link["build"] is not None


def chain_sig():
    out = []
    for top in (WS / "inputs", WS / "outputs"):
        for dp, dns, fns in os.walk(top):
            dns[:] = [d for d in dns if not (Path(dp) / d == WS / "outputs/web" or d in ("__pycache__", ".git"))]
            for fn in fns:
                p = Path(dp) / fn
                try:
                    s = p.stat()
                    out.append((str(p.relative_to(WS)), s.st_mtime_ns, s.st_size))
                except OSError:
                    pass
    return tuple(sorted(out))


def need_sync():
    return linked() and chain_sig() != _link["sig"]


def sync(reason):
    t0 = time.time()
    try:
        q = subprocess.run(["bash", _link["build"]], cwd=WS, capture_output=True, text=True, timeout=1200, env=sub_env())
        out = PDAL_MSG.sub(r"\1\n", q.stdout + "\n" + q.stderr)   # QGIS' PDAL plugin messages end without a newline
        rc, tail = q.returncode, [l for l in out.splitlines() if not NOISE.search(l)][-8:]
    except subprocess.TimeoutExpired:
        rc, tail = "timeout", ["the build ran > 1200 s"]
    _link.update(ex={"ok": rc == 0, "rc": rc, "tail": tail, "secs": round(time.time() - t0, 2)}, sig=chain_sig())
    _link["n_sync"] += 1
    return {"reason": reason, "export_ok": rc == 0, "export_secs": round(time.time() - t0, 2), "n": _link["n_sync"],
            **({} if rc == 0 else {"tail": tail})}


def sheet_blocks(head, rec):
    require_current(_link["ex"], rec, log)
    ex = _link["ex"] or {}
    lines = list(head)
    if ex:
        lines.append(f"build: bash {_link['build']} " + (f"ok ({ex['secs']} s)" if ex["ok"] else f"FAILED rc {ex['rc']}:\n" + "\n".join(ex["tail"])))
    r = kernel({"op": "sheet"})
    info = r.get("info") or {}
    blocks = [TextContent(type="text", text="\n".join(l for l in lines if l))]
    if info.get("png"):
        blocks.append(ImageContent(type="image", mimeType="image/png", data=info["png"]))
        blocks.append(TextContent(type="text", text="row 1: QGIS project | page, same top-down box (terrain off); row 2: page at the view.json camera\n"
                                  + "\n".join(info.get("facts") or [])))
    else:
        blocks.append(TextContent(type="text", text="sheet failed: " + (r.get("text") or "")[-1500:]))
    rec.update(paired=bool(info.get("png")), n_images=int(bool(info.get("png"))), n_facts=len(info.get("facts") or []))
    return blocks


def finish(rec, t0, blocks):
    rec["secs"] = round(time.time() - t0, 3)
    rec.setdefault("ok", True)
    rec.setdefault("n_images", sum(isinstance(b, ImageContent) for b in blocks))
    log(rec)
    return blocks


def err(rec, t0, msg):
    rec.update(ok=False, error=str(msg)[:300], n_images=0)
    return finish(rec, t0, [TextContent(type="text", text=str(msg))])


# ------------------------------------------------------------------------------------------------ tools
def chain_start(build: str = "outputs/make.sh"):
    """Link the chain: the QGIS project in inputs/ -> your build step (`bash <build>`, default outputs/make.sh) -> the
    page outputs/web/index.html. Where outputs/make.sh and outputs/build.py do not exist yet, writes a minimal
    skeleton (never overwrites). Builds once and returns the QGIS project and your page side by side from the same
    views (top-down box; the view.json camera) with <= 10 fact lines. From then on, whenever a file in inputs/ or
    outputs/ (outside outputs/web/) has changed -- edited through this studio or in the shell -- the next studio call
    rebuilds and returns the new sheet by itself."""
    t0 = time.time()
    rec = {"tool": "chain_start", "build": build}
    b = (WS / build).resolve()
    if WS not in b.parents or b.suffix != ".sh":
        return err(rec, t0, "build must be a .sh script inside the workspace (default outputs/make.sh)")
    lines = []
    if b == WS / "outputs/make.sh" and not b.exists():
        for p, txt in ((b, MAKE_SH), (WS / "outputs/build.py", BUILD_PY)):
            if not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(txt)
                lines.append(f"wrote skeleton {p.relative_to(WS)}")
    if not b.exists():
        return err(rec, t0, f"no {build}")
    _link["build"] = str(b.relative_to(WS))
    rec["sync"] = sync("chain_start")
    lines.append(f"linked: inputs/ + outputs/ (outside outputs/web/) -> bash {_link['build']} -> outputs/web/index.html; "
                 "changed files rebuild at the next studio call")
    return finish(rec, t0, sheet_blocks(lines, rec))


def qgis(code: str):
    """Run PyQGIS code in ONE resident QGIS session: `project` is QgsProject.instance() with the workspace's .qgz
    loaded (re-read when the file changes), qgis.core is imported (with sip and qgis._3d as q3, 3D types registered);
    variables persist between calls. Use it to inspect layers, renderers, 3D symbols, expressions. Printed output and
    errors return as text. After chain_start: if chain files changed by the end of the call, the build re-runs and
    the call also returns the new sheet."""
    t0 = time.time()
    rec = {"tool": "qgis", "code_chars": len(code or ""), "manual_export": bool(MANUAL_EXPORT.search(code or ""))}
    r = kernel({"op": "exec", "code": code or ""})
    lines = r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    rec["ok"] = bool(r.get("ok"))
    if linked():
        rec["linked"] = True
        if need_sync():
            rec["sync"] = sync("files changed")
            return finish(rec, t0, sheet_blocks(lines + ["(chain files changed: rebuilt)"], rec))
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l) or "(no output)")])


def map(js: str):  # noqa: A001
    """Evaluate JavaScript in your page (outputs/web/index.html, served locally, 1024x640, resident between calls;
    reopened after a rebuild). `map` is window.map; give an expression (e.g. `map.getStyle().layers.length`) or a
    function body with `return`; await is allowed. Returns the result as JSON. A changed chain is rebuilt first."""
    t0 = time.time()
    rec = {"tool": "map", "code_chars": len(js or "")}
    pre = []
    if linked() and need_sync():
        rec["sync"] = sync("files changed")
        ex = _link["ex"]
        pre.append("(chain files changed: rebuilt, " + ("ok" if ex["ok"] else "FAILED:\n" + "\n".join(ex["tail"])) + ")")
    require_current(_link["ex"], rec, log)
    r = kernel({"op": "js", "code": js or "null", "stamp": _link["n_sync"]})
    rec["ok"] = bool(r.get("ok"))
    lines = pre + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l) or "(no output)")])


def look():
    """The QGIS project and your page side by side now (rebuilds first if chain files changed): one image (row 1:
    QGIS render | page, same top-down box, terrain off; row 2: page at the view.json camera) + <= 10 fact lines."""
    t0 = time.time()
    rec = {"tool": "look"}
    if not linked():
        return err(rec, t0, "no chain yet: call chain_start() first")
    rec["linked"] = True
    if need_sync():
        rec["sync"] = sync("file changed on disk")
    return finish(rec, t0, sheet_blocks([], rec))


for _fn in (chain_start, qgis, map, look):
    server.tool(structured_output=False)(_fn)


def _shutdown(*_):
    try:
        if _k["conn"] is not None:
            _k["conn"].send({"op": "quit"})
            _k["conn"].poll(10)
    except Exception:  # noqa
        pass
    p = _k["proc"]
    if p is not None:
        try:
            p.wait(timeout=10)
        except Exception:  # noqa
            pass
    _kill()


atexit.register(_shutdown)
signal.signal(signal.SIGTERM, lambda *a: (_shutdown(), os._exit(0)))

if __name__ == "__main__":
    try:
        server.run()
    finally:
        _shutdown()
