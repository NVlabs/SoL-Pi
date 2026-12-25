# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""SoL-Studio MCP for the PyMOL design -> Blender + Molecular Nodes chain (one server per run; PyMOL and
Blender stay resident). Tools: chain_start, blender, pymol, look.
chain_start(make, design) links the chain (writes the generic PyMOL dump template outputs/pml_dump.py if it does not
exist; never overwrites), runs the build once and returns ONE sheet + <= 10 fact lines. From then on, whenever the
build script, any script under outputs/ or the design changed on disk (edited by any tool), the next studio call re-runs
`bash <make> <design> outputs` exactly as a user would (subprocess; engine logs stripped) before it answers. The sheet:
per stored view, the PyMOL ray image of the design (left) next to outputs/<view>.png, or a 400x300 Cycles preview from
the camera of the same name when that PNG is missing (right). Facts: build status, atoms, render settings, design
settings, per view camera / atom footprint vs PyMOL / colour areas. Same code as the cold mol_look.py.
usage: python3 studio_mol.py <workspace> <log.jsonl>      env: BLENDER, MOL_PYTHON, TMPDIR"""
import atexit
import base64
import io
import json
import os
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
sys.path.insert(0, str(HERE))
import molkit as MK  # noqa: E402

MOL_PY = os.environ.get("MOL_PYTHON", sys.executable)
CALL_TIMEOUT = 600
MAKE_TIMEOUT = 900
TMP = Path(tempfile.mkdtemp(prefix="studio_", dir=os.environ.get("TMPDIR")))
server = FastMCP("studio")
_p = {"blender": {"proc": None, "conn": None}, "pymol": {"proc": None, "conn": None}}
_link = {"make": None, "design": None, "sig": None, "sync": None, "n_sync": 0, "truth": None, "truth_sig": None}


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def _abs(p):
    p = Path(p)
    return p if p.is_absolute() else WS / p


def _mtime(p):
    try:
        return os.stat(p).st_mtime_ns
    except OSError:
        return None


def _encode(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return ImageContent(type="image", mimeType="image/png", data=base64.b64encode(buf.getvalue()).decode())


# ------------------------------------------------------------------------------------------------ resident engines
def _start(cmd, addr_file, logname):
    addr_file.unlink(missing_ok=True)
    logf = (LOG.parent / logname).open("a")
    proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=WS)
    for _ in range(1200):
        if addr_file.exists():
            return proc
        if proc.poll() is not None:
            raise RuntimeError(f"resident process exited during start; see {logname}")
        time.sleep(0.05)
    raise RuntimeError(f"resident process did not start in 60 s; see {logname}")


def req(kind, r, timeout=CALL_TIMEOUT):
    k = _p[kind]
    try:
        if k["proc"] is None or k["proc"].poll() is not None:
            key = secrets.token_hex(16)
            af = TMP / f"{kind}.addr"
            cmd = ([os.environ["BLENDER"], "-b", "--python", str(HERE / "blender_server.py"), "--", str(af), key]
                   if kind == "blender" else [MOL_PY, "-u", "-B", str(HERE / "pymol_kernel.py"), str(af), key, str(HERE)])
            k["proc"] = _start(cmd, af, f"{kind}_resident.log")
            host, port = af.read_text().split(":")
            k["conn"] = Client((host, int(port)), authkey=bytes.fromhex(key))
        k["conn"].send(dict(r, cwd=str(WS)))
        if not k["conn"].poll(timeout):
            raise TimeoutError(f"no reply in {timeout} s (the resident process was restarted)")
        return k["conn"].recv()
    except Exception as e:  # noqa
        _kill(k)
        return {"ok": False, "text": f"resident {kind} error: {e!r}", "notes": [], "info": {}}


def _kill(k):
    p = k.get("proc")
    k["proc"], k["conn"] = None, None
    if p is not None and p.poll() is None:
        p.kill()


# ------------------------------------------------------------------------------------------------ chain
def linked():
    return _link["make"] is not None


def chain_sig():
    out = WS / "outputs"
    files = [_abs(_link["make"]), _abs(_link["design"])]
    if out.is_dir():
        files += sorted(p for p in list(out.glob("*")) + list(out.glob("*/*"))
                        if p.suffix in (".py", ".sh", ".pml") and p.is_file())
    return tuple((str(f), _mtime(f)) for f in files)


def need_sync():
    return linked() and chain_sig() != _link["sig"]


def outputs_state():
    out = WS / "outputs"
    return {p.name: _mtime(p) for p in out.glob("*") if p.is_file()} if out.is_dir() else {}


def sync(reason):
    make = _abs(_link["make"])
    _link["sig"] = chain_sig()
    if not make.is_file():
        _link["sync"] = {"ok": False, "rc": None, "secs": 0, "tail": [f"no {_link['make']} yet"], "reason": reason}
        return _link["sync"]
    before = outputs_state()
    t0 = time.time()
    env = dict(os.environ)
    try:
        p = subprocess.run(["bash", str(make.relative_to(WS)) if make.is_relative_to(WS) else str(make), _link["design"], "outputs"],
                           cwd=WS, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           timeout=MAKE_TIMEOUT, start_new_session=True)
        rc, text = p.returncode, p.stdout
    except subprocess.TimeoutExpired as e:
        rc, text = "timeout", str(e.output or "")
    after = outputs_state()
    regen = sorted(n for n, m in after.items() if before.get(n) != m and n.endswith((".blend", ".png")))
    _link["sig"] = chain_sig()   # the build may write scripts / json; they are its own products
    _link["n_sync"] += 1
    _link["sync"] = {"ok": rc == 0, "rc": rc, "secs": round(time.time() - t0, 1), "regenerated": regen, "reason": reason,
                     "n": _link["n_sync"], "tail": MK.strip_log(text) if rc != 0 else []}
    return _link["sync"]


def truth():
    d = _abs(_link["design"])
    sig = _mtime(d)
    if _link["truth"] is not None and _link["truth_sig"] == sig:
        return _link["truth"], None
    td = Path(tempfile.mkdtemp(prefix="truth_", dir=TMP))
    r = req("pymol", {"op": "truth", "design": _link["design"], "ray_dir": str(td), "out": str(td / "truth.json")})
    if not r.get("ok"):
        return None, (r.get("text") or "PyMOL failed")[-600:]
    _link["truth"], _link["truth_sig"] = json.loads((td / "truth.json").read_text()), sig
    return _link["truth"], None


def pair_blocks(head, rec):
    require_current(_link["sync"], rec, log)
    T, e = truth()
    if T is None:
        rec["paired"] = False
        return [TextContent(type="text", text="\n".join(head + [f"design could not be read in PyMOL: {e}"]))]
    blend = WS / "outputs/figure.blend"
    P, previews = None, {}
    if blend.is_file():
        td = Path(tempfile.mkdtemp(prefix="probe_", dir=TMP))
        tj = td / "truth.json"
        tj.write_text(json.dumps(T))
        missing = [v for v in T["views"] if not (WS / "outputs" / f"{v}.png").is_file()]
        r = req("blender", {"code": None, "molprobe": {"blend": str(blend), "truth": str(tj), "kit_dir": str(HERE),
                                                       "preview_dir": str(td), "preview_views": missing}})
        res = (r.get("info") or {}).get("molprobe") or {"probe": {"ok": False, "error": MK.strip_log(r.get("text"), 6)}}
        P, previews = res["probe"], res.get("previews") or {}
    sheet, fl = MK.build(T, P, WS, _link["sync"], previews)
    blocks = [TextContent(type="text", text="\n".join(l for l in head if l))] if any(head) else []
    if sheet is not None:
        blocks.append(_encode(sheet))
    blocks.append(TextContent(type="text", text="\n".join(fl)))
    rec.update(paired=sheet is not None, n_images=int(sheet is not None), n_facts=len(fl))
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
def chain_start(make: str = "outputs/make.sh", design: str = "inputs/design.pml"):
    """Link the PyMOL design -> Blender/Molecular Nodes chain. `make` = your build script, run as `bash <make> <design>
    outputs` from the workspace root; `design` = the PyMOL script with the stored views. Writes the generic PyMOL dump
    outputs/pml_dump.py if it does not exist (run the design in PyMOL and write a JSON of every atom: chain, residue,
    name, element, xyz, PyMOL colour as RGB, shown representations; plus the stored views as get_view matrices, field
    of view, transparency, background and the PDB of the atoms as the design leaves them), runs the build once (if the
    script exists) and returns the PyMOL view next to the Blender camera of the same name for every stored view, with
    <= 10 fact lines. From then on, any change of the build script, a script under outputs/ or the design re-runs the
    build at the next studio call."""
    t0 = time.time()
    rec = {"tool": "chain_start", "make": make, "design": design}
    if not _abs(design).is_file():
        return err(rec, t0, f"no design file {design}")
    tmpl = WS / "outputs/pml_dump.py"
    lines = []
    if not tmpl.exists():
        tmpl.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(HERE / "templates/pml_dump.py", tmpl)
        lines.append("wrote outputs/pml_dump.py (usage: pymol -cq outputs/pml_dump.py -- <design.pml> <out.json>)")
    _link.update(make=make, design=design, truth=None, truth_sig=None, sync=None)
    req("pymol", {"op": "load", "design": design})
    rec["sync"] = sync("chain_start")
    lines.append(f"linked: {make} re-runs as `bash {make} {design} outputs` whenever it, a script under outputs/ or the "
                 f"design changes (checked at every studio call)")
    return finish(rec, t0, pair_blocks(lines, rec))


def _pre(rec):
    if linked() and need_sync():
        rec["sync"] = sync("files changed")
        return True
    return False


def blender(code: str):
    """Run Python (bpy, Molecular Nodes importable as `import molecularnodes as mn`) in ONE resident Blender session;
    variables persist. After a build the session holds outputs/figure.blend as the build wrote it (nothing you change
    here is saved: the figure comes from your build script). Printed output and errors return as text; if chain files
    changed, the build re-runs and the sheet + facts come back too."""
    t0 = time.time()
    rec = {"tool": "blender", "code_chars": len(code or "")}
    r = req("blender", {"code": code or None})
    lines = r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    rec["ok"] = bool(r.get("ok"))
    if _pre(rec):
        return finish(rec, t0, pair_blocks(lines + ["(chain files changed: build re-run)"], rec))
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l) or "(no output)")])


def pymol(code: str):
    """Run Python in ONE resident PyMOL session (`cmd`; the design is loaded at chain_start; variables persist): read
    colours, representations, views (cmd.get_view), selections. Printed output and errors return as text."""
    t0 = time.time()
    rec = {"tool": "pymol", "code_chars": len(code or "")}
    r = req("pymol", {"op": "exec", "code": code or ""})
    lines = ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    rec["ok"] = bool(r.get("ok"))
    if _pre(rec):
        return finish(rec, t0, pair_blocks(lines + ["(chain files changed: build re-run)"], rec))
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l) or "(no output)")])


def look():
    """The chain now: re-runs the build first if the build script, a script under outputs/ or the design changed, then
    returns ONE image (per stored view: PyMOL design left, Blender camera of the same name right, from
    outputs/<view>.png or a 400x300 Cycles preview when that PNG is missing) + <= 10 fact lines."""
    t0 = time.time()
    rec = {"tool": "look"}
    if not linked():
        return err(rec, t0, "no chain yet: call chain_start(make, design)")
    _pre(rec)
    return finish(rec, t0, pair_blocks([], rec))


for _fn in (chain_start, blender, pymol, look):
    server.tool(structured_output=False)(_fn)


def _shutdown(*_):
    for k in _p.values():
        try:
            if k["conn"] is not None:
                k["conn"].send({"op": "quit"})
        except Exception:  # noqa
            pass
    time.sleep(0.2)
    for k in _p.values():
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
