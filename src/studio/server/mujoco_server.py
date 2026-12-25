# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Resident MuJoCo process for SoL-Studio (`mujoco` tool):  <python with mujoco> mujoco_server.py <addr_file> <authkey_hex>
Besides plain MJCF files it supports Python worlds:
  * `model` may be a world.py (or its directory): the module is imported from that directory and make_world(seed=0) is
    called; `world`, `model` = world.model, `data` = world.data are kept;
  * a look on a world builds a FRESH make_world(seed=0) and replays <world dir>/inputs/default.json in time order
    (for T in sorted times: while data.time - t0 < T: apply due actions; mj_step), rendering the
    model's first camera by default, MuJoCo's free camera if the model has none;
  * an .xml look uses a clean state (fresh MjData from reset/keyframe 0, default camera "free", no inputs).
Request {"cwd", "model": path|None, "code": str|None, "look": {"camera", "times", "size"}|None, "tmp": dir}
Reply   {"ok", "text", "loaded", "model_info", "frames": [{"t", "file", "line"}], "camera_used", "replay", "error", "secs"}
Order inside one request: load/reload -> run code -> look. The agent's live `data` is never stepped by a look.
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import time
import traceback
from multiprocessing.connection import Listener
from pathlib import Path

import mujoco
import numpy as np
from PIL import Image

args = sys.argv[1:]
addr_file, key = args[0], bytes.fromhex(args[1])
ns = {"mujoco": mujoco, "np": np, "model": None, "data": None, "world": None, "__name__": "__studio__"}
state = {"path": None, "sig": None, "model": None, "kind": None, "module": None, "wdir": None}
renderers = {}
MAX_T, MAX_FRAMES = 60.0, 16
WARN = [n for n in mujoco.mjtWarning.__members__ if n != "mjNWARNING"]
lst = Listener(("127.0.0.1", 0), authkey=key)
with open(addr_file + ".tmp", "w") as f:
    f.write(f"{lst.address[0]}:{lst.address[1]}")
os.replace(addr_file + ".tmp", addr_file)
_LOADS = {"n": 0}


SKIP_DIRS = {"__pycache__", "node_modules"}
MAX_SIG_FILES = 4000


def signature(root, model):
    """(mtime, size) of the model file and of the files below the model folder (world.py, includes, meshes, textures,
    inputs). Hidden folders, __pycache__ and node_modules are pruned while walking, so they never use up the file limit,
    and the model file itself is always part of the signature."""
    st = model.stat()
    sig = [(model.name, st.st_mtime_ns, st.st_size)]
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(files):
            p = Path(folder, name)
            if name.startswith(".") or not p.is_file():
                continue
            if len(sig) > MAX_SIG_FILES:
                return tuple(sig)
            st = p.stat()
            sig.append((str(p.relative_to(root)), st.st_mtime_ns, st.st_size))
    return tuple(sig)


def reset(m, d):
    if m.nkey > 0:
        mujoco.mj_resetDataKeyframe(m, d, 0)
    else:
        mujoco.mj_resetData(m, d)
    mujoco.mj_forward(m, d)


def model_info(m):
    cams = [m.camera(i).name for i in range(m.ncam)]
    return {"nbody": m.nbody, "njnt": m.njnt, "ngeom": m.ngeom, "nu": m.nu, "neq": m.neq, "nkey": m.nkey,
            "timestep": m.opt.timestep, "cameras": cams}


def import_world(wdir):
    _LOADS["n"] += 1
    name = f"studio_world_{_LOADS['n']}"
    if str(wdir) not in sys.path:
        sys.path.insert(0, str(wdir))
    for k in [k for k, v in list(sys.modules.items()) if getattr(v, "__file__", None) and str(getattr(v, "__file__")).startswith(str(wdir) + os.sep)]:
        sys.modules.pop(k, None)            # world helpers next to world.py are re-imported after a change
    spec = importlib.util.spec_from_file_location(name, str(wdir / "world.py"))
    mod = importlib.util.module_from_spec(spec)
    cwd = os.getcwd()
    os.chdir(wdir)
    try:
        spec.loader.exec_module(mod)
    finally:
        os.chdir(cwd)
    return mod


def make_world(mod, wdir):
    cwd = os.getcwd()
    os.chdir(wdir)
    try:
        return mod.make_world(seed=0)
    finally:
        os.chdir(cwd)


