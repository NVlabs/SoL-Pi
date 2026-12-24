# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""w18 Studio: inputs -> DuckDB SQL -> Plotly -> offline HTML dashboard as one fused, self-syncing chain.
usage: python3 studio_w18.py <workspace> <log.jsonl>
Tools: chain_start(build), look(view), sql(query). Sheets and facts come from the native plotkit functions
(kits/plotkit.py), the same as `plotkit look|sql`."""
import base64
import concurrent.futures as _cf
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "kits"))
sys.dont_write_bytecode = True
import plotkit as K  # noqa: E402
import studio_core as C  # noqa: E402

# Playwright's sync API cannot run on the MCP server's asyncio thread; every kit call runs on one
# worker thread and the tool blocks until it is done.
_POOL = _cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix="plotkit")


def _off(fn, *a):
    return _POOL.submit(fn, *a).result()


ws, log = C.main_args()
S = C.Studio("studio", ws, log,
             chain_globs=["inputs/**/*"] + [f"outputs/*.{x}" for x in ("sh", "py", "sql", "json", "csv", "yml", "yaml", "toml")],
             derived_globs=["outputs/.plotkit/*"],
             template=K.TEMPLATE,
             look_fn=lambda w, png, view: _off(K.look, w, png, view or "all"))

S.register_standard(
    start_doc="""Link the chain and build it once. `build` is your rebuild script (default outputs/make.sh); a starter
    (runs every outputs/*.py with the pack python, which has duckdb and plotly) is written only if it does not exist.
    Returns ONE sheet: every outputs/*.html dashboard as Chromium draws it offline (network blocked), plus <= 10 facts
    (file size, plotly.js inline or not, external resources, each figure's title/axis titles and every trace as
    written into the HTML: type, mode, points, first/last x, sum of y, null y, connectgaps; blocked requests/console
    errors; freshness against inputs/). Afterwards any change to inputs/, the build script or outputs/ sources
    (*.py *.sh *.sql *.json *.csv *.yml *.toml), by any tool, re-runs the build at the next Studio call.""",
    look_doc="""Re-sync (re-run the build if any chain file changed) and return the sheet. view: all | charts | data
    (data = facts only, no browser picture).""")


@S.mcp.tool()
def sql(query: str, max_rows: int = 40):
    """Run one DuckDB SQL query from the workspace root (after syncing the chain; relative paths such as
    'inputs/trips/*.csv' work, read_csv/read_parquet etc. available) and return the result table as an image plus
    its columns/types and first rows as text."""
    t0 = time.time()
    rec = {"tool": "sql", "args": {"query": query[:2000], "max_rows": max_rows}, "t": t0}
    head = S.sync_head(rec, t0)
    png = S.tmp / f"sql_{int(t0 * 1000)}.png"
    try:
        p, lines = _off(K.sql, S.ws, query, png, int(max_rows))
    except Exception as e:  # noqa
        rec.update(ok=False, error=str(e)[:300])
        return S.finish(rec, t0, C.text("\n".join(head + [f"sql failed: {type(e).__name__}: {e}"[:900]])))
    if not p:
        rec.update(ok=True, png_bytes=0)
        return S.finish(rec, t0, C.text("\n".join(head + lines)))
    data = Path(p).read_bytes()
    w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    blocks = [C.ImageContent(type="image", mimeType="image/png", data=base64.b64encode(data).decode())] + \
        C.text("\n".join([f"image: {w}x{h} px PNG"] + head + lines)[:6000])
    rec.update(png_bytes=len(data), image_wh=[w, h], ok=True)
    return S.finish(rec, t0, blocks)


if __name__ == "__main__":
    S.run()
