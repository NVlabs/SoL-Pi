# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""fused studio MCP for the heavy Blender kit -> glTF -> Godot chain (one server per run).
Tools: chain_start, blender, look.
chain_start(source, build, game, preview) scaffolds the build where files are missing (outputs/make.sh, a generic
outputs/export_kit.py with an EDIT block, game/kit_import.gd + pinned game/kit.glb.import + game/kit.tscn; never
overwrites), opens the source in ONE warm Blender (the heavy scene stays loaded), links source -> build -> Godot and
returns a digest of the build contract with the first sheet.
Sync: every studio call first checks the chain (the source .blend, every file under the build's directory except
logs and the Godot cache). A change of the source or of a build file (make.sh, *.py, *.gd, *.import, *.tscn, ...) runs
the agent's own build exactly as a user would (`bash <build>` from the workspace root, subprocess); then the game
directory is mirrored into a stage project in the run dir, re-imported by a resident headless Godot editor (TCP
plugin: scan + reimport; cold `--import` fallback) and captured by a resident Godot viewer (Xvfb + llvmpipe,
gl_compatibility, 960x540, the checker's capture recipe) from the preview cameras.
Sheet: ONE image, the source as authored (warm Blender, EEVEE, each prop at the LOD its band picks for that camera,
under the preview's sun, cached per source state) above the Godot capture, same cameras, + <= 10 fact lines (build,
per prop: placement, LOD count / triangles / ranges vs lod_switch_m, collider type, scale, PBR values vs the source;
anything else in the kit; import warnings). Engine logs are never returned (counted / first message only).
usage: <py> studio_gv3.py <workspace> <log.jsonl>
env: GV3_BLENDER (Blender launcher), GV3_GODOT (Godot launcher); everything is written under <workspace> (the
build) and <workspace>/../studio (stage, logs, sheets, engine homes)."""
import atexit
import base64
import hashlib
import io
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from multiprocessing.connection import Client
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from build_status import require_current  # noqa: E402

WS = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])
HERE = Path(__file__).resolve().parent
TPL = HERE.parent / "kit/templates"
ST = LOG.parent / "godot"
STAGE = ST / "stage"
BLENDER = os.environ.get("GV3_BLENDER", "blender")
GODOT = os.environ.get("GV3_GODOT", "godot")
CALL_TIMEOUT = 900
TILE = (480, 270)
DISPLAY = ["--rendering-method", "gl_compatibility", "--rendering-driver", "opengl3", "--resolution", "960x540"]
SCRIPT_SUFFIX = {".sh", ".py", ".gd", ".import", ".tscn", ".tres", ".godot", ".cfg", ".gdshader", ".uid", ".txt", ".toml"}
SCENE_SUFFIX = {".glb", ".gltf", ".fbx", ".obj", ".dae", ".blend"}
IGNORE_DIRS = {".godot", "__pycache__", ".git"}
MANUAL_EXPORT = re.compile(r"export_scene\.gltf|make\.sh|--import\b|save_png|render\.render")
server = FastMCP("studio")
LOCK = threading.Lock()
_bl = {"proc": None, "conn": None, "session_file": None, "thread": None}
_ed = {"proc": None, "sock": None, "file": None, "log": None, "broken": False}
_vw = {"proc": None, "sock": None, "file": None, "sig": None}
_link = {"cfg": None, "sig": None, "manifest": {}, "n_sync": 0, "build": None, "imp": None, "cap": None,
         "scene_changes": 0, "src": {}, "preview": None}


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def _abs(p):
    p = Path(p)
    return p if p.is_absolute() else WS / p


def _rel(p):
    try:
        return str(Path(p).relative_to(WS))
    except ValueError:
        return str(p)


def _env(home=None):
    e = dict(os.environ)
    if home:
        Path(home).mkdir(parents=True, exist_ok=True)
        e.update(HOME=str(home), VW_GODOT_USER_ROOT=str(home))
    e["TMPDIR"] = str(ST / "tmp")
    (ST / "tmp").mkdir(parents=True, exist_ok=True)
    return e


def _killpg(p):
    if p is None:
        return
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        p.wait(timeout=5)
    except Exception:  # noqa
        pass
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ------------------------------------------------------------------------------------------------ warm Blender
def blender_req(req, timeout=CALL_TIMEOUT):
    try:
        p = _bl["proc"]
        if p is None or p.poll() is not None:
            key = secrets.token_hex(16)
            ST.mkdir(parents=True, exist_ok=True)
            af = ST / "blender.addr"
            af.unlink(missing_ok=True)
            with (ST / "blender_resident.log").open("a") as lf:
                _bl["proc"] = subprocess.Popen(
                    [BLENDER, "-b", "--factory-startup", "--python", str(HERE / "blender_server.py"), "--", str(af), key],
                    stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    cwd=WS, env=_env(ST / "bhome"), start_new_session=True)
            for _ in range(2400):
                if af.exists() or _bl["proc"].poll() is not None:
                    break
                time.sleep(0.05)
            if not af.exists():
                raise RuntimeError("resident Blender did not start")
            host, port = af.read_text().split(":")
            _bl["conn"] = Client((host, int(port)), authkey=bytes.fromhex(key))
        c = _bl["conn"]
        c.send(req)
        if not c.poll(timeout):
            raise TimeoutError(f"no reply in {timeout} s (the resident Blender was restarted)")
        r = c.recv()
        _bl["session_file"] = (r.get("info") or {}).get("file")
        return r
    except Exception as e:  # noqa
        _kill_bl()
        return {"ok": False, "text": f"resident Blender error: {e!r}", "notes": [], "info": {}}


def _kill_bl():
    p = _bl["proc"]
    _bl["proc"], _bl["conn"], _bl["session_file"] = None, None, None
    _killpg(p)


def _bl_open_async():
    src = str(_abs(_link["cfg"]["source"]))
    t = threading.Thread(target=lambda: blender_req({"cwd": str(WS), "open": src, "code": None}), daemon=True)
    t.start()
    _bl["thread"] = t


def _bl_wait():
    t = _bl.get("thread")
    if t is not None:
        t.join()
        _bl["thread"] = None


# ------------------------------------------------------------------------------------------------ resident Godot
class Line:
    """JSON-line TCP client"""

    def __init__(self, port, proc, timeout=180):
        t0 = time.time()
        while True:
            try:
                self.s = socket.create_connection(("127.0.0.1", port), 0.5)
                break
            except OSError:
                if proc.poll() is not None:
                    raise RuntimeError(f"exited rc={proc.returncode} during start")
                if time.time() - t0 > timeout:
                    raise RuntimeError(f"did not listen in {timeout} s")
                time.sleep(0.1)
        self.f = self.s.makefile("rw")

    def cmd(self, timeout=CALL_TIMEOUT, **kw):
        self.s.settimeout(timeout)
        self.f.write(json.dumps(kw) + "\n")
        self.f.flush()
        line = self.f.readline()
        if not line:
            raise RuntimeError("connection closed")
        return json.loads(line)

    def close(self):
        try:
            self.s.close()
        except Exception:  # noqa
            pass


def _godot(args, logname, home, port_env=None, port=None):
    e = _env(home)
    if port_env:
        e[port_env] = str(port)
    with (ST / logname).open("ab") as lf:
        return subprocess.Popen([GODOT] + [str(a) for a in args], stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=STAGE, env=e, start_new_session=True)


def _stop(k):
    if k.get("sock") is not None:
        try:
            k["sock"].cmd(timeout=5, cmd="quit")
        except Exception:  # noqa
            pass
        k["sock"].close()
    _killpg(k.get("proc"))
    k["proc"], k["sock"] = None, None


def cold_import():
    t0 = time.time()
    lf = ST / "godot_import_cold.log"
    off = lf.stat().st_size if lf.exists() else 0
    p = _godot(["--headless", "--path", STAGE, "--import"], "godot_import_cold.log", ST / "ghome")
    try:
        rc = p.wait(timeout=900)
    except subprocess.TimeoutExpired:
        rc = "timeout"
    _killpg(p)
    return {"mode": "cold", "rc": rc, "secs": round(time.time() - t0, 2), **_log_issues(lf, off)}


def _log_issues(lf, off, end_mark=None):
    try:
        with open(lf, "rb") as f:
            f.seek(off)
            txt = f.read().decode(errors="replace")
    except OSError:
        txt = ""
    errs = [l.strip() for l in txt.splitlines() if l.startswith(("ERROR", "SCRIPT ERROR", "USER ERROR"))]
    warns = [l.strip() for l in txt.splitlines() if l.startswith(("WARNING", "USER WARNING"))]
    first = (errs or warns or [""])[0]
    return {"errors": len(errs), "warnings": len(warns), "first": first[:200]}


def editor_import(force):
    """-> import record. Resident headless editor with the gv_studio plugin; cold import if it is not usable."""
    if _ed["broken"]:
        return cold_import()
    t0 = time.time()
    try:
        if _ed["proc"] is None or _ed["proc"].poll() is not None:
            _stop(_ed)
            if not (STAGE / ".godot").exists():
                ci = cold_import()   # first import of the stage, then the editor starts warm
                if ci["rc"] != 0:
                    return ci
            port = _free_port()
            _ed["log"] = ST / "godot_editor.log"
            _ed["proc"] = _godot(["--headless", "-e", "--path", STAGE], "godot_editor.log", ST / "ghome", "GVS_EDITOR_PORT", port)
            _ed["sock"] = Line(port, _ed["proc"], timeout=240)
            _ed["sock"].cmd(timeout=240, cmd="ping")
        off = _ed["log"].stat().st_size
        r = _ed["sock"].cmd(cmd="import", reimport=force)
        time.sleep(0.2)
        return {"mode": "resident", "rc": 0, "secs": round(time.time() - t0, 2), "scan": len(r.get("scan_reimported", [])),
                "forced": len(r.get("forced", [])), **_log_issues(_ed["log"], off)}
    except Exception as e:  # noqa
        _stop(_ed)
        _ed["broken"] = True
        r = cold_import()
        r["editor_error"] = repr(e)[:200]
        return r


def capture(outdir, cams, restart):
    t0 = time.time()
    try:
        if restart or _vw["proc"] is None or _vw["proc"].poll() is not None:
            _stop(_vw)
            port = _free_port()
            _vw["proc"] = _godot(["--path", STAGE] + DISPLAY + ["-s", "res://_gvs/view.gd", "--", port], "godot_view.log", ST / "ghome")
            _vw["sock"] = Line(port, _vw["proc"], timeout=180)
        outdir.mkdir(parents=True, exist_ok=True)
        r = _vw["sock"].cmd(cmd="look", scene="res://_gvs/preview.tscn", out=str(outdir), cams=cams)
        r["secs"] = round(time.time() - t0, 2)
        return r
    except Exception as e:  # noqa
        _stop(_vw)
        return {"error": f"Godot viewer: {e!r}"[:300], "secs": round(time.time() - t0, 2)}


# ------------------------------------------------------------------------------------------------ preview cameras
def parse_preview(path):
    txt = Path(path).read_text()
    nodes = re.split(r"\n(?=\[)", txt)
    cams, sun, floor = [], None, {"size": 80.0, "albedo": [0.42, 0.44, 0.46], "rough": 0.9}
    for blk in nodes:
        m = re.match(r'\[node name="([^"]+)" type="(\w+)"', blk)
        tf = re.search(r"transform = Transform3D\(([^)]*)\)", blk)
        v = [float(x) for x in tf.group(1).split(",")] if tf else [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
        rows, origin = [v[0:3], v[3:6], v[6:9]], v[9:12]
        if m and m.group(2) == "Camera3D":
            fv = re.search(r"\nfov = ([\d.]+)", blk)
            cams.append({"name": m.group(1), "rows": rows, "origin": origin, "fov": float(fv.group(1)) if fv else 75.0})
        elif m and m.group(2) == "DirectionalLight3D" and sun is None:
            en = re.search(r"\nlight_energy = ([\d.]+)", blk)
            sun = {"rows": rows, "energy": float(en.group(1)) if en else 1.0}
    sz = re.search(r"PlaneMesh[^\[]*?size = Vector2\(([\d.]+), ([\d.]+)\)", txt)
    if sz:
        floor["size"] = float(sz.group(1))
    al = re.search(r"albedo_color = Color\(([\d.]+), ([\d.]+), ([\d.]+)", txt)
    if al:
        floor["albedo"] = [float(al.group(i)) for i in (1, 2, 3)]
    return {"cams": cams, "sun": sun, "floor": floor}


# ------------------------------------------------------------------------------------------------ chain / sync
def linked():
    return _link["cfg"] is not None


def chain_files():
    c = _link["cfg"]
    out = {}
    src = _abs(c["source"])
    roots = [_abs(c["build"]).parent]
    for f in [src, _abs(c["preview"])]:
        try:
            st = f.stat()
            out[str(f)] = (st.st_mtime_ns, st.st_size)
        except OSError:
            out[str(f)] = None
    for r in roots:
        for dp, dns, fns in os.walk(r):
            dns[:] = [d for d in dns if d not in IGNORE_DIRS]
            for fn in fns:
                if fn.endswith((".log", ".blend1")):
                    continue
                f = os.path.join(dp, fn)
                try:
                    st = os.stat(f)
                    out[f] = (st.st_mtime_ns, st.st_size)
                except OSError:
                    pass
    return out


def is_script(f):
    return Path(f).suffix.lower() in SCRIPT_SUFFIX or Path(f).name in ("Makefile",)


def changed_files():
    old, new = _link["sig"] or {}, chain_files()
    return [f for f in set(old) | set(new) if old.get(f) != new.get(f)], new


def need_sync():
    return linked() and changed_files()[0] != []


def run_build():
    c = _link["cfg"]
    t0 = time.time()
    n = _link["n_sync"]
    lf = ST / "builds" / f"build_{n:03d}.log"
    lf.parent.mkdir(parents=True, exist_ok=True)
    with lf.open("wb") as L:
        p = subprocess.Popen(["bash", str(_abs(c["build"]).relative_to(WS))], cwd=WS, stdout=L, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, env=dict(os.environ), start_new_session=True)
        try:
            rc = p.wait(timeout=1800)
        except subprocess.TimeoutExpired:
            rc = "timeout"
        _killpg(p)
    txt = lf.read_text(errors="replace")
    errl = [l.strip() for l in txt.splitlines() if re.search(r"Traceback|Error|error:|ERROR|No such file|not found|command not found", l)
            and not l.startswith(("Blender ", "Read blend", "Fra:"))]
    return {"rc": rc, "secs": round(time.time() - t0, 1), "err": errl[-3:], "log": str(lf)}


def _sha(f):
    h = hashlib.sha1()
    with open(f, "rb") as F:
        for b in iter(lambda: F.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def mirror():
    """outputs game dir -> stage (content changes only; the stage keeps the editor's own .import / .uid sidecars until
    the agent's version of that file changes). -> (changed rel paths, project_changed)"""
    g = _abs(_link["cfg"]["game"])
    man = _link["manifest"]
    seen, changed = set(), []
    STAGE.mkdir(parents=True, exist_ok=True)
    if g.is_dir():
        for dp, dns, fns in os.walk(g):
            dns[:] = [d for d in dns if d not in IGNORE_DIRS]
            for fn in fns:
                f = Path(dp) / fn
                rel = str(f.relative_to(g))
                if rel.startswith("_gvs/") or rel.startswith("addons/gv_studio/"):
                    continue
                seen.add(rel)
                h = _sha(f)
                if man.get(rel) != h:
                    d = STAGE / rel
                    d.parent.mkdir(parents=True, exist_ok=True)
                    d.unlink(missing_ok=True)
                    shutil.copyfile(f, d)
                    man[rel] = h
                    changed.append(rel)
    for rel in [r for r in man if r not in seen]:
        (STAGE / rel).unlink(missing_ok=True)
        del man[rel]
        changed.append(rel)
    proj_changed = "project.godot" in changed
    if proj_changed or not (STAGE / "addons/gv_studio/plugin.gd").exists():
        inject()
    return changed, proj_changed


def inject():
    (STAGE / "_gvs").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HERE / "godot/view.gd", STAGE / "_gvs/view.gd")
    shutil.copyfile(_abs(_link["cfg"]["preview"]), STAGE / "_gvs/preview.tscn")
    pd = STAGE / "addons/gv_studio"
    pd.mkdir(parents=True, exist_ok=True)
    for fn in ("plugin.cfg", "plugin.gd"):
        shutil.copyfile(HERE / "godot/addons/gv_studio" / fn, pd / fn)
    pg = STAGE / "project.godot"
    if pg.exists():
        t = pg.read_text()
        if "[editor_plugins]" not in t:
            pg.write_text(t.rstrip("\n") + '\n\n[editor_plugins]\n\nenabled=PackedStringArray("res://addons/gv_studio/plugin.cfg")\n')
        elif "gv_studio" not in t:
            pg.write_text(re.sub(r'(\[editor_plugins\][^\[]*?enabled=PackedStringArray\()', r'\1"res://addons/gv_studio/plugin.cfg", ', t))


def sync(reason, force_build=False):
    """build (if the source / a build file changed) -> mirror -> import -> capture. -> sync record"""
    t0 = time.time()
    ch, new = changed_files()
    build_needed = force_build or _link["build"] is None or any(is_script(f) or f == str(_abs(_link["cfg"]["source"])) for f in ch)
    _link["n_sync"] += 1
    rec = {"reason": reason, "n": _link["n_sync"], "changed": len(ch), "built": build_needed}
    if build_needed:
        _link["build"] = run_build()
        rec["build_rc"], rec["build_secs"] = _link["build"]["rc"], _link["build"]["secs"]
    _link["sig"] = chain_files()
    if _link["build"]["rc"] != 0:
        _link["cap"] = None
        return rec
    mch, proj = mirror()
    rec["mirrored"] = len(mch)
    if not (STAGE / "project.godot").exists():
        _link["imp"] = {"mode": "none", "rc": "no project.godot in the game directory", "secs": 0}
        _link["cap"] = {"error": "no Godot project", "secs": 0}
        rec["secs"] = round(time.time() - t0, 2)
        return rec
    if proj:
        _stop(_ed)
    if mch or _link["imp"] is None:
        force = []
        if any(Path(r).suffix.lower() not in SCENE_SUFFIX for r in mch):   # import settings / post-import script / data
            force = ["res://" + str(p.relative_to(STAGE)) for p in STAGE.rglob("*") if p.suffix.lower() in SCENE_SUFFIX
                     and ".godot" not in p.parts and p.is_file()]
        _link["imp"] = editor_import(force)
    rec["import_mode"], rec["import_secs"] = _link["imp"].get("mode"), _link["imp"].get("secs")
    restart = proj or any(Path(r).suffix.lower() in (".gd", ".tscn", ".tres", ".gdshader", ".godot") or
                          not (STAGE / r).exists() for r in mch)
    shots = ST / "shots" / f"{_link['n_sync']:03d}"
    _link["cap"] = capture(shots, [c["name"] for c in _link["preview"]["cams"]], restart)
    _link["cap"]["dir"] = shots
    rec["capture_secs"] = _link["cap"].get("secs")
    rec["secs"] = round(time.time() - t0, 2)
    return rec


def source_probe():
    """source facts + looks of the session scene, cached per (source file state, scene changes in the session)"""
    c = _link["cfg"]
    src = _abs(c["source"])
    try:
        st = src.stat()
        key = f"{src}_{st.st_mtime_ns}_{st.st_size}_{_link['scene_changes']}"
    except OSError:
        return {"ok": False, "error": f"no source file {c['source']}"}
    if key in _link["src"]:
        return _link["src"][key]
    _bl_wait()
    od = ST / "src" / hashlib.sha1(key.encode()).hexdigest()[:10]
    od.mkdir(parents=True, exist_ok=True)
    pv = _link["preview"]
    job = {"lod_prop": "lod_switch_m", "lod_suffixes": ["_LOD1", "_LOD2"], "col_suffix": "_col", "cams": pv["cams"],
           "sun": pv["sun"], "floor": pv["floor"], "res": list(TILE), "out_dir": str(od)}
    # The same path can now contain a different scene. The resident worker checks
    # the disk revision and keeps unsaved edits when handling an open request.
    req = {"cwd": str(WS), "code": None, "gvprobe": job, "open": str(src)}
    r = blender_req(req)
    pr = (r.get("info") or {}).get("gvprobe") or {"ok": False, "error": (r.get("text") or "Blender probe failed")[-600:]}
    if pr.get("ok"):
        _link["src"][key] = pr
    return pr


# ------------------------------------------------------------------------------------------------ sheet + facts
def _tile(p, label):
    try:
        im = Image.open(p).convert("RGB").resize(TILE, Image.LANCZOS)
    except Exception:  # noqa
        im = Image.new("RGB", TILE, (40, 40, 40))
        label += " (missing)"
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 7 * len(label) + 8, 14], fill=(0, 0, 0))
    d.text((4, 2), label, fill=(255, 255, 255))
    return im


