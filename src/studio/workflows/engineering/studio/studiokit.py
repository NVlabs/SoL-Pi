# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Shared host-side machinery of the engineering pack's Studio MCP servers (one server process per run, stdio).

A Studio links the agent's own build script (`bash outputs/make.sh`), runs it on the host and WAITS for the whole
cross-engine chain to finish (no polling by the agent), then returns one observation (fact lines + one image) made with
the public workflow kit. Every later Studio call first checks the chain signature (inputs + the
agent's scripts under outputs/) and re-runs the build if anything changed, whichever tool made the change.
Children run in their own process group and are killed on timeout / server exit. Log: one JSON line per call."""
import atexit
import base64
import hashlib
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

from mcp.types import ImageContent, TextContent

NOISE = re.compile(r"^(Fra:\d+|\s*\| |Sample \d|Remaining|Mem:|Rendering \d|Path Tracing|Updating |Synchroniz|"
                   r"Loading render kernels|Scene, View|Saved: |  Time: |Time: \d|frame=\s*\d|size=\s*\d)")
ERR = re.compile(r"error|traceback|exception|failed|not found|no such|invalid|denied|\w+Error", re.I)


class Chain:
    def __init__(self, ws, log, script_suffixes=(".sh", ".py", ".json", ".srt", ".csv", ".txt", ".cube", ".scad",
                                                  ".ini", ".yaml", ".yml", ".toml", ".rb", ".lydrc", ".pvsm")):
        self.ws, self.logp = Path(ws).resolve(), Path(log)
        self.suffixes = set(script_suffixes)
        self.build, self.sig, self.last, self.n = None, None, None, 0
        self.attempt_sig = None
        self.proc = None
        atexit.register(self.kill)
        for s in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(s, self._sig)

    # ---------------------------------------------------------------------------------------------- bookkeeping
    def log(self, rec):
        rec = {"unix": round(time.time(), 3), **rec}
        with self.logp.open("a") as f:
            f.write(json.dumps(rec, default=str) + "\n")

    def rel(self, p):
        q = (self.ws / p).resolve()
        if q != self.ws and self.ws not in q.parents:
            raise ValueError(f"{p} is outside the workspace")
        return q.relative_to(self.ws).as_posix()

    def files(self):
        out = []
        for top in ("inputs", "outputs"):
            base = self.ws / top
            if not base.is_dir():
                continue
            for p in base.rglob("*"):
                rp = p.relative_to(self.ws)
                if any(part.startswith("_") or part.startswith(".") for part in rp.parts[1:]):
                    continue
                if p.is_file() and (top == "inputs" or p.suffix.lower() in self.suffixes):
                    out.append(p)
        if self.build and (self.ws / self.build).is_file():
            out.append(self.ws / self.build)
        return sorted(set(out))

    def signature(self):
        h = hashlib.sha256()
        for p in self.files():
            st = p.stat()
            h.update(f"{p.relative_to(self.ws)}|{st.st_size}|{st.st_mtime_ns}|{st.st_ctime_ns}\n".encode())
        return h.hexdigest()

    def linked(self):
        return self.build is not None

    def stale(self, *, preview=False):
        if not self.linked():
            # A fresh process cannot verify a previous build's inputs or exit code.
            # Standalone QC of external files and pre-link engine calls still work.
            if preview and any((self.ws / "outputs" / "_studio").glob("build_*.log")):
                self.log({"tool": "look", "ok": False, "stale": True, "linked": False})
                raise ValueError("STALE: previous build found. Call chain_start to link and rebuild before look.")
            return False
        if self.signature() != self.attempt_sig:
            return True
        self.require_success()
        return False

    def require_success(self):
        if self.last and self.last["rc"]:
            self.log({"tool": "build", "ok": False, "stale": True, "build_rc": self.last["rc"],
                      "attempt_sig": self.attempt_sig, "success_sig": self.sig, "log": self.last["log"]})
            raise ValueError("\n".join(self.build_lines(self.last, "FAILED") + [
                "STALE: previews withheld. Fix the sources or call chain_start to retry."]))

    # ---------------------------------------------------------------------------------------------- build
    def run_build(self, timeout, env=None):
        logf = self.ws / "outputs" / "_studio" / f"build_{self.n + 1:03d}.log"
        logf.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        with logf.open("wb") as fo:
            self.proc = subprocess.Popen(["bash", self.build], cwd=self.ws, stdout=fo, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, start_new_session=True, env=env)
            try:
                rc = self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.kill()
                rc = 124
        self.proc = None
        self.n += 1
        self.attempt_sig = self.signature()
        if rc == 0:
            self.sig = self.attempt_sig
        txt = logf.read_text(errors="replace").splitlines()
        keep = [ln for ln in txt if ln.strip() and not NOISE.match(ln)]
        self.last = {"rc": rc, "secs": round(time.time() - t0, 1), "log": logf.relative_to(self.ws).as_posix(),
                     "n": self.n, "tail": keep[-30:] if rc else keep[-6:],
                     "errors": [ln for ln in keep if ERR.search(ln)][-12:]}
        self.require_success()
        return self.last

    def build_lines(self, b, reason):
        head = [f"build #{b['n']} ({reason}): `bash {self.build}` rc={b['rc']} in {b['secs']} s (full log {b['log']})"]
        if b["rc"] == 124:
            head.append("build timed out and was stopped")
        if b["rc"]:
            head += ["--- build output (tail, progress lines removed) ---"] + b["tail"][-30:]
        elif b["errors"]:
            head += ["warnings/errors seen in the build log:"] + b["errors"][-5:]
        return head

    def kill(self):
        p = self.proc
        if p is not None and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except Exception:  # noqa: BLE001
                    pass

    def _sig(self, *_):
        self.kill()
        os._exit(0)


def text(lines):
    return TextContent(type="text", text="\n".join(str(x) for x in lines if x is not None and x != "") or "(no output)")


def image(png):
    return ImageContent(type="image", mimeType="image/png", data=base64.b64encode(Path(png).read_bytes()).decode())


def run_engine(cmd, cwd, timeout, env=None):
    """Blocking engine call in its own process group (host waits); returns rc, filtered text."""
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, env=env)
    try:
        out, _ = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:  # noqa: BLE001
            pass
        out, _ = p.communicate()
        rc = 124
    lines = [ln for ln in out.decode("utf-8", "replace").splitlines() if ln.strip() and not NOISE.match(ln)]
    return rc, lines
