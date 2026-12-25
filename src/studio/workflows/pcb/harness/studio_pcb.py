# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""the studio MCP server (one per run). Chain: KiCad board -> the agent's build (kicad-cli STEP export +
the agent's build123d script) -> the case STEP files, with a resident CAD kernel (build123d loaded, the target held in
memory) and a resident Blender (Workbench renders). Tools: chain_start, cad, look.
chain_start(build, source) writes a starting make.sh / enclosure.py where they do not exist yet (never overwrites),
links them, runs the build once and returns ONE sheet + <= 10 fact lines. After that, every edit to a chain file (the
build script, the source, any .py / .sh / .json under outputs/ outside outputs/build/, the .kicad_pcb), whether made
through `cad` or by any other tool, triggers the agent's own build (`bash <build>`) at the next studio call, reloads the
target and returns the sheet. Sheet: source row (board.step as KiCad exported it) above target row (case + board),
same cameras (iso, top, -y, +x, -x, one section). Build output is not returned on success (engine logs stripped); on a
failure only the error lines come back.
Sheets and facts come from pcbkit.py + render_views.py, the same code the cold path runs.
usage: python3 studio_pcb.py <workspace> <log.jsonl>        env: BLENDER, TMPDIR (+ the agent's PATH)"""
import atexit
import base64
import io
import json
import os
import re
import secrets
import shutil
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
HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import pcbkit as K  # noqa: E402

PY = sys.executable
CALL_TIMEOUT = 900
BUILD_TIMEOUT = 900
TMP = Path(tempfile.mkdtemp(prefix="studio_", dir=os.environ.get("TMPDIR")))
server = FastMCP("studio")
_r = {"cad": {"proc": None, "conn": None}, "blender": {"proc": None, "conn": None}}
_link = {"build": None, "source": None, "sig": None, "section": None, "n_sync": 0, "last_build": None}
_cache = {"key": None, "img": None, "facts": None}
MANUAL_EXPORT = re.compile(r"kicad-cli\s+pcb\s+export|export_step\s*\(|make\.sh")
ERR_LINE = re.compile(r"error|traceback|exception|failed|not found|no such|invalid|line \d+|\w+Error", re.I)


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def _start(cmd, addr_file, logname):
    addr_file.unlink(missing_ok=True)
    logf = (TMP / logname).open("a")
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=WS)
    for _ in range(2400):
        if addr_file.exists():
            return proc
        if proc.poll() is not None:
            raise RuntimeError(f"resident process exited during start ({logname})")
        time.sleep(0.05)
    raise RuntimeError(f"resident process did not start in 120 s ({logname})")


def _kill(k):
    p = k.get("proc")
    k["proc"], k["conn"] = None, None
    if p is not None and p.poll() is None:
        p.kill()


def resident(kind, req):
    k = _r[kind]
    try:
        if k["proc"] is None or k["proc"].poll() is not None:
            key = secrets.token_hex(16)
            af = TMP / f"{kind}.addr"
            if kind == "cad":
                cmd = [PY, "-I", str(HERE / "pcb_kernel.py"), str(af), key, str(HERE)]
            else:
                cmd = [os.environ["BLENDER"], "-b", "--factory-startup", "--python", str(HERE / "render_views.py"), "--",
                       "--serve", str(af), key]
            k["proc"] = _start(cmd, af, f"{kind}_resident.log")
            host, port = af.read_text().split(":")
            k["conn"] = Client((host, int(port)), authkey=bytes.fromhex(key))
        k["conn"].send(req)
        if not k["conn"].poll(CALL_TIMEOUT):
            raise TimeoutError(f"no reply in {CALL_TIMEOUT} s (restarted)")
        return k["conn"].recv()
    except Exception as e:  # noqa
        _kill(k)
        return {"ok": False, "text": f"resident {kind} error: {e!r}", "info": {}}


# ------------------------------------------------------------------------------------------------ link / sync / sheet
def linked():
    return _link["build"] is not None