def sheet(src, cap):
    cams = [c["name"] for c in _link["preview"]["cams"]]
    looks = ((src.get("looks") or {}).get("png") or {}) if src.get("ok") else {}
    shown = ((src.get("looks") or {}).get("lod_shown") or {}) if src.get("ok") else {}
    W = Image.new("RGB", (TILE[0] * len(cams), TILE[1] * 2), (0, 0, 0))
    for i, cn in enumerate(cams):
        lods = shown.get(cn) or {}
        lab = f"source {cn}" + (" LOD " + "/".join(str(v) for v in lods.values()) if lods else "")
        W.paste(_tile(looks.get(cn, ""), lab), (i * TILE[0], 0))
        W.paste(_tile(str(Path(cap.get("dir", ST)) / f"{cn}.png") if not cap.get("error") else "", f"Godot {cn}"), (i * TILE[0], TILE[1]))
    n = _link["n_sync"]
    (ST / "sheets").mkdir(parents=True, exist_ok=True)
    W.save(ST / "sheets" / f"sheet_{n:03d}.png")
    buf = io.BytesIO()
    W.save(buf, "PNG")
    return ImageContent(type="image", mimeType="image/png", data=base64.b64encode(buf.getvalue()).decode())


def _under(path, root):
    return path == root or path.startswith(root + "/")


