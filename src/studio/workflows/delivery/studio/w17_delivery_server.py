# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Serve the workbook tools and delivery_check over stdio.

Run python3 w17_delivery_server.py <workspace> <log.jsonl>.
delivery_check uses workbook-check, Poppler and Chromium to check XLSX, PDF and HTML files in one batch."""
import hashlib
import json
import runpy
import sys
import time
from pathlib import Path
from typing import Any

ARM_C_SERVER = str(Path(__file__).resolve().parents[2] / 'workbook/studio/w17_workbook_server.py')
PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PKG / 'lib'))
import delivery_check as D  # noqa: E402

S = runpy.run_path(ARM_C_SERVER, run_name='w17_workbook')['S']
LOG = Path(sys.argv[2]).with_name('delivery_check_calls.jsonl')


@S.mcp.tool(name='delivery_check', description=D.DOC)
def delivery_check(checks: list[dict[str, Any]], equal: list[list[str]] | None = None):
    t0 = time.time()
    try:
        res = D.run(str(S.ws), checks, equal)
    except Exception as e:  # noqa - an adapter bug must still give a typed, logged answer
        res = {'tool': D.VERSION, 'error': {'type': 'engine_error', 'message': f'{type(e).__name__}: {e}'[:300]}}
    text = D.dumps(res)
    rec = {'tool': 'delivery_check', 'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t0)),
           'args': {'checks': checks, 'equal': equal},
           'results': [{k: c.get(k) for k in ('id', 'file', 'type', 'sha256', 'backend', 'status')} |
                       ({'error_type': c['error']['type']} if c.get('error') else {})
                       for c in res.get('checks', [])],
           'equal': [g.get('equal') for g in res.get('equal', [])],
           'call_error': res.get('error'), 'result_sha256': hashlib.sha256(text.encode()).hexdigest(),
           'result_chars': len(text), 'ms': int((time.time() - t0) * 1000)}
    try:
        with open(LOG, 'a') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except OSError:
        pass
    return text


if __name__ == '__main__':
    S.run()