def chain_files():
    out = {_link["build"], _link["source"]}
    od = WS / "outputs"
    if od.is_dir():
        for p in od.rglob("*"):
            rel = p.relative_to(WS).as_posix()
            if p.is_file() and not rel.startswith("outputs/build/") and p.suffix in (".py", ".sh", ".json", ".toml", ".yaml", ".yml"):
                out.add(rel)
    out |= {p.relative_to(WS).as_posix() for p in (WS / "inputs").rglob("*.kicad_pcb")}
    return sorted(x for x in out if x)


def chain_sig():
    return K.sig(WS, chain_files())


def need_sync():
    return linked() and chain_sig() != _link["sig"]


def run_build():
    t0 = time.time()
    cmd = f"bash {_link['build']}"
    try:
        q = subprocess.run(["bash", _link["build"]], cwd=WS, capture_output=True, text=True, timeout=BUILD_TIMEOUT,
                           stdin=subprocess.DEVNULL)
        rc, text = q.returncode, (q.stdout or "") + (q.stderr or "")
    except subprocess.TimeoutExpired:
        rc, text = "timeout", f"build did not finish in {BUILD_TIMEOUT} s"
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    tail = [l[:200] for l in lines if ERR_LINE.search(l)][-6:] or [l[:200] for l in lines[-4:]]
    return {"cmd": cmd, "rc": rc, "secs": time.time() - t0, "tail": tail if rc != 0 else []}


def sync(reason):
    b = run_build()
    _link.update(sig=chain_sig(), last_build=b)
    _link["n_sync"] += 1
    return {"reason": reason, "export_ok": b["rc"] == 0, "export_secs": round(b["secs"], 2), "n": _link["n_sync"]}


def sheet_blocks(head, rec):
    require_current(_link["last_build"], rec, log)
    td = TMP / "target"
    key = (K.sig(WS, list(K.FILES.values())), _link["section"], id(_link["last_build"]))
    if key == _cache["key"]:                     # nothing changed since the last sheet: the same sheet, no re-render
        img, fl = _cache["img"], _cache["facts"]
        blocks = [TextContent(type="text", text="\n".join(l for l in head if l))] if any(head) else []
        blocks += ([img] if img is not None else []) + [TextContent(type="text", text="\n".join(fl))]
        rec.update(paired=img is not None, n_images=int(img is not None), facts=len(fl), cached=True)
        return blocks
    r = resident("cad", {"op": "target", "ws": str(WS), "td": str(td), "cwd": str(WS), "section": _link["section"],
                         "build": _link["last_build"]})
    if not r.get("ok"):
        _link["section"] = None
        return [TextContent(type="text", text="\n".join(head + [(r.get("text") or "target failed")[-600:]]))]
    job, fl = r["info"]["job"], r["info"]["facts"]
    img = None
    if job is not None:
        shutil.rmtree(job["out_dir"], ignore_errors=True)
        rr = resident("blender", {"op": "render", "job": job})
        if rr.get("ok"):
            png = TMP / "sheet.png"
            K.compose(job, png)
            img = ImageContent(type="image", mimeType="image/png", data=base64.b64encode(png.read_bytes()).decode())
        else:
            fl = fl + ["render failed: " + (rr.get("error") or rr.get("text") or "")[-200:]]
    blocks = [TextContent(type="text", text="\n".join(l for l in head if l))] if any(head) else []
    if img is not None:
        blocks.append(img)
    blocks.append(TextContent(type="text", text="\n".join(fl)))
    rec.update(paired=img is not None, n_images=int(img is not None), facts=len(fl))
    _cache.update(key=key if img is not None else None, img=img, facts=fl)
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


def _rel(p):
    q = (WS / p).resolve()
    if WS not in q.parents:
        raise ValueError(f"{p} is outside the workspace")
    return q.relative_to(WS).as_posix()