def _f(x):
    return "inf" if not x else (f"{x:g}" if abs(x - round(x)) > 1e-6 else str(int(round(x))))


def facts(src, cap):
    b, imp = _link["build"] or {}, _link["imp"] or {}
    L = []
    bl = f"build: bash {_link['cfg']['build']} rc {b.get('rc')} ({b.get('secs')} s)"
    if imp:
        bl += f" | Godot import {imp.get('mode')} {imp.get('secs')} s, {imp.get('errors', 0)} errors, {imp.get('warnings', 0)} warnings"
        if imp.get("first"):
            bl += f" (first: {imp['first'][:140]})"
    L.append(bl)
    if b.get("rc") not in (0, None) and b.get("err"):
        L.append("build errors: " + " || ".join(e[:160] for e in b["err"]))
    if not src.get("ok"):
        L.append("source: " + str(src.get("error"))[:300])
    dump = None
    if cap.get("error"):
        L.append("Godot: " + cap["error"])
    elif not cap.get("kit"):
        L.append("Godot: res://_gvs/preview.tscn (your preview) has no Kit: res://kit.tscn missing or broken")
    else:
        try:
            dump = json.loads((Path(cap["dir"]) / "dump.json").read_text())["nodes"]
        except Exception:  # noqa
            L.append("Godot: no dump of the kit")
    if dump is not None and src.get("ok"):
        roots = {}
        for p in src["props"][:6]:
            L.append(prop_line(p, dump, roots))
        if len(src["props"]) > 6:
            L.append(f"(+{len(src['props']) - 6} more props not listed)")
        stray = [n["path"] for n in dump if ("tris" in n and n.get("visible") and not any(_under(n["path"], r) for r in roots.values()))]
        lc = [n["path"] for n in dump if n["class"].endswith("Light3D") or n["class"] == "Camera3D"]
        if stray or lc:
            L.append(f"kit also holds: {len(stray)} visible meshes outside the props ({', '.join(stray[:4])}{'...' if len(stray) > 4 else ''})"
                     + (f"; lights/cameras: {', '.join(lc[:4])}" if lc else "") + " -- MISMATCH")
        else:
            o = src.get("others") or {}
            L.append(f"kit holds only the props (not exported from the source: {o.get('count', 0)} other render-visible objects"
                     + (f", e.g. {', '.join(o.get('names', [])[:3])}" if o.get("names") else "") + ")")
        L.append(f"source unit scale {round(src.get('unit_m') or 0, 6) or '?'} m per unit; Godot sizes compared in metres")
    return L[:10]


