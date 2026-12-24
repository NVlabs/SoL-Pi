# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Chromium helpers for deckkit and plotkit.

Record and block requests outside file, data and blob URLs so previews expose missing offline assets."""
import contextlib
import json
import os
import shutil
import tempfile
from pathlib import Path

ALLOWED = ("file:", "data:", "blob:", "about:")
PACK_ENV = Path(__file__).resolve().parents[1] / "env"


@contextlib.contextmanager
def browser():
    """Launch Chromium with the local font configuration when available."""
    from playwright.sync_api import sync_playwright
    exe = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or os.environ.get("PLAYWRIGHT_CHROMIUM") or (str(PACK_ENV / "wrap/chromium") if (PACK_ENV / "wrap/chromium").exists()
                                                     else shutil.which("chromium"))
    env = dict(os.environ)
    if (PACK_ENV / "fonts.conf").exists():
        env["FONTCONFIG_FILE"] = str(PACK_ENV / "fonts.conf")
    # Keep the path to Chromium's singleton socket within the Unix socket path limit.
    short = None
    if len(env.get("TMPDIR", "/tmp")) > 24 and os.access("/tmp", os.W_OK):
        short = tempfile.mkdtemp(prefix="dk", dir="/tmp")
        env["TMPDIR"] = short
    try:
        with sync_playwright() as p:
            try:
                b = p.chromium.launch(executable_path=exe, headless=env.get("STUDIO_HEADED") != "1" and exe != str(PACK_ENV / "wrap/chromium"), args=["--no-sandbox"], env=env)
            except Exception as e:  # keep the informative lines (the tail is only the shutdown log)
                msg = str(e)
                keep = [ln.strip() for ln in msg.splitlines() if ("[err]" in ln or "Error" in ln or "error" in ln)
                        and "cpufreq" not in ln and "scaling_" not in ln][:12]
                raise RuntimeError("Chromium did not start: " + " | ".join(keep)[:1500]) from None
            try:
                yield b
            finally:
                b.close()
    finally:
        if short:
            shutil.rmtree(short, ignore_errors=True)


class Page:
    """one offline page: blocked requests and console errors are recorded."""

    def __init__(self, b, viewport=(1280, 720), scale=1):
        self.ctx = b.new_context(viewport={"width": viewport[0], "height": viewport[1]}, device_scale_factor=scale)
        self.blocked, self.console = [], []

        def route(r):
            u = r.request.url
            if u.startswith(ALLOWED):
                r.continue_()
            else:
                self.blocked.append(u[:200])
                r.abort()
        self.ctx.route("**/*", route)
        self.pg = self.ctx.new_page()
        self.pg.on("console", lambda m: self.console.append(f"{m.type}: {m.text}"[:300]) if m.type in ("error", "warning") else None)
        self.pg.on("pageerror", lambda e: self.console.append(f"pageerror: {e}"[:300]))

    def goto(self, path, wait_ms=300):
        self.pg.goto(Path(path).resolve().as_uri(), wait_until="load")
        if wait_ms:
            self.pg.wait_for_timeout(wait_ms)
        return self.pg

    def cdp_fonts(self, selector):
        """platform fonts Chromium actually used for each element matching selector (document order):
        [{"familyName", "postScriptName", "isCustomFont", "glyphCount"}, ...] per element (CDP CSS.PlatformFontUsage)."""
        cdp = self.ctx.new_cdp_session(self.pg)
        cdp.send("DOM.enable")
        cdp.send("CSS.enable")
        root = cdp.send("DOM.getDocument", {"depth": -1})["root"]["nodeId"]
        out = []
        for nid in cdp.send("DOM.querySelectorAll", {"nodeId": root, "selector": selector})["nodeIds"]:
            try:
                out.append(cdp.send("CSS.getPlatformFontsForNode", {"nodeId": nid})["fonts"])
            except Exception as e:  # noqa
                out.append([{"error": str(e)[:120]}])
        cdp.detach()
        return out

    def close(self):
        self.ctx.close()


def dumps(o):
    return json.dumps(o, ensure_ascii=False, sort_keys=True)
