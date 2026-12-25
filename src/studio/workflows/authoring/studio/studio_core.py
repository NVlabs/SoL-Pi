# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Shared Studio core for the authoring pack (same architecture as the original dom/pcb and gv Studios).

One stdio MCP server per run: `python3 studio_<wf>.py <workspace> <log.jsonl>`. Tools: chain_start, look, plus the
workflow's own verb(s). chain_start(build) writes the workflow's starter build script where none exists (never
overwrites), links it, runs it once and returns ONE sheet image + <= 10 fact lines. After that, every edit to a chain
file (inputs/, the build script, sources under outputs/), made through Studio or any other tool, re-runs the agent's
own build (`bash <build>`) at the next Studio call before the sheet is drawn. Calls block until the engines are done
(the host handles waiting). Sheets/facts come from the same kit functions as the CLI commands.
Every call is logged as one JSON line (tool, args, secs, sync/build rc, facts, image size); no hidden data is read."""
import base64
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

ERR_LINE = re.compile(r"error|traceback|exception|failed|not found|no such|invalid|line \d+|\w+Error|fatal", re.I)


class Studio:
    def __init__(self, name, ws, log, chain_globs, derived_globs, template, look_fn, build_default="outputs/make.sh",
                 build_timeout=None):
        self.ws, self.logp = Path(ws).resolve(), Path(log)
        self.logp.parent.mkdir(parents=True, exist_ok=True)
        self.chain_globs, self.derived_globs = chain_globs, derived_globs
        self.template, self.look_fn, self.build_default = template, look_fn, build_default
        self.build_timeout = build_timeout
        self._temp = TemporaryDirectory(prefix=f"studio_{name}_", dir=os.environ.get("TMPDIR"))
        self.tmp = Path(self._temp.name)
        self.link = {"build": None, "sig": None, "attempt_sig": None, "n_sync": 0, "last": None}
        self.mcp = FastMCP(name)

    # ------------------------------------------------------------ chain bookkeeping
    def log(self, rec):
        with self.logp.open("a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def chain_files(self):
        out = set()
        for g in self.chain_globs:
            for p in self.ws.glob(g):
                if p.is_file():
                    rel = p.relative_to(self.ws).as_posix()
                    if not any(fnmatch.fnmatch(rel, d) for d in self.derived_globs):
                        out.add(rel)
        if self.link["build"]:
            out.add(self.link["build"])
        return sorted(out)

    def sig(self):
        h = hashlib.sha256()
        for rel in self.chain_files():
            p = self.ws / rel
            try:
                h.update(rel.encode() + b"\0" + p.read_bytes() + b"\0")
            except OSError:
                h.update(rel.encode() + b"\0missing\0")
        return h.hexdigest()

    def run_build(self):
        t0 = time.time()
        cmd = ["bash", self.link["build"]]
        try:
            q = subprocess.run(cmd, cwd=self.ws, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
                               timeout=self.build_timeout)
            rc, text = q.returncode, (q.stdout or "") + (q.stderr or "")
        except subprocess.TimeoutExpired as e:
            rc, text = "timeout", str(e)
        lines = [l[:300] for l in text.splitlines() if l.strip()]
        errs = [l for l in lines if ERR_LINE.search(l)]
        tail = (errs[-12:] or lines[-12:]) if rc != 0 else []
        self.link["attempt_sig"] = self.sig()
        if rc == 0:
            self.link["sig"] = self.link["attempt_sig"]
        self.link["n_sync"] += 1
        self.link["last"] = {"rc": rc, "secs": round(time.time() - t0, 2), "tail": tail}
        return self.link["last"]

    def sync_head(self, rec, t0, *, force=False):
        """Gate every dependent read on the last attempt, including a revert to an old signature."""
        if not self.link["build"]:
            return []
        changed = force or self.sig() != self.link["attempt_sig"]
        result = self.run_build() if changed else self.link["last"]
        rec.update(synced=changed, build_rc=result["rc"], build_number=self.link["n_sync"],
                   attempt_sig=self.link["attempt_sig"], success_sig=self.link["sig"])
        if result["rc"] != 0:
            rec.update(ok=False, stale=True)
            self.finish(rec, t0, [])
            raise ValueError("\n".join(self.head_for(result) + [
                "STALE: previews withheld. Fix the sources or call chain_start to retry."]))
        return self.head_for(result) if changed else []

    # ------------------------------------------------------------ replies
    def sheet(self, head, view=None):
        png = self.tmp / f"sheet_{int(time.time() * 1000)}.png"
        try:
            path, facts = self.look_fn(self.ws, png, view)
        except Exception as e:  # noqa
            return [TextContent(type="text", text="\n".join(head + [f"look failed: {type(e).__name__}: {e}"[:600]]))], {}
        data = Path(path).read_bytes()
        w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")   # PNG IHDR
        blocks = [ImageContent(type="image", mimeType="image/png", data=base64.b64encode(data).decode()),
                  TextContent(type="text", text="\n".join([f"image: {w}x{h} px PNG"] + head + list(facts))[:4000])]
        return blocks, {"image_bytes": len(data), "png_bytes": len(data), "image_wh": [w, h], "facts": facts}

    def head_for(self, b):
        if b is None:
            return []
        if b["rc"] == 0:
            return [f"build: {self.link['build']} ok ({b['secs']}s, sync #{self.link['n_sync']})"]
        return [f"build: {self.link['build']} FAILED rc={b['rc']} ({b['secs']}s)"] + b["tail"]

    def finish(self, rec, t0, blocks, meta=None):
        t1 = time.time()
        rec.update(start=round(t0, 3), end=round(t1, 3), secs=round(t1 - t0, 2), wait_s=round(t1 - t0, 2),
                   n_images=sum(isinstance(b, ImageContent) for b in blocks), **(meta or {}))
        if "ok" not in rec:   # harness run_cell.studio_stats counts rec["ok"]
            rec["ok"] = rec["n_images"] > 0 and rec.get("build_rc") in (None, 0) and rec.get("rc") in (None, 0)
        self.log(rec)
        if not rec["ok"] and blocks and not rec["n_images"]:
            raise ValueError("\n".join(b.text for b in blocks if isinstance(b, TextContent)))
        return blocks

    # ------------------------------------------------------------ standard tools
    def register_standard(self, start_doc, look_doc):
        studio = self

        def chain_start(build: str = studio.build_default):
            t0 = time.time()
            rec = {"tool": "chain_start", "args": {"build": build}, "t": t0}
            b = (studio.ws / build).resolve()
            if studio.ws not in b.parents:
                return studio.finish(rec, t0, [TextContent(type="text", text="build must be inside the workspace")])
            created = False
            if not b.exists():
                b.parent.mkdir(parents=True, exist_ok=True)
                b.write_text(studio.template)
                os.chmod(b, 0o755)
                created = True
            studio.link["build"] = b.relative_to(studio.ws).as_posix()
            rec.update(created=created)
            head = [f"linked {studio.link['build']}" + (" (starter written)" if created else " (existing, not modified)")]
            blocks, meta = studio.sheet(head + studio.sync_head(rec, t0, force=True))
            return studio.finish(rec, t0, blocks, meta)

        def look(view: str | None = None):
            t0 = time.time()
            rec = {"tool": "look", "args": {"view": view}, "t": t0}
            if not studio.link["build"]:
                return studio.finish(rec, t0, [TextContent(type="text", text="no chain yet: call chain_start first")])
            head = studio.sync_head(rec, t0)
            blocks, meta = studio.sheet(head or ["(no chain file changed since the last build)"], view)
            return studio.finish(rec, t0, blocks, meta)

        chain_start.__doc__ = start_doc
        look.__doc__ = look_doc
        self.mcp.tool()(chain_start)
        self.mcp.tool()(look)

    def run(self):
        self.mcp.run()


def text(s):
    return [TextContent(type="text", text=s)]


def main_args():
    if len(sys.argv) != 3:
        sys.exit(f"usage: {sys.argv[0]} <workspace> <log.jsonl>")
    return sys.argv[1], sys.argv[2]