def prop_line(p, dump, roots):
    nm = p["name"]
    cand = [n for n in dump if n["name"] == nm and "pos" in n]
    if not cand:
        return f"{nm}: MISSING in Godot kit"
    n0 = cand[0]
    roots[nm] = n0["path"]
    bad = []
    err = math.dist(n0["pos"], p["pos"])
    sub = [n for n in dump if _under(n["path"], n0["path"])]
    vis = sorted([n for n in sub if "tris" in n and n.get("visible")], key=lambda n: -n["tris"])
    want_t = [x["tris"] if x else None for x in p["lods"]]
    got_t = [n["tris"] for n in vis]
    lm = p["lod_m"]
    edges = [0.0] + list(lm) + [0.0]
    want_r = [(edges[i], edges[i + 1]) for i in range(len(lm) + 1)]
    got_r = [tuple(n["range"]) for n in vis]
    s = f"{nm}: pos {err * 100:.1f} cm off"
    if err > 0.01:
        bad.append("position")
    lod_ok = len(vis) == len([t for t in want_t if t]) and all(
        w and abs(g - w) <= 0.03 * w for g, w in zip(got_t, want_t))
    s += f" | {len(vis)} drawn meshes, tris {'/'.join(str(t) for t in got_t[:5])} (source LODs {'/'.join(str(t) for t in want_t)})"
    if not lod_ok:
        bad.append("LOD meshes")
    near = lambda a, b: abs(a - b) <= max(0.02 * b, 0.05)  # noqa: E731
    r_ok = len(got_r) == len(want_r) and all(near(g[0], w[0]) and near(g[1], w[1]) for g, w in zip(got_r, want_r))
    s += " | ranges " + " ".join(f"{_f(a)}-{_f(b)}" for a, b in got_r[:4]) + f" (lod_switch_m {lm})"
    if not r_ok:
        bad.append("LOD ranges")
    shapes = [n for n in sub if n["class"] == "CollisionShape3D" and not n.get("disabled")]
    s += " | collider " + (", ".join(f"{x['body']}/{x['shape']}" for x in shapes[:2]) or "none")
    if p.get("col") and (not shapes or any(x["shape"] != "ConvexPolygonShape3D" or x["body"] != "StaticBody3D" for x in shapes)):
        bad.append("collider")
    if vis and "aabb" in vis[0]:
        a = vis[0]["aabb"]
        gs = [round(a[1][i] - a[0][i], 3) for i in range(3)]
        if any(abs(g - w) > max(0.02 * w, 0.01) for g, w in zip(gs, p["size_m"])):
            s += f" | size {gs} m vs source {p['size_m']} m"
            bad.append("scale")
    sm = next((m for m in p.get("materials") or [] if m and m.get("base") is not None), None)
    gm = next((m for m in ((vis[0].get("materials") or []) if vis else []) if m and "roughness" in m), None)
    if sm and gm:
        ms = f" | mat r {gm['roughness']:.2f} m {gm['metallic']:.2f}"
        if isinstance(sm.get("rough"), float) and abs(gm["roughness"] - sm["rough"]) > 0.03:
            bad.append(f"roughness (source {sm['rough']})")
        if isinstance(sm.get("metal"), float) and abs(gm["metallic"] - sm["metal"]) > 0.03:
            bad.append(f"metallic (source {sm['metal']})")
        if sm.get("base") in ("procedural", "tex"):
            ms += " albedo " + ("tex" if gm.get("albedo_tex") else "none")
            if not gm.get("albedo_tex"):
                bad.append(f"albedo texture (source: {sm['base']})")
        if sm.get("normal") in ("normal map", "tex", "procedural"):
            ms += " normal " + ("yes" if gm.get("normal_map") else "no")
            if not gm.get("normal_map"):
                bad.append("normal map")
        if any(m and m.get("emission") for m in p.get("materials") or []):
            em = any(m and m.get("emission") for v in vis for m in v.get("materials") or [])
            ms += " emission " + ("yes" if em else "no")
            if not em:
                bad.append("emission")
        see = [m for m in p.get("materials") or [] if m and ((isinstance(m.get("alpha"), float) and m["alpha"] < 0.999)
                                                              or m.get("alpha") in ("tex", "procedural"))]
        if see:
            tr = any(m and m.get("transparency") for m in (vis[0].get("materials") or []))
            ms += " see-through " + ("yes" if tr else "no")
            if not tr:
                bad.append(f"transparency (source {see[0].get('name', 'material')} alpha {see[0]['alpha']})")
        s += ms
    elif sm and not gm:
        bad.append("no StandardMaterial3D")
    return s + (" -- MISMATCH: " + ", ".join(bad) if bad else " -- ok")


