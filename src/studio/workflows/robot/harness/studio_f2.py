# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""fused Studio MCP (one server per run; the source engine and MuJoCo stay resident).
STUDIO_CHAIN=cm -> tools chain_start, cad, mujoco, look      (resident CAD kernel: python with build123d loaded)
STUDIO_CHAIN=bm -> tools chain_start, blender, mujoco, look  (resident Blender)
Both: a resident MuJoCo kernel (`mujoco` tool: m / d of the chain's scene, reloaded when the scene changes).

chain_start(source, exporter, scene, from_file) = kit-init (same templates, kit/robokit.py) + link + first export + the
first sheet and facts. After that every source edit through the studio (a `blender` call that changes the scene:
fingerprint in the resident Blender, saved automatically; a `cad` call after which the CAD script / exporter changed
on disk) re-runs the agent's exporter exactly as a user would (`python3 <exporter>` / `blender -b <source> --python
<exporter>`, subprocess), reloads the MuJoCo model and returns ONE sheet (source row above MuJoCo row, same named
camera, at the shown joint configurations) + <= 10 fact lines. Files changed on disk by other tools (an editor, the
shell) sync at the next studio call. look(camera, qpos) = kit-pair: the pair for the current state.
Sheets and facts come from kit/robokit.py (+ kit/cm_probe.py / kit/bm_probe.py), the same code kit-pair runs;
the only difference is resident engines + automatic sync.
usage: python3 studio_f2.py <workspace> <log.jsonl>
env: STUDIO_CHAIN, BLENDER, KIT_PYTHON, TMPDIR"""
import atexit
import base64
import io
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
HERE = Path(__file__).resolve().parent
KIT = HERE.parent / "kit"
sys.path.insert(0, str(KIT))
import robokit as RK  # noqa: E402

CHAIN = os.environ.get("STUDIO_CHAIN", "cm")
PY = sys.executable
CALL_TIMEOUT = 600
TMP = Path(tempfile.mkdtemp(prefix="studio_", dir=os.environ.get("TMPDIR")))
server = FastMCP("studio")
_bl = {"proc": None, "conn": None, "session_file": None}
_k = {"cad": {"proc": None, "conn": None}, "mujoco": {"proc": None, "conn": None}}
_link = {"cfg": None, "sig": None, "ex": None, "poses": None, "camera": None, "n_sync": 0}
MANUAL_EXPORT = re.compile(r"export_mjcf|--python\s+\S*export|write_scene\s*\(")


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def _maybe_json(v):
    if isinstance(v, str) and v.strip()[:1] in "{[":
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v
    return v


def _encode(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return ImageContent(type="image", mimeType="image/png", data=base64.b64encode(buf.getvalue()).decode())


def _abs(p):
    return RK._abs(WS, p)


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


def _call(conn, req, timeout=CALL_TIMEOUT):
    conn.send(req)
    if not conn.poll(timeout):
        raise TimeoutError(f"no reply in {timeout} s (the resident process was restarted)")
    return conn.recv()


# ------------------------------------------------------------------------------------------------ resident Blender
def blender_req(req):
    try:
        p = _bl["proc"]
        if p is None or p.poll() is not None:
            key = secrets.token_hex(16)
            af = TMP / "blender.addr"
            _bl["proc"] = _start([os.environ["BLENDER"], "-b", "--factory-startup", "--python", str(HERE / "blender_server.py"), "--",
                                  str(af), key], af, "blender_resident.log")
            host, port = af.read_text().split(":")
            _bl["conn"] = Client((host, int(port)), authkey=bytes.fromhex(key))
        r = _call(_bl["conn"], req)
        _bl["session_file"] = (r.get("info") or {}).get("file")
        return r
    except Exception as e:  # noqa
        _kill(_bl)
        return {"ok": False, "text": f"resident Blender error: {e!r}", "notes": [], "info": {}}


# ------------------------------------------------------------------------------------------------ resident kernels
def kernel_req(kind, req):
    k = _k[kind]
    try:
        p = k["proc"]
        if p is None or p.poll() is not None:
            key = secrets.token_hex(16)
            af = TMP / f"{kind}.addr"
            cmd = [PY, "-I", str(HERE / "py_kernel.py"), kind, str(af), key, str(KIT)]
            if kind == "mujoco" and _link["cfg"]:
                cmd.append(str(_abs(_link["cfg"]["scene"])))
            k["proc"] = _start(cmd, af, f"{kind}_kernel.log")
            host, port = af.read_text().split(":")
            k["conn"] = Client((host, int(port)), authkey=bytes.fromhex(key))
        return _call(k["conn"], dict(req, cwd=str(WS)))
    except Exception as e:  # noqa
        _kill(k)
        return {"ok": False, "text": f"resident {kind} kernel error: {e!r}", "notes": [], "info": {}}


def _kill(k):
    p = k.get("proc")
    k["proc"], k["conn"] = None, None
    if p is not None and p.poll() is None:
        p.kill()


# ------------------------------------------------------------------------------------------------ link / sync / pair
def linked():
    return _link["cfg"] is not None


def chain_sig():
    c = _link["cfg"]
    files = [_abs(c["source"]), _abs(c["exporter"]), _abs(c["exporter"]).parent / "mjcf_writer.py"]
    return tuple((str(f), RK._mtime(f)) for f in files)


def need_sync():
    return linked() and chain_sig() != _link["sig"]


def sync(reason):
    c = _link["cfg"]
    t0 = time.time()
    ex = RK.export(WS, c)
    _link.update(ex=ex, sig=chain_sig())
    _link["n_sync"] += 1
    return {"reason": reason, "export_ok": bool(ex.get("ok")), "export_secs": ex.get("secs"), "scene_rewritten": ex.get("scene_rewritten"),
            "n": _link["n_sync"], "secs": round(time.time() - t0, 2)}


def probe(poses, camera):
    """-> (probe result, poses used). Same functions kit-pair runs cold."""
    c = _link["cfg"]
    if CHAIN == "cm":
        r = kernel_req("cad", {"op": "describe", "exporter": str(_abs(c["exporter"])), "root": str(WS)})
        pr = (r.get("info") or {}).get("probe") or {"ok": False, "error": r.get("text") or "CAD kernel failed"}
        model = pr.get("model") if pr.get("ok") else None
        RK.check_camera("cm", model, camera)
        joints = (model.get("joints") or {}) if model else None
        return pr, (RK.norm_poses(poses, joints) if poses else None) or RK.KIN.default_poses(joints or {})
    src = _abs(c["source"])
    if not src.is_file():
        return {"ok": False, "error": f"no source file {c['source']}"}, poses or [{}]
    td = Path(tempfile.mkdtemp(prefix="probe_", dir=TMP))
    job = dict(RK.bm_job(WS, c, poses or None, td, camera), kit_dir=str(KIT))
    r = blender_req({"cwd": str(WS), "open": str(src), "code": None, "kitprobe": job})
    pr = (r.get("info") or {}).get("kitprobe") or {"ok": False, "error": (r.get("text") or "Blender probe failed")[-600:]}
    if pr.get("ok") and poses:
        RK.norm_poses(poses, pr["model"].get("joints") or {})
    return pr, pr.get("poses") or poses or [{}]


def pair_blocks(head, rec):
    require_current(_link["ex"], rec, log)
    c = _link["cfg"]
    try:
        pr, poses = probe(_link["poses"], _link["camera"])
    except ValueError as e:
        _link["poses"] = _link["camera"] = None
        return [TextContent(type="text", text="\n".join(head + [f"error: {e}"]))]
    model = pr.get("model") if pr.get("ok") else None
    sheet, fl, cam = RK.build_pair(CHAIN, model, pr, poses, _abs(c["scene"]), _link["ex"], _link["camera"])
    text = list(head) + ["source row above MuJoCo row (camera " + str(cam) + "; poses " + " | ".join(RK.pose_label(q) for q in poses) + ")"]
    blocks = [TextContent(type="text", text="\n".join(l for l in text if l))]
    if sheet is not None:
        blocks.append(_encode(sheet))
    blocks.append(TextContent(type="text", text="\n".join(fl)))
    rec.update(paired=sheet is not None, n_images=int(sheet is not None), poses=poses, camera=cam,
               facts_mismatch=sum(("MISMATCH" in l) or ("PENETRATION" in l) for l in fl))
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
def chain_start(source: str, exporter: str, scene: str | None = None, from_file: str | None = None):
    """Links a source file (CAD script or .blend) to its MJCF exporter and MuJoCo, exports once, shows both side by side.
    Start the source -> MJCF -> MuJoCo chain (call this first). `source` = the file you edit (a CAD script .py, or a
    .blend), `exporter` = the export script (.py; run as `python3 <exporter>` for a CAD script, `blender -b <source>
    --python <exporter>` for a .blend), `scene` = the MJCF it writes (default <exporter dir>/mjcf/scene.xml),
    `from_file` = copied to `source` if the source does not exist yet. Writes a generic exporter template and
    mjcf_writer.py where they do not exist yet (never overwrites; fill the exporter's EDIT block -- its describe() is
    also what the source row is drawn from), links source -> exporter -> MuJoCo, exports once and returns the source
    and MuJoCo side by side from the same named camera with <= 10 fact lines. From then on every source edit through
    this studio is exported and reloaded by itself."""
    t0 = time.time()
    rec = {"tool": "chain_start", "source": source, "exporter": exporter, "scene": scene, "from_file": from_file}
    try:
        lines, cfg = RK.init(WS, source, exporter, scene, from_file)
        if cfg["chain"] != CHAIN:
            raise ValueError(f"this studio runs the {'CAD script' if CHAIN == 'cm' else 'Blender'} chain: source must be a "
                             f"{'.py CAD script' if CHAIN == 'cm' else '.blend'} file")
    except ValueError as e:
        return err(rec, t0, e)
    _link.update(cfg=cfg, poses=None, camera=None)
    if CHAIN == "bm" and _abs(cfg["source"]).is_file():
        sf = _bl["session_file"]
        if sf and os.path.abspath(sf) == str(_abs(cfg["source"])):
            blender_req({"cwd": str(WS), "code": None, "link_save": str(_abs(cfg["source"])), "force_save": True})
        r = blender_req({"cwd": str(WS), "open": str(_abs(cfg["source"])), "code": None})
        lines += [n for n in r.get("notes", []) if n]
    kernel_req("mujoco", {"op": "set_scene", "scene": str(_abs(cfg["scene"]))})
    rec["sync"] = sync("chain_start")
    lines += [RK.edit_hint(cfg), f"linked: every source edit through this studio now runs {cfg['exporter']} and reloads {cfg['scene']}"]
    return finish(rec, t0, pair_blocks(lines, rec))


def cad(code: str):
    """Runs Python in a resident build123d CAD session; edits to the chain's files there are re-exported to MuJoCo.
    Run Python in ONE resident CAD session (build123d already imported; variables persist between calls). Use it to
    try geometry, or to edit the CAD script / exporter files. After chain_start: if the chain's source, exporter or
    mjcf_writer.py changed on disk by the end of the call (this call or any other tool), the exporter re-runs, MuJoCo
    reloads and the call returns the source and MuJoCo side by side with fact lines. Printed output and errors return
    as text."""
    t0 = time.time()
    rec = {"tool": "cad", "code_chars": len(code or ""), "manual_export": bool(MANUAL_EXPORT.search(code or ""))}
    r = kernel_req("cad", {"op": "exec", "code": code or ""})
    lines = ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    rec["ok"] = bool(r.get("ok"))
    if linked():
        rec["linked"] = True
        if need_sync():
            rec["sync"] = sync("files changed")
            return finish(rec, t0, pair_blocks(lines + ["(chain files changed: re-exported)"], rec))
        lines.append("no chain file changed: nothing re-exported")
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l) or "(no output)")])


def blender(code: str = "", file: str | None = None):
    """Runs Python (bpy) in a resident Blender session; scene edits on the chain's source are re-exported to MuJoCo.
    Run Python (bpy) in ONE resident Blender session (the scene stays loaded between calls). After chain_start the
    session is on the chain's source: a call whose code changes the scene saves the .blend, re-runs the exporter,
    reloads MuJoCo and returns the source and MuJoCo side by side with fact lines. `file` opens another .blend in the
    session (not synced). Printed output and errors return as text."""
    t0 = time.time()
    rec = {"tool": "blender", "code_chars": len(code or ""), "file": file, "manual_export": bool(MANUAL_EXPORT.search(code or ""))}
    if not linked():
        req = {"cwd": str(WS), "code": code or None}
        if file:
            req["open"] = str(_abs(file))
        r = blender_req(req)
        info = r.get("info") or {}
        lines = r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
        lines.append(json.dumps({k: info.get(k) for k in ("file", "unsaved_changes", "cameras") if k in info}))
        rec.update(ok=bool(r.get("ok")), linked=False)
        return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l))])
    c = _link["cfg"]
    src = str(_abs(c["source"]))
    req = {"cwd": str(WS), "code": code or None, "fingerprint": True, "link_save": src}
    if file:
        req["open"] = str(_abs(file))
    elif _bl["session_file"] is None and Path(src).is_file():
        req["open"] = src
    r = blender_req(req)
    info = r.get("info") or {}
    lines = r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    on_src = bool(info.get("file")) and os.path.abspath(info["file"]) == src
    rec.update(ok=bool(r.get("ok")), linked=True, changed=bool(info.get("changed")), auto_saved=bool(info.get("auto_saved")), on_source=on_src)
    if info.get("auto_saved"):
        lines.append(f"(saved {c['source']} automatically)")
    if r.get("ok") and info.get("changed") and not on_src:
        lines.append(f"the session file is not the chain's source {c['source']}: not synced (open it with file=\"{c['source']}\")")
    if need_sync():
        rec["sync"] = sync("scene changed" if info.get("changed") and on_src else "file changed on disk")
        return finish(rec, t0, pair_blocks(lines, rec))
    if r.get("ok"):
        lines.append("no source change: nothing re-exported")
    lines.append(json.dumps({k: info.get(k) for k in ("file", "unsaved_changes", "cameras") if k in info}))
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l))])


def mujoco(code: str):
    """Runs Python in a resident MuJoCo session holding the chain's scene as `m` (MjModel) and `d` (MjData).
    Run Python in ONE resident MuJoCo session: `m` (MjModel) and `d` (MjData) hold the chain's scene, reloaded when
    the scene changed (re-export); `mujoco` and `np` are imported; variables persist. Use it to simulate, test
    actuators, search poses. Before running, a changed source / exporter is re-exported first. Printed output and
    errors return as text."""
    t0 = time.time()
    rec = {"tool": "mujoco", "code_chars": len(code or ""), "manual_export": bool(MANUAL_EXPORT.search(code or ""))}
    pre = []
    if linked() and need_sync():
        rec["sync"] = sync("files changed")
        ex = _link["ex"]
        pre.append("(chain files changed: re-exported, " + ("ok" if ex.get("ok") else "FAILED: " + (ex.get("err_tail") or "")[-300:]) + ")")
    require_current(_link["ex"], rec, log)
    r = kernel_req("mujoco", {"op": "exec", "code": code or ""})
    lines = pre + r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
    rec["ok"] = bool(r.get("ok"))
    return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l) or "(no output)")])


def look(camera: str | None = None, qpos: list | dict | str | None = None):
    """Renders the chain's source and its MuJoCo scene side by side from one camera, with fact lines.
    The chain's source and MuJoCo side by side, now: re-exports first if the source or the exporter changed, then
    renders the source and the MuJoCo scene from the same named camera at 1-4 joint configurations into ONE image
    (source row above MuJoCo row) + <= 10 fact lines. qpos = {joint: radians} or a list of them ({} = home), or
    "j1=0.5,j2=-0.2;home"; default home, 25 % and 75 % of every joint range. camera = a camera name (a .blend may name
    another Blender camera the scene also has). Omitted values keep the last view."""
    t0 = time.time()
    rec = {"tool": "look"}
    if not linked():
        return err(rec, t0, "no chain yet: call chain_start(source, exporter, scene, from_file) first")
    rec["linked"] = True
    qpos = _maybe_json(qpos)
    try:
        if qpos is not None:
            _link["poses"] = RK.norm_poses(qpos)
    except (ValueError, TypeError) as e:
        return err(rec, t0, f"bad qpos: {e}")
    if camera is not None:
        _link["camera"] = camera or None
    if need_sync():
        rec["sync"] = sync("file changed on disk")
    return finish(rec, t0, pair_blocks([], rec))


TOOLS = {"cm": (("chain_start", chain_start), ("cad", cad), ("mujoco", mujoco), ("look", look)),
         "bm": (("chain_start", chain_start), ("blender", blender), ("mujoco", mujoco), ("look", look))}
for _name, _fn in TOOLS[CHAIN]:
    server.tool(structured_output=False)(_fn)

# one factual MCP resource (findability only; the tools above are unchanged)
START_SIG = {"cm": 'chain_start(source="outputs/cad/<name>.py", exporter="outputs/export_mjcf.py", from_file="inputs/<start>.py")',
             "bm": 'chain_start(source="outputs/<name>.blend", exporter="outputs/export_mjcf.py", from_file="inputs/<name>.blend")'}


def start_text():
    rows = [f"- `{n}`: {f.__doc__.strip().splitlines()[0]}" for n, f in TOOLS[CHAIN]]
    return "\n".join([
        f"# SoL Studio (MCP server `studio`, {'CAD script' if CHAIN == 'cm' else 'Blender'} -> MJCF -> MuJoCo chain)", "",
        "Tools of this server:", *rows, "",
        "`chain_start` call signature (from the sol-studio skill):", "", f"    {START_SIG[CHAIN]}", "",
        "Tool names: `mcp__studio__chain_start`, `mcp__studio__look`, ... (Codex code mode: `tools.mcp__studio__chain_start(...)`,",
        "listed in `ALL_TOOLS`; Claude Code: `mcp__studio__chain_start`). They are MCP tools, not MCP resources;",
        "this page is the server's only resource.", ""])


@server.resource("studio://start", name="SoL Studio: start here", mime_type="text/markdown",
                 description="What the studio server's tools are and the chain_start call signature.")
def studio_start() -> str:
    return start_text()


def _shutdown(*_):
    for k in [_bl, _k["cad"], _k["mujoco"]]:
        try:
            if k["conn"] is not None:
                k["conn"].send({"op": "quit"})
        except Exception:  # noqa
            pass
    time.sleep(0.2)
    for k in [_bl, _k["cad"], _k["mujoco"]]:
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
