# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""dom/pcb studio: the resident CAD kernel (one per run; build123d imported once), run with the project interpreter:
  python -I pcb_kernel.py <addr_file> <authkey_hex> <harness_dir>
ops: exec   agent code in a persistent namespace (build123d *, np; `board`, `parts`, `base`, `lid` = the target as last
            loaded: the board solid, its part solids, the two case parts)
     target load the target (pcbkit.load; re-imported only when a STEP file changed), cut the section, compute the
            facts, return the render job + fact lines (pcbkit: the same functions the cold parity path runs)
Replies {"ok", "text", "info", "secs"}; stdout / stderr of agent code are captured."""
import contextlib
import io
import os
import sys
import time
import traceback
from multiprocessing.connection import Listener

addr_file, key, hdir = sys.argv[1], bytes.fromhex(sys.argv[2]), sys.argv[3]
sys.dont_write_bytecode = True
sys.path.insert(0, hdir)
import numpy as np  # noqa: E402
import build123d  # noqa: E402  (warm import: the CAD session)
import pcbkit as K  # noqa: E402

ns = {"__name__": "__studio__", "np": np}
exec("from build123d import *", ns)
state = {"sig": None, "L": None}


def target(req):
    ws, td = req["ws"], req["td"]
    s = K.sig(ws, list(K.FILES.values()))
    if s != state["sig"] or state["L"] is None:
        state["L"], state["sig"] = K.load(ws, td), s
        L = state["L"]
        ns.update(board=L["board"], parts=L["parts"], base=L["base"], lid=L["lid"])
    L = state["L"]
    plane = K.parse_plane(req.get("section"), L)
    sec = K.section_stls(L, td, plane) if plane else {}
    job = K.render_job(L, sec, plane, td)
    return {"job": job, "facts": K.facts(L, req.get("build"))}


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
            out, ok, info = io.StringIO(), True, {}
            try:
                if req.get("cwd"):
                    os.chdir(req["cwd"])
                if op == "target":
                    info = target(req)
                elif op == "exec":
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                        exec(compile(req["code"], "<cad>", "exec"), ns)
            except SystemExit:
                out.write("(SystemExit ignored: the kernel stays up)\n")
            except BaseException as e:  # noqa
                ok = False
                tb = e.__traceback__.tb_next if op == "exec" and e.__traceback__ else e.__traceback__   # drop the kernel's frame
                out.write("".join(traceback.format_exception(type(e), e, tb, limit=6)))
            conn.send({"ok": ok, "text": out.getvalue()[-6000:], "info": info, "secs": round(time.time() - t0, 3)})
    finally:
        conn.close()