def pair_blocks(head, rec):
    require_current(_link["build"], rec, log)
    src = source_probe()
    cap = _link["cap"] or {"error": "no capture yet"}
    img = sheet(src, cap)
    fl = facts(src, cap)
    rec.update(paired=True, n_images=1, facts_mismatch=sum("MISMATCH" in l for l in fl))
    return [TextContent(type="text", text="\n".join(l for l in head if l) or "sheet"), img,
            TextContent(type="text", text="\n".join(fl))]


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
def scaffold(build, game):
    b, g = _abs(build), _abs(game)
    wrote, kept = [], []
    files = [(TPL / "make.sh", b), (TPL / "export_kit.py", b.parent / "export_kit.py")]
    files += [(TPL / "game" / fn, g / fn) for fn in ("kit_import.gd", "kit.glb.import", "kit.tscn")]
    for s, d in files:
        if d.exists():
            kept.append(_rel(d))
            continue
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(s, d)
        wrote.append(_rel(d))
    ig = WS / "inputs/game"
    if ig.is_dir():
        for f in ig.iterdir():
            if f.name.startswith("."):
                continue
            d = g / f.name
            if not d.exists():
                if f.is_dir():
                    shutil.copytree(f, d)
                else:
                    shutil.copyfile(f, d)
                wrote.append(_rel(d))
    return wrote, kept


