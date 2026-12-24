# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Bounded JSON-lines transport shared by the core and paired Chromium previews."""
import json
import math
import os
import select
import subprocess
import threading
import time
from pathlib import Path

SCRIPT = Path(__file__).with_name("browser_server.cjs")


def reply(proc, timeout):
    # One command is in flight at a time. A partial line must not cause an
    # unbounded readline when a renderer or the Node event loop is wedged.
    deadline = time.monotonic() + timeout
    data = bytearray()
    while not data.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
            raise TimeoutError(f"web timeout after {timeout:g}s; browser reset, retry the call")
        chunk = os.read(proc.stdout.fileno(), 65536)
        if not chunk:
            raise RuntimeError("browser process ended (see browser_resident.log in the evidence dir)")
        data.extend(chunk)
    return json.loads(data)


class BrowserWorker:
    def __init__(self, workspace, tmp, evidence, env, on_start=None):
        self.command = [env.get("STUDIO_NODE") or env.get("NODE") or "node", str(SCRIPT), str(workspace), str(tmp)]
        self.log = Path(evidence) / "browser_resident.log"
        self.env = env
        self.on_start = on_start
        self.proc = None
        self.lock = threading.Lock()

    def close(self):
        proc, self.proc = self.proc, None
        if proc is None:
            return
        # SIGTERM tells the Node worker to close Chromium first. A late
        # response from a stopped worker can never reach the next caller.
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        proc.stdin.close()
        proc.stdout.close()

    def call(self, request):
        req = dict(request)
        req["timeout_s"] = float(self.env.get("STUDIO_WEB_TIMEOUT_S") or req.get("timeout_s", 30))
        timeout = req["timeout_s"]
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("STUDIO_WEB_TIMEOUT_S must be a positive number")
        with self.lock:
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self.close()
                    with self.log.open("a") as log:
                        self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                     stderr=log, env=self.env)
                    if self.on_start:
                        self.on_start(self.proc.pid)
                    if not reply(self.proc, 30).get("ready"):
                        raise RuntimeError("browser did not start")
                self.proc.stdin.write((json.dumps(req) + "\n").encode())
                self.proc.stdin.flush()
                result = reply(self.proc, timeout)
                if result.get("id") != req["id"]:
                    raise RuntimeError("browser reply did not match request")
                return result
            except Exception:
                self.close()
                raise