# ------------------------------------------------------------------------------------------------ tools
def chain_start(build: str = "outputs/make.sh", source: str = "outputs/enclosure.py"):
    """Start the KiCad -> STEP -> build123d chain. `build` = your build script (run as `bash <build>` from the
    workspace root), `source` = the CAD script you edit. Writes a starting make.sh (STEP export + `python3 <source>`) and
    a starting enclosure script where these files do not exist yet (never overwrites), links them, runs the build once
    and returns one sheet: the board as KiCad exported it (top row) and the case with the board in it (bottom row), from
    the same cameras, with <= 10 fact lines (clearance, interference, overlap, what sticks out). From then on any edit
    to the build, the source or another script under outputs/ (through this studio or any other tool) re-runs the build
    at the next studio call and returns the new sheet."""
    t0 = time.time()
    rec = {"tool": "chain_start", "build": build, "source": source}
    try:
        build, source = _rel(build), _rel(source)
    except ValueError as e:
        return err(rec, t0, e)
    lines = []
    for rel, tpl in ((build, "make.sh"), (source, "enclosure.py")):
        p = WS / rel
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            t = (HERE / "templates" / tpl).read_text()
            if tpl == "make.sh":
                t = t.replace("outputs/enclosure.py", source)
            p.write_text(t)
            p.chmod(0o755)
            lines.append(f"wrote {rel} (starting point; edit freely)")
        else:
            lines.append(f"kept your {rel}")
    _link.update(build=build, source=source, section=None)
    rec["sync"] = sync("chain_start")
    lines.append(f"linked: an edit to {build}, {source} or another script under outputs/ re-runs `bash {build}` at the next studio call")
    return finish(rec, t0, sheet_blocks(lines, rec))


def cad(code: str):
    """Run Python in ONE resident CAD session (build123d imported with `from build123d import *`, numpy as np;
    variables persist). After a build, `board` (the PCB solid), `parts` (its component solids), `base` and `lid` hold
    the current STEP files. Use it to measure or try geometry, or to edit files. If a chain file changed by the end of
    the call (this call or any other tool), the build re-runs and the call returns the new sheet with fact lines.
    Printed output and errors return as text."""
    t0 = time.time()
    rec = {"tool": "cad", "code_chars": len(code or ""), "manual_export": bool(MANUAL_EXPORT.search(code or ""))}
    r = resident("cad", {"op": "exec", "code": code or "", "cwd": str(WS)})
    lines = ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    rec["ok"] = bool(r.get("ok"))
    if linked():
        rec["linked"] = True
        if need_sync():
            rec["sync"] = sync("files changed")
            return finish(rec, t0, sheet_blocks(lines + ["(chain files changed: rebuilt)"], rec))
        lines.append("no chain file changed: nothing rebuilt")
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l) or "(no output)")])


def look(section: str | None = None):
    """The sheet now: the board as KiCad exported it above the case with the board in it, same cameras (iso, top,
    -y, +x, -x, section), with <= 10 fact lines. Rebuilds before the sheet if a chain file changed. section = the cut plane of the
    last column in STEP coordinates, e.g. "y=-95.5" or "x=150" or "z=1.0" (default: y through the board's middle);
    it is kept for later sheets."""
    t0 = time.time()
    rec = {"tool": "look", "section": section}
    if not linked():
        return err(rec, t0, "no chain yet: look works after chain_start(build, source) has linked a build")
    rec["linked"] = True
    if section is not None:
        _link["section"] = section or None
    if need_sync():
        rec["sync"] = sync("file changed on disk")
    return finish(rec, t0, sheet_blocks([], rec))


for _fn in (chain_start, cad, look):
    server.tool(structured_output=False)(_fn)


def _shutdown(*_):
    for k in _r.values():
        try:
            if k["conn"] is not None:
                k["conn"].send({"op": "quit"})
        except Exception:  # noqa
            pass
    time.sleep(0.2)
    for k in _r.values():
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
