# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Resident PyMOL for the mol studio (dom/mol python, open-source PyMOL 3.2 via pymol2): two instances, `truth` (fresh
state per design read: molkit.pymol_truth + ray images) and `user` (the session the `pymol` tool runs code in; `cmd`
persists between calls). usage: python pymol_kernel.py <addr_file> <authkey_hex> <kit_dir>"""
import contextlib
import io
import json
import os
import sys
import time
import traceback
from multiprocessing.connection import Listener

addr_file, key, kit = sys.argv[1], bytes.fromhex(sys.argv[2]), sys.argv[3]
sys.path.insert(0, kit)
import pymol2  # noqa: E402

import molkit  # noqa: E402

P_truth, P_user = pymol2.PyMOL(), pymol2.PyMOL()
P_truth.start()
P_user.start()
ns = {"cmd": P_user.cmd, "__name__": "__studio__"}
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
            t0, out, ok, info = time.time(), io.StringIO(), True, {}
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    os.chdir(req["cwd"])
                    if req["op"] == "truth":
                        T = molkit.pymol_truth(P_truth.cmd, req["design"], req.get("ray_dir"))
                        with open(req["out"], "w") as f:
                            json.dump(T, f)
                        info = {"n_atoms": T["n_atoms"], "views": list(T["views"])}
                    elif req["op"] == "load":
                        P_user.cmd.reinitialize()
                        P_user.cmd.do(f"@{req['design']}")
                    else:
                        exec(compile(req.get("code") or "", "<pymol>", "exec"), ns)
            except SystemExit:
                raise
            except BaseException:
                ok = False
                out.write(traceback.format_exc(limit=6))
            conn.send({"ok": ok, "text": out.getvalue()[-6000:], "notes": [], "info": info, "secs": round(time.time() - t0, 3)})
    finally:
        conn.close()
