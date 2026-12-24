# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""fused Studio MCP (one server per run). Tools chain_start, python, look.
Resident engines: ONE Python kernel (harness/aec_kernel.py: ifcopenshell + numpy loaded, `ifc` = the current
model.ifc) and ONE headless Chromium with a static server on outputs/site (tools/studio_browser.mjs).

chain_start(build) links inputs/ -> the agent's build step (`sh outputs/make.sh`, exactly as the user runs it) ->
outputs/site/{model.ifc, index.html}, builds once and returns ONE sheet + <= 10 fact lines (harness/aec_look.py: the
IFC drawn by ifcopenshell + a software rasteriser on the left, the page screenshot from the same view.json camera on
the right; whole model above, one storey (?storey=) below). After that every studio call first checks the chain
files (inputs/ and outputs/ outside outputs/site/): changed by this call or any other tool -> the build re-runs,
the page reloads and the call returns the new sheet + facts. look(storey) = the sheet now. Build / engine log lines
are not returned (only the tail of a failed build, without engine banners).
usage: abin/python3 studio_aec.py <workspace> <log.jsonl>        env: TMPDIR"""
import atexit
import base64
import io
import json
import os
import queue
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from multiprocessing.connection import Client
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from build_status import require_current  # noqa: E402

WS = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])
HERE = Path(__file__).resolve().parent
A = HERE.parent
sys.path.insert(0, str(HERE))
import aec_look as L  # noqa: E402

PY = os.environ.get("STUDIO_AEC_PYTHON") or sys.executable
NODE = os.environ.get("STUDIO_NODE") or "node"
CALL_TIMEOUT = 600
TMP = Path(tempfile.mkdtemp(prefix="studio_", dir=os.environ.get("TMPDIR")))
server = FastMCP("studio")
_k = {"proc": None, "conn": None}
_br = {"proc": None, "q": None}
_link = {"build": None, "sig": None, "last": None, "storey": None, "n_sync": 0}
NOISE = re.compile(r"Could not find platform dependent libraries|^Blender \d|^Blender quit|^Read (prefs|blend)|OpenBLAS|"
                   r"^\s*$|^Warning: .*(pthread|RLIMIT)|^(Info|INFO):|^Saved \"")
MANUAL = re.compile(r"make\.sh|snap\s|capture\.mjs|chromium|playwright")


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def _encode(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return ImageContent(type="image", mimeType="image/png", data=base64.b64encode(buf.getvalue()).decode())


def _kill(k):
    p = k.get("proc")
    k["proc"] = None
    for x in ("conn", "q"):
        if x in k:
            k[x] = None
    if p is not None and p.poll() is None:
        p.kill()


# ------------------------------------------------------------------------------------------------ resident kernel
def kernel_req(code):
    try:
        p = _k["proc"]
        if p is None or p.poll() is not None:
            key = secrets.token_hex(16)
            af = TMP / "kernel.addr"
            af.unlink(missing_ok=True)
            logf = (LOG.parent / "kernel_resident.log").open("a")
            _k["proc"] = subprocess.Popen([PY, "-I", str(HERE / "aec_kernel.py"), str(af), key, str(WS / "outputs/site/model.ifc")],
                                          stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=WS)
            for _ in range(1200):
                if af.exists() or _k["proc"].poll() is not None:
                    break
                time.sleep(0.05)
            if not af.exists():
                raise RuntimeError("kernel did not start; see kernel_resident.log")
            host, port = af.read_text().split(":")
            _k["conn"] = Client((host, int(port)), authkey=bytes.fromhex(key))
        _k["conn"].send({"op": "exec", "code": code, "cwd": str(WS)})
        if not _k["conn"].poll(CALL_TIMEOUT):
            raise TimeoutError(f"no reply in {CALL_TIMEOUT} s (the kernel was restarted; variables are lost)")
        return _k["conn"].recv()
    except Exception as e:  # noqa
        _kill(_k)
        return {"ok": False, "text": f"resident python kernel error: {e!r}", "notes": []}


# ------------------------------------------------------------------------------------------------ resident browser
def _reader(proc, q):
    for line in proc.stdout:
        if line.startswith("{"):
            q.put(line)
    q.put(None)


def browser_shot(query, out):
    view = json.loads((WS / "inputs/view.json").read_text())
    for attempt in (0, 1):
        try:
            p = _br["proc"]
            if p is None or p.poll() is not None:
                logf = (LOG.parent / "browser_resident.log").open("a")
                p = subprocess.Popen([NODE, str(A / "tools/studio_browser.mjs"), str(WS / "outputs/site"), "--timeout", "30"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=logf, text=True, cwd=WS)
                q = queue.Queue()
                threading.Thread(target=_reader, args=(p, q), daemon=True).start()
                _br.update(proc=p, q=q)
                first = q.get(timeout=120)
                if not first or not json.loads(first).get("ready"):
                    raise RuntimeError("browser did not start; see browser_resident.log")
            p.stdin.write(json.dumps({"out": str(out), "query": query, "size": view["image"]}) + "\n")
            p.stdin.flush()
            line = _br["q"].get(timeout=150)
            if line is None:
                raise RuntimeError("browser exited")
            return json.loads(line)
        except Exception as e:  # noqa
            _kill(_br)
            if attempt:
                return {"error": f"resident browser error: {e!r}"}


# ------------------------------------------------------------------------------------------------ link / sync / sheet
def linked():
    return _link["build"] is not None


def chain_sig():
    out = []
    site = WS / "outputs/site"
    for base in (WS / "inputs", WS / "outputs"):
        for dp, dns, fns in os.walk(base):
            if Path(dp) == site:
                dns[:] = []
                continue
            dns[:] = [d for d in dns if Path(dp, d) != site and d != "__pycache__"]
            for fn in fns:
                try:
                    st = os.stat(os.path.join(dp, fn))
                    out.append((os.path.join(dp, fn), st.st_mtime_ns, st.st_size))
                except OSError:
                    pass
    return tuple(sorted(out))


def need_sync():
    return linked() and (WS / _link["build"]).is_file() and chain_sig() != _link["sig"]


def sync(reason):
    t0 = time.time()
    try:
        p = subprocess.run(["sh", _link["build"]], cwd=WS, capture_output=True, text=True, timeout=CALL_TIMEOUT)
        rc, txt = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        rc, txt = -9, f"timeout after {CALL_TIMEOUT} s"
    tail = [ln for ln in txt.splitlines() if not NOISE.search(ln)][-6:]
    _link["sig"] = chain_sig()
    _link["n_sync"] += 1
    _link["last"] = {"ok": rc == 0, "rc": rc, "secs": round(time.time() - t0, 1), "tail": " / ".join(tail)[-500:]}
    return {"reason": reason, "ok": rc == 0, "secs": round(time.time() - t0, 2), "n": _link["n_sync"]}


def sheet_blocks(head, rec, built):
    require_current(_link["last"], rec, log)
    sh, fl, info = L.compose(WS, browser_shot, _link["last"] if built else None, _link["storey"])
    _link["storey"] = info["storey"]
    blocks = []
    if head:
        blocks.append(TextContent(type="text", text="\n".join(head)))
    blocks.append(_encode(sh))
    blocks.append(TextContent(type="text", text="\n".join(fl)))
    rec.update(n_images=1, iou=info.get("iou"), storey=info.get("storey"), ifc_secs=info.get("ifc_secs"),
               page_secs=info.get("page_secs"), n_facts=len(fl))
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
def chain_start(build: str = "outputs/make.sh", storey: str | None = None):
    """Start the building.json -> build -> IFC -> web page chain. `build` = the build script the user runs
    (`sh outputs/make.sh` from the workspace root); it may not exist yet: then the chain is linked and the next studio
    call after the script appears builds. Runs it, opens outputs/site/ in a resident headless browser and returns ONE
    image -- left: outputs/site/model.ifc drawn straight from the IFC (ifcopenshell geometry, flat view.json palette,
    hidden classes left out); right: your index.html screenshot from the same view.json camera; top row the whole
    model, bottom row one storey (?storey=, default the top storey) -- plus <= 10 fact lines (build result, IFC counts /
    relations vs building.json, AEC_VIEW vs the IFC, pixel overlap). From then on, whenever a file under inputs/ or
    outputs/ (outside outputs/site/) changed -- by this studio or by any other tool -- the next studio call rebuilds and
    reloads by itself."""
    t0 = time.time()
    rec = {"tool": "chain_start", "build": build, "storey": storey}
    b = (WS / build).resolve()
    if not str(b).startswith(str(WS) + os.sep):
        return err(rec, t0, f"build script {build} is outside the workspace")
    _link.update(build=str(b.relative_to(WS)), storey=storey or None, sig=None)
    head = [f"linked: inputs/ -> sh {_link['build']} -> outputs/site/ (resident browser); every change under inputs/ or "
            "outputs/ rebuilds and reloads at the next studio call"]
    if not b.is_file():
        _link["sig"] = chain_sig()
        rec["pending"] = True
        return finish(rec, t0, [TextContent(type="text", text="\n".join(head + [
            f"{_link['build']} does not exist yet: nothing built. Once it exists (it regenerates outputs/site/ from "
            "inputs/), the next studio call (python or look) builds and returns the sheet."]))])
    rec["sync"] = sync("chain_start")
    return finish(rec, t0, sheet_blocks(head, rec, True))


def python(code: str):
    """Run Python in ONE resident session (ifcopenshell, ifcopenshell.api / .geom / .util.element and numpy as np
    already imported; variables persist between calls; cwd = workspace root). `ifc` is outputs/site/model.ifc, reopened
    whenever the file changed. Use it to inspect the model or to edit your build files. After chain_start: if a chain
    file changed by the end of the call (this call or any other tool), the build re-runs, the page reloads and the
    call also returns the sheet and fact lines. Printed output and errors return as text."""
    t0 = time.time()
    rec = {"tool": "python", "code_chars": len(code or ""), "manual_engine": bool(MANUAL.search(code or ""))}
    r = kernel_req(code or "")
    lines = r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    rec["ok"] = bool(r.get("ok"))
    if linked():
        rec["linked"] = True
        if need_sync():
            rec["sync"] = sync("files changed")
            return finish(rec, t0, sheet_blocks([ln for ln in lines if ln] + ["(chain files changed: rebuilt)"], rec, True))
        lines.append("no chain file changed: nothing rebuilt" if (WS / _link["build"]).is_file()
                     else f"{_link['build']} does not exist yet: nothing built")
    return finish(rec, t0, [TextContent(type="text", text="\n".join(ln for ln in lines if ln) or "(no output)")])


def look(storey: str | None = None):
    """The IFC and the page side by side, now: rebuilds if a chain file changed, then returns ONE image (left the
    IFC drawn by ifcopenshell, right the page from the same camera; top whole model, bottom `?storey=NAME`) + <= 10
    fact lines. `storey` = the storey name for the bottom row (omitted: keep the last one)."""
    t0 = time.time()
    rec = {"tool": "look"}
    if not linked():
        return err(rec, t0, "no chain yet: chain_start(build) links it")
    rec["linked"] = True
    if not (WS / _link["build"]).is_file():
        return err(rec, t0, f"{_link['build']} does not exist yet: nothing to build or show")
    if storey:
        _link["storey"] = storey
    built = False
    if need_sync():
        rec["sync"] = sync("file changed on disk")
        built = True
    return finish(rec, t0, sheet_blocks([], rec, built))


for _fn in (chain_start, python, look):
    server.tool(structured_output=False)(_fn)


def _shutdown(*_):
    try:
        if _k["conn"] is not None:
            _k["conn"].send({"op": "quit"})
    except Exception:  # noqa
        pass
    try:
        if _br["proc"] is not None and _br["proc"].poll() is None:
            _br["proc"].stdin.write('{"op": "quit"}\n')
            _br["proc"].stdin.flush()
    except Exception:  # noqa
        pass
    time.sleep(0.5)
    for k in (_k, _br):
        p = k["proc"]
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=5)
            except Exception:  # noqa
                p.kill()


atexit.register(_shutdown)
signal.signal(signal.SIGTERM, lambda *a: (_shutdown(), os._exit(0)))

if __name__ == "__main__":
    try:
        server.run()
    finally:
        _shutdown()