def load(path_str, cwd):
    p = Path(path_str)
    p = (p if p.is_absolute() else Path(cwd) / p).resolve()
    if p.is_dir():
        p = p / "world.py"
    if not p.is_file():
        raise FileNotFoundError(f"model file not found: {path_str}")
    kind = "world" if p.name.endswith(".py") else "xml"
    root = p.parent
    sig = signature(root, p)
    if state["path"] == p and state["sig"] == sig and ns.get("model") is state["model"]:
        return None
    reason = ("model replaced by code" if state.get("replaced") else "first load" if state["path"] is None else
              "other file" if state["path"] != p else "file changed" if state["sig"] != sig else "model replaced by code")
    if kind == "world":
        mod = import_world(root)
        w = make_world(mod, root)
        m, d = w.model, w.data
        if type(m) is not mujoco.MjModel or type(d) is not mujoco.MjData:
            raise TypeError("world.model / world.data must be mujoco.MjModel / mujoco.MjData")
        ns["world"] = w
        state.update(module=mod, wdir=root)
    else:
        m = mujoco.MjModel.from_xml_path(str(p))
        d = mujoco.MjData(m)
        reset(m, d)
        ns["world"] = None
        state.update(module=None, wdir=None)
    ns["model"], ns["data"] = m, d
    state.update(path=p, sig=sig, model=m, replaced=False, kind=kind)
    rel = p.relative_to(Path(cwd).resolve()) if str(p).startswith(str(Path(cwd).resolve())) else p
    return f"loaded {rel} as {'world (make_world(seed=0))' if kind == 'world' else 'MJCF'} ({reason})"


def renderer(m, w, h):
    k = (id(m), w, h)
    r = renderers.get(k)
    if r is None:
        for kk in [kk for kk in renderers if kk[0] != id(m)]:
            try:
                renderers.pop(kk).close()
            except Exception:  # noqa
                pass
        m.vis.global_.offwidth = max(m.vis.global_.offwidth, w)
        m.vis.global_.offheight = max(m.vis.global_.offheight, h)
        r = renderers[k] = mujoco.Renderer(m, height=h, width=w)
    return r


def frame_line(m, d, t, prev, t0=0.0):
    cnt = [int(d.warning[j].number) for j in range(len(WARN))]
    new = [f"{WARN[j]} x{cnt[j] - prev[j]}" for j in range(len(WARN)) if cnt[j] > prev[j]]
    bad = not np.all(np.isfinite(d.qpos))
    line = f"t={t:g} s (sim {d.time - t0:.4f}) | contacts {d.ncon} | " + (
        "warnings: " + ", ".join(new) if new else "no warnings") + (" | NaN in qpos" if bad else "")
    return line, cnt


