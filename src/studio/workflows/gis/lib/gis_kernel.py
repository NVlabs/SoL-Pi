# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""GIS studio: the resident engine kernel (one per run), run with the chain's PyQGIS python:
  python gis_kernel.py <addr_file> <authkey_hex> <workspace>
Holds QGIS (QgsApplication + 3D types, the workspace's project loaded as `project`) and one Chromium (Playwright) for
the built page. ops: exec (PyQGIS code, persistent namespace), js (JavaScript against window.map in the resident page,
reopened when the site was rebuilt), sheet (lib/gissheet.make with the resident browser), quit.
Replies {"ok", "text", "info"}; stdout / stderr of the code are captured."""
import base64
import contextlib
import io
import json
import os
import sys
import time
import traceback
from multiprocessing.connection import Listener
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gischk as K  # noqa: E402
import gissheet  # noqa: E402

addr_file, key, WS = sys.argv[1], bytes.fromhex(sys.argv[2]), Path(sys.argv[3])
K.qgis_app()
ns = {"__name__": "__studio__"}
exec("from qgis.core import *\nfrom qgis.PyQt import sip\nimport qgis._3d as q3", ns)
st = {"qgz": None, "qgz_mtime": None, "br": None, "page": None, "srv": None, "stamp": None}


def ensure_project(notes):
    q = next((WS / "inputs").glob("*.qgz"), None)
    if q is None:
        return
    m = q.stat().st_mtime_ns
    if (str(q), m) != (st["qgz"], st["qgz_mtime"]):
        pj = ns["QgsProject"].instance(); pj.clear(); pj.read(str(q))
        ns["project"] = pj
        st.update(qgz=str(q), qgz_mtime=m)
        notes.append(f"project = QgsProject.instance() with {q.relative_to(WS)} loaded ({len(pj.mapLayers())} layers)")


def browser():
    if st["br"] is None:
        st["br"] = K.Browser()
    return st["br"]


def close_page():
    for k in ("page", "srv"):
        if st[k] is not None:
            with contextlib.suppress(Exception):
                st[k].close()
            st[k] = None


def page(stamp):
    if st["page"] is None or stamp != st["stamp"]:
        close_page()
        web = WS / "outputs/web"
        if not (web / "index.html").is_file():
            raise FileNotFoundError("no outputs/web/index.html yet")
        st["srv"] = K.Server(web)
        st["page"] = browser().open(st["srv"].url + "index.html", 1024, 640)
        st["stamp"] = stamp
    return st["page"]


def run_js(code, stamp):
    pg = page(stamp)
    try:
        v = pg.evaluate(f"async () => {{ const map = window.map; return ({code}\n); }}")
    except Exception as e:  # noqa  (not an expression: run it as a function body)
        if "SyntaxError" not in str(e):
            raise
        v = pg.evaluate(f"async () => {{ const map = window.map; {code}\n}}")
    return json.dumps(v, default=str)[:6000]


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
                close_page()
                if st["br"] is not None:
                    with contextlib.suppress(Exception):
                        st["br"].close()
                conn.send({"ok": True})
                sys.exit(0)
            t0 = time.time()
            out, ok, info, notes = io.StringIO(), True, {}, []
            try:
                os.chdir(WS)
                if op == "exec":
                    ensure_project(notes)
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                        exec(compile(req["code"], "<qgis>", "exec"), ns)
                elif op == "js":
                    out.write(run_js(req["code"], req.get("stamp")))
                elif op == "sheet":
                    close_page()   # the sheet opens its own pages; the js page reopens on the next call
                    im, fl = gissheet.make(WS, browser())
                    buf = io.BytesIO(); im.save(buf, "PNG")
                    info.update(png=base64.b64encode(buf.getvalue()).decode(), facts=fl)
            except SystemExit:
                out.write("(SystemExit ignored: the kernel stays up)\n")
            except BaseException:  # noqa
                ok = False
                out.write(traceback.format_exc(limit=4))
            conn.send({"ok": ok, "text": out.getvalue()[-6000:], "notes": notes, "info": info, "secs": round(time.time() - t0, 3)})
    finally:
        conn.close()