def chain_start(source: str = "inputs/kit.blend", build: str = "outputs/make.sh", game: str = "outputs/game",
                preview: str = "inputs/game/preview.tscn"):
    """Start the .blend -> glTF -> Godot chain (call this first). `source` = the artists' .blend, `build` = your build
    script (run as `bash <build>` from the workspace root), `game` = the Godot project it fills, `preview` = the review
    scene whose cameras the sheet uses. Writes what is missing (never overwrites): <build>, a generic export_kit.py next
    to it (EDIT block: kit conventions; keeps only the props, bakes procedural colours, applies modifiers, converts
    units to metres, tags the collider hulls, writes the LOD distances), and in <game>: the starter files from
    inputs/game, kit_import.gd (post-import: LOD visibility ranges), kit.glb.import (pinned to kit_import.gd) and
    kit.tscn. Opens the source in ONE warm Blender (it stays loaded), runs the build once, imports into a resident Godot
    and returns the build contract + the first sheet: the source as authored above the Godot capture from the preview
    cameras, with <= 10 fact lines. After this every studio call re-runs the build when the source or a build file
    changed (edit files with your usual tools; the next studio call picks them up) and returns a new sheet."""
    t0 = time.time()
    rec = {"tool": "chain_start", "source": source, "build": build, "game": game, "preview": preview}
    with LOCK:
        src = _abs(source)
        if not src.is_file() or src.suffix != ".blend":
            return err(rec, t0, f"source must be an existing .blend file (got {source})")
        if not _abs(preview).is_file():
            return err(rec, t0, f"preview scene {preview} not found")
        _link.update(cfg={"source": source, "build": build, "game": game, "preview": preview}, sig=None, build=None,
                     imp=None, cap=None, preview=parse_preview(_abs(preview)))
        if not _link["preview"]["cams"]:
            return err(rec, t0, f"{preview} has no Camera3D")
        sf = _bl["session_file"]
        if sf is None or os.path.abspath(sf) != str(src):
            _bl_open_async()
        wrote, kept = scaffold(build, game)
        rec["scaffold"] = wrote
        rec["sync"] = sync("chain_start", force_build=True)
        src_p = source_probe()
        cams = ", ".join(c["name"] for c in _link["preview"]["cams"])
        props = ", ".join(f"{p['name']} {p['lod_m']}" for p in src_p.get("props", [])) if src_p.get("ok") else "?"
        oth = src_p.get("others") or {}
        bdir = _rel(_abs(build).parent)
        head = [f"chain: {source} --[bash {build}: blender -b {source} --python {bdir}/export_kit.py]--> {game}/kit.glb + kit_lods.json"
                f" --[Godot import: kit.glb.import -> kit_import.gd]--> res://kit.tscn, shown by {preview} ({cams})",
                f"source (warm Blender): unit {round(src_p.get('unit_m') or 0, 6) or '?'} m; props with lod_switch_m: {props}; "
                f"{oth.get('count', '?')} other render-visible objects (not kit): {', '.join(oth.get('names', [])[:6])}",
                ("scaffold wrote: " + ", ".join(wrote)) if wrote else "",
                ("kept existing: " + ", ".join(kept)) if kept else "",
                f"edit {bdir}/export_kit.py (EDIT block) / {game}/kit_import.gd / {build} with your usual tools; every studio call"
                f" re-runs `bash {build}` when the source or a build file changed, re-imports into the resident Godot and returns"
                " this sheet (top: source as authored, LOD picked by lod_switch_m per camera; bottom: Godot capture). look() = sync + sheet now;"
                " blender(code) = Python in the warm session on the source (inputs are read-only: the build always reads the file on disk)."]
        return finish(rec, t0, pair_blocks(head, rec))