def look(spec, tmp):
    spec = spec or {}
    times = sorted({round(float(t), 6) for t in (spec.get("times") or [0.0])})
    if times[0] < 0 or times[-1] > MAX_T or len(times) > MAX_FRAMES:
        raise ValueError(f"look.times must be within [0, {MAX_T:g}] s and at most {MAX_FRAMES} values")
    w, h = (spec.get("size") or [640, 360])[:2]
    w, h = int(w), int(h)
    stamp = int(time.time() * 1000)
    frames, replay = [], None
    if state["kind"] == "world" and ns.get("model") is state["model"]:
        wdir = state["wdir"]
        wld = make_world(state["module"], wdir)          # fresh copy
        m, d = wld.model, wld.data
        inp = wdir / "inputs" / "default.json"
        acts = sorted(json.load(open(inp)).get("actions", []), key=lambda a: a["t"]) if inp.is_file() else []
        replay = (f"replayed {len(acts)} actions of {inp.relative_to(wdir.parent) if inp.is_file() else 'inputs/default.json (missing: none applied)'}"
                  " on a fresh make_world(seed=0)")
        names = [m.camera(i).name for i in range(m.ncam)]
        cam = spec.get("camera") or (names[0] if names else "free")
        if cam != "free" and cam not in names:
            raise ValueError(f"no camera named {cam!r}; cameras in the model: {names or 'none'} (or \"free\")")
        r = renderer(m, w, h)
        vcam = None
        if cam == "free":
            vcam = mujoco.MjvCamera()
            mujoco.mjv_defaultFreeCamera(m, vcam)
        ai, t0, prev = 0, d.time, [0] * len(WARN)
        for i, T in enumerate(times):
            steps = 0
            while d.time - t0 < T:
                while ai < len(acts) and acts[ai]["t"] <= d.time - t0 + 1e-9:
                    wld.apply_input(acts[ai]["name"], acts[ai]["value"])
                    ai += 1
                last = d.time
                mujoco.mj_step(m, d)
                steps += 1
                if d.time <= last or not np.all(np.isfinite(d.qpos)):
                    raise ValueError(f"simulation became unstable at t={last - t0:.4f} s (MuJoCo reset or NaN); no image")
            r.update_scene(d, camera=vcam if vcam is not None else cam)  # noqa
            f = Path(tmp) / f"mj_{stamp}_{i}.png"
            Image.fromarray(r.render()).save(f)
            line, prev = frame_line(m, d, T, prev, t0)
            if steps == 0 and i == 0:
                line += " | no mj_step before this frame: state as make_world(seed=0) left it"
            frames.append({"t": T, "file": str(f), "line": line})
        return frames, cam, replay
    m = ns.get("model")
    if m is None:
        raise ValueError("no model loaded: pass model=<MJCF .xml or world.py> (or set `model` in code)")
    names = [m.camera(i).name for i in range(m.ncam)]
    cam = spec.get("camera") or "free"
    if cam != "free" and cam not in names:
        raise ValueError(f"no camera named {cam!r}; cameras in the model: {names or 'none'} (or \"free\")")
    d = mujoco.MjData(m)
    reset(m, d)
    r = renderer(m, w, h)
    vcam = None
    if cam == "free":
        vcam = mujoco.MjvCamera()
        mujoco.mjv_defaultFreeCamera(m, vcam)
    prev, dt, diverged = [0] * len(WARN), m.opt.timestep, None
    for i, t in enumerate(times):
        steps, limit = 0, (t - d.time) / dt + 10
        while d.time < t - 0.5 * dt and diverged is None:
            last = d.time
            mujoco.mj_step(m, d)
            steps += 1
            if d.time < last or steps > limit:
                diverged = last
        if diverged is not None:
            frames.append({"t": t, "file": None, "line": f"t={t:g} s | simulation diverged at t={diverged:.4f} s (MuJoCo reset the state); no frame"})
            continue
        r.update_scene(d, camera=vcam if vcam is not None else cam)  # noqa
        f = Path(tmp) / f"mj_{stamp}_{i}.png"
        Image.fromarray(r.render()).save(f)
        line, prev = frame_line(m, d, t, prev)
        frames.append({"t": t, "file": str(f), "line": line})
    return frames, cam, "reset state (keyframe 0 if present), no inputs"


while True:
    conn = lst.accept()
    try:
        while True:
            try:
                req = conn.recv()
            except EOFError:
                break
            if req.get("op") == "quit":
                conn.send({"ok": True})
                sys.exit(0)
            t0 = time.time()
            out, ok = io.StringIO(), True
            rep = {"frames": [], "loaded": None, "camera_used": None, "replay": None, "error": None}
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    if req.get("cwd"):
                        os.chdir(req["cwd"])
                    if req.get("model"):
                        rep["loaded"] = load(req["model"], req.get("cwd") or os.getcwd())
                    if req.get("code"):
                        exec(compile(req["code"], "<mujoco>", "exec"), ns)
                        m = ns.get("model")
                        if m is not None and m is not state["model"]:      # code built/replaced the model
                            state.update(model=m, path=None, sig=None, replaced=True, kind="xml", module=None, wdir=None)
                            d = ns.get("data")
                            if not isinstance(d, mujoco.MjData) or d.qpos.shape[0] != m.nq:
                                ns["data"] = mujoco.MjData(m)
                                reset(m, ns["data"])
                    if req.get("look") is not None:
                        rep["frames"], rep["camera_used"], rep["replay"] = look(req["look"], req["tmp"])
            except SystemExit:
                raise
            except BaseException as e:  # noqa
                ok = False
                rep["error"] = f"{type(e).__name__}: {e}"
                out.write(traceback.format_exc(limit=4))
            m = ns.get("model")
            rep.update(ok=ok, text=out.getvalue()[-6000:], secs=round(time.time() - t0, 4), world_mode=state["kind"] == "world",
                       model_info=model_info(m) if m is not None else None)
            conn.send(rep)
    finally:
        conn.close()
