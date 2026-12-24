# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Serve the authoring tools and workbook_check over stdio.

Run python3 w17_workbook_server.py <workspace> <log.jsonl>.
workbook_check passes the request as JSON to bin/workbook-check in the workspace and returns its stdout."""
import hashlib
import json
import os
import runpy
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

STOCK = str(Path(__file__).resolve().parents[2] / 'authoring/studio/studio_w17.py')
PKG = Path(__file__).resolve().parent.parent
CLI = PKG / 'bin' / 'workbook-check'
DOC = 'Inspect an .xlsx workbook without modifying it (optional helper; read-only).\n- file: path of the .xlsx relative to the workspace (required).\n- file only: overview - every sheet with its used range, cell and formula counts, stored error values, the formula\n  cells grouped into ranges with one formula each (e.g. ["D2:D40", "=B2*C2"]), and defined names.\n- cells: cell references or small ranges, e.g. "Sheet1!B2", "\'My sheet\'!A1:C5", "B2" (= first sheet); at most 200\n  cells. Returns each cell\'s formula and the value stored in the file by the program that saved it (not recalculated).\n- recalc: true - LibreOffice opens a temporary copy, recalculates every formula and saves it; returns the requested\n  cells with recalculated values ("stored" = a different value saved in the file), every error cell (#DIV/0!, #REF!,\n  #NAME?, ...) and the formula cells whose recalculated value differs from the stored one.\n- set: {"Sheet1!B2": 5, "Sheet1!C2": "=B2*2", ...} - first change these cells on the temporary copy (a number,\n  true/false, text, "=formula", or null to clear), then recalculate as with recalc; for checking how formulas respond\n  to inputs. The file itself is never changed.\nResult: one line of compact JSON with "ok": true, or "ok": false and "error".'
SECRET_WORDS = ('KEY', 'TOKEN', 'SECRET', 'PASSW', 'AUTH', 'COOKIE')

S = runpy.run_path(STOCK, run_name='studio_w17')['S']
LOG = Path(sys.argv[2]).with_name('workbook_check_calls.jsonl')


def cli_argv(file, cells, set_, recalc):
    """The call arguments -> the command line (one-to-one; omitted arguments stay omitted)."""
    req = {'file': file}
    if cells is not None:
        req['cells'] = cells
    if set_ is not None:
        req['set'] = set_
    if recalc:
        req['recalc'] = True
    return [str(CLI), '--request', json.dumps(req, ensure_ascii=False, separators=(',', ':'))]


@S.mcp.tool(name='workbook_check', description=DOC)
def workbook_check(file: str, cells: list[str] | None = None, set: dict[str, Any] | None = None,
                   recalc: bool = False):
    t0 = time.time()
    argv = cli_argv(file, cells, set, recalc)
    env = {k: v for k, v in os.environ.items() if not any(w in k.upper() for w in SECRET_WORDS)}
    try:
        p = subprocess.run(argv, cwd=str(S.ws), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
        rc, out, err = p.returncode, p.stdout.decode('utf-8', 'replace'), p.stderr.decode('utf-8', 'replace')
    except subprocess.TimeoutExpired:
        rc, out, err = None, '', 'workbook-check did not finish within 600 s'
    # result text = the command's stdout, byte for byte; only if it printed nothing: "[exit N] " + its stderr
    text = out if out else f'[exit {rc}] ' + err.strip()[-2000:]
    rec = {'tool': 'workbook_check', 'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t0)), 'argv': argv[1:],
           'exit': rc, 'stdout_sha256': hashlib.sha256(out.encode()).hexdigest(), 'stderr_tail': err[-500:],
           'ms': int((time.time() - t0) * 1000)}
    try:
        with open(LOG, 'a') as f:
            f.write(json.dumps(rec) + '\n')
    except OSError:
        pass
    return text


if __name__ == '__main__':
    S.run()