def blender(code: str = "", revert: bool = False):
    """Run Python (bpy) in ONE warm Blender session holding the chain's source (the heavy scene stays loaded between
    calls; no 10+ s reopen). Use it to inspect the .blend (objects, modifiers, materials, custom properties, units).
    The build reads the file on disk, so scene changes made here do not reach the game (revert=True reloads the file).
    If a chain file changed on disk, the build re-runs and the sheet comes back too. Printed output and errors return
    as text."""
    t0 = time.time()
    rec = {"tool": "blender", "code_chars": len(code or ""), "revert": revert, "manual_export": bool(MANUAL_EXPORT.search(code or ""))}
    with LOCK:
        _bl_wait()
        req = {"cwd": str(WS), "code": (code or None), "fingerprint": True}
        if linked():
            src = str(_abs(_link["cfg"]["source"]))
            if revert:
                _kill_bl()   # a fresh session on the file on disk
                _link["scene_changes"] = 0
            req["open"] = src
        r = blender_req(req)
        info = r.get("info") or {}
        lines = r.get("notes", []) + ([r["text"].rstrip()] if r.get("text") else []) + ([] if r.get("ok") else ["[error]"])
        rec.update(ok=bool(r.get("ok")), linked=linked(), changed=bool(info.get("changed")))
        if info.get("changed") and linked():
            _link["scene_changes"] += 1
            lines.append("(the session scene changed: the build reads the .blend on disk, so this does not reach the game; blender(revert=True) reloads)")
        if linked() and need_sync():
            rec["sync"] = sync("files changed")
            return finish(rec, t0, pair_blocks(lines + ["(chain files changed: rebuilt and re-imported)"], rec))
        return finish(rec, t0, [TextContent(type="text", text="\n".join(l for l in lines if l) or "(no output)")])


