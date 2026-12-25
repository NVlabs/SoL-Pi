# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""the resident Python kernel of the studio (one per run), run with the AEC env python (abin/python3):
  python aec_kernel.py <addr_file> <authkey_hex> <model.ifc>
Holds ifcopenshell (+ api, util.element, geom) and numpy imported once and a persistent namespace; `ifc` is the
chain's model.ifc opened, reopened when the file changed. ops: exec (agent code), quit.
Replies {"ok", "text", "notes", "secs"}; stdout / stderr of the code are captured."""
import contextlib
import io
import os
import sys
import time
import traceback
from multiprocessing.connection import Listener

addr_file, key, model = sys.argv[1], bytes.fromhex(sys.argv[2]), sys.argv[3]
import numpy as np  # noqa: E402
import ifcopenshell  # noqa: E402
import ifcopenshell.api  # noqa: E402,F401
import ifcopenshell.geom  # noqa: E402,F401
import ifcopenshell.util.element  # noqa: E402,F401

ns = {"__name__": "__studio__", "np": np, "ifcopenshell": ifcopenshell}
state = {"sig": None}


def ensure_model(notes):
    try:
        st = os.stat(model)
    except OSError:
        if state["sig"] is not None:
            notes.append(f"no {os.path.basename(model)}: `ifc` not set")
        ns.pop("ifc", None)
        state["sig"] = None
        return
    sig = (st.st_mtime_ns, st.st_size)
    if sig != state["sig"]:
        try:
            ns["ifc"] = ifcopenshell.open(model)
            notes.append(f"opened outputs/site/model.ifc as `ifc` ({ns['ifc'].schema}, {len(list(ns['ifc']))} entities)")
        except Exception as e:  # noqa
            ns.pop("ifc", None)
            notes.append(f"model.ifc does not open: {e}")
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
            if req.get("op") == "quit":
                conn.send({"ok": True})
                sys.exit(0)
            t0 = time.time()
            out, ok, notes = io.StringIO(), True, []
            try:
                if req.get("cwd"):
                    os.chdir(req["cwd"])
                ensure_model(notes)
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    exec(compile(req["code"], "<python>", "exec"), ns)
            except SystemExit:
                out.write("(SystemExit ignored: the kernel stays up)\n")
            except BaseException:  # noqa
                ok = False
                out.write(traceback.format_exc(limit=6))
            conn.send({"ok": ok, "text": out.getvalue()[-6000:], "notes": notes, "secs": round(time.time() - t0, 3)})
    finally:
        conn.close()
