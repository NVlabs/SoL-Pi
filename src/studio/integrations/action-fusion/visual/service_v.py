# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Verify Aseprite frames, atlas exports and canvas pixels against the task contract.

Append a text block after successful chain_start and look calls and edits to linked
sources or targets. Use an isolated browser context and private temporary storage.
Tool errors skip verification. Images and workspace files are left untouched.

Usage: python3 service_v.py <workspace> <log.jsonl> or python3 service_v.py --schema."""
import atexit
import hashlib
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))          # python -I does not put the script dir on sys.path
import service as S  # noqa: E402  (registers the four tools on S.server exactly as the base server)
import vfverify as VF  # noqa: E402
from mcp.types import TextContent  # noqa: E402

if S.SCHEMA_MODE:
    CONTRACT, WHY, VWORKER = None, "schema mode", None
else:
    CONTRACT, WHY = VF.load_contract(S.WS, HERE / "contracts")
    VWORKER = VF.Worker(HERE / "browser_worker.cjs", S.WS, S.TMP / "vf_browser", S.LOG.parent / "vf")
_finish, _shutdown0 = S.finish, S._shutdown


def _same(p, q):
    try:
        return S._abs(p) == S._abs(q)
    except Exception:  # noqa
        return False


def qualifies(rec):
    if rec.get("error"):
        return False
    tool, cfg = rec.get("tool"), S._link["cfg"]
    if tool in ("chain_start", "look"):
        return True
    if tool == "aseprite":
        return bool(rec.get("linked")) or bool(CONTRACT and rec.get("file") and _same(rec["file"], CONTRACT["source"]))
    if tool == "web":
        p = rec.get("path")
        return bool(p) and (bool(CONTRACT and _same(p, CONTRACT["page"])) or bool(cfg and _same(p, cfg["target"])))
    return False


def finish(rec, t0, blocks):
    if not S.SCHEMA_MODE and qualifies(rec):
        t1 = time.time()
        try:
            if CONTRACT is None:
                res = {"text": f"{VF.MARK} INCOMPLETE: {WHY}. This is NOT an all-clear.", "verdict": "INCOMPLETE", "stages": {}, "first": {}}
            else:
                res = VF.verify(S.WS, CONTRACT, S.TMP, VWORKER.call, linked=S._link["cfg"])
        except Exception as e:  # noqa
            res = {"text": f"{VF.MARK} INCOMPLETE: the readback failed ({type(e).__name__}: {str(e)[:200]}). This is NOT an all-clear.",
                   "verdict": "INCOMPLETE", "stages": {}, "first": {}, "error": repr(e)[:400]}
        blocks = list(blocks) + [TextContent(type="text", text=res["text"])]
        rec["vf"] = {"verdict": res["verdict"], "stages": res.get("stages"), "first": res.get("first"), "checks_ok": res.get("checks_ok"),
                     "checks": res.get("checks"), "error": res.get("error"), "secs": round(time.time() - t1, 3), "chars": len(res["text"]),
                     "text_sha256": hashlib.sha256(res["text"].encode()).hexdigest(), "text": res["text"]}
    return _finish(rec, t0, blocks)


def _shutdown(*_):
    try:
        if VWORKER is not None:
            VWORKER.close()
    finally:
        _shutdown0()


S.finish = finish          # every tool resolves `finish` / `_shutdown` from the service module at call time
S._shutdown = _shutdown
atexit.register(_shutdown)

if __name__ == "__main__":
    if S.SCHEMA_MODE:
        import asyncio
        import json
        print(json.dumps({"tools": [t.model_dump(mode="json", exclude_none=True) for t in asyncio.run(S.server.list_tools())]}))
        sys.exit(0)
    try:
        S.server.run()
    finally:
        _shutdown()