def look():
    """Sync + sheet now: if the source or a build file changed, re-runs the build and re-imports; then returns ONE
    image (source as authored above the Godot capture, from every preview camera) + <= 10 fact lines (build, per prop:
    placement, drawn LOD meshes / triangles / visibility ranges vs lod_switch_m, collider, scale, materials vs the
    source; anything else in the kit; import warnings)."""
    t0 = time.time()
    rec = {"tool": "look"}
    with LOCK:
        if not linked():
            return err(rec, t0, "no chain yet: call chain_start() first")
        head = []
        if need_sync():
            rec["sync"] = sync("files changed")
            head.append("(chain files changed: rebuilt and re-imported)")
        else:
            head.append("(no chain file changed since the last sheet)")
        return finish(rec, t0, pair_blocks(head, rec))


for _fn in (chain_start, blender, look):
    server.tool(structured_output=False)(_fn)


def _shutdown(*_):
    for k in (_ed, _vw):
        try:
            _stop(k)
        except Exception:  # noqa
            pass
    try:
        if _bl["conn"] is not None:
            _bl["conn"].send({"op": "quit"})
            time.sleep(0.3)
    except Exception:  # noqa
        pass
    _kill_bl()


atexit.register(_shutdown)
signal.signal(signal.SIGTERM, lambda *a: (_shutdown(), os._exit(0)))

if __name__ == "__main__":
    try:
        server.run()
    finally:
        _shutdown()
