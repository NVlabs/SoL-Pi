# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""a resident Python kernel for the studio (one per kind per run), run with the project interpreter:
  python py_kernel.py <cad|mujoco> <addr_file> <authkey_hex> <kit_dir> [<scene.xml>]
cad    : holds the CAD session (build123d imported once). ops: exec (agent code, persistent namespace),
         describe (kit/cm_probe.describe_json on the exporter -- the same function kit-pair runs cold).
mujoco : holds MuJoCo with the chain's scene loaded (reloaded when scene.xml or a mesh file changed). ops: exec (agent
         code with m = MjModel, d = MjData, mujoco, np in the namespace), set_scene.
Replies {"ok", "text", "info"}; stdout / stderr of the code are captured."""
import contextlib
import io
import os
import sys
import time
import traceback
from multiprocessing.connection import Listener

kind, addr_file, key, kit_dir = sys.argv[1], sys.argv[2], bytes.fromhex(sys.argv[3]), sys.argv[4]
sys.path.insert(0, kit_dir)
import numpy as np  # noqa: E402

ns = {"__name__": "__studio__", "np": np}
state = {"scene": sys.argv[5] if len(sys.argv) > 5 else None, "sig": None}
if kind == "cad":
    import build123d  # noqa: F401,E402  (warm import: the CAD session)
    import cm_probe  # noqa: E402
else:
    import mujoco  # noqa: E402
    ns["mujoco"] = mujoco


def scene_sig(scene):
    out = []
    base = os.path.dirname(scene)
    for dp, _, fns in os.walk(base):
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            try:
                st = os.stat(p)
                out.append((p, st.st_mtime_ns, st.st_size))
            except OSError:
                pass
    return tuple(sorted(out))


def ensure_model(notes):
    sc = state["scene"]
    if not sc or not os.path.isfile(sc):
        notes.append(f"no scene file {sc}: m / d not set")
        ns.pop("m", None)
        ns.pop("d", None)
        state["sig"] = None
        return
    sig = scene_sig(sc)
    if sig != state["sig"]:
        try:
            m = mujoco.MjModel.from_xml_path(sc)
            ns["m"], ns["d"] = m, mujoco.MjData(m)
            notes.append(f"loaded {os.path.basename(sc)} into m, d (nq={m.nq}, nu={m.nu})")
        except Exception as e:  # noqa
            ns.pop("m", None)
            ns.pop("d", None)
            notes.append(f"scene does not load: {e}")
        state["sig"] = sig


lst = Listener(("127.0.0.1", 0), authkey=key)
with open(addr_file + ".tmp", "w") as f:
    f.write(f"{lst.address[0]}:{lst.address[1]}")
os.replace(addr_file + ".tmp", addr_file)
while True:
    conn = lst.accept()
    try:
        while True:
            try:
                req = conn.recv()
            except EOFError:
                break
            op = req.get("op")
            if op == "quit":
                conn.send({"ok": True})
                sys.exit(0)
            t0 = time.time()
            out, ok, info, notes = io.StringIO(), True, {}, []
            try:
                if req.get("cwd"):
                    os.chdir(req["cwd"])
                if op == "describe":
                    info["probe"] = cm_probe.describe_json(req["exporter"], req.get("root"))
                elif op == "set_scene":
                    state["scene"], state["sig"] = req["scene"], None
                elif op == "exec":
                    if kind == "mujoco":
                        ensure_model(notes)
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                        exec(compile(req["code"], f"<{kind}>", "exec"), ns)
            except SystemExit:
                out.write("(SystemExit ignored: the kernel stays up)\n")
            except BaseException:  # noqa
                ok = False
                out.write(traceback.format_exc(limit=6))
            conn.send({"ok": ok, "text": out.getvalue()[-6000:], "notes": notes, "info": info, "secs": round(time.time() - t0, 3)})
    finally:
        conn.close()
