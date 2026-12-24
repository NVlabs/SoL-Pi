// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Resident headless Chromium for the Studio AP MCP (stand-in for the supplied server/browser_worker; same page handling as
// the supplied checker renderer render_frames.cjs: static HTTP server on 127.0.0.1:0 over <workspace>, deviceScaleFactor 1,
// swiftshader, renderAt(t) + canvas.toDataURL in ONE evaluate). One JSON request per stdin line, one JSON reply per line.
// The page is reloaded when the path or viewport changes, on request, or when any file it loaded changed on disk.
// usage: node browser_worker.cjs <workspace> <tmpdir>      env: STUDIO_CHROMIUM (headless shell), NODE_PATH (playwright)
const { chromium } = require("playwright");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const ROOT = fs.realpathSync(process.argv[2]);
const TMP = process.argv[3];
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
  ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml", ".wasm": "application/wasm" };
const served = new Map();   // real path -> mtimeMs at serve time (files the current page loaded)
const server = http.createServer((req, res) => {
  let f;
  try {
    f = fs.realpathSync(path.join(ROOT, decodeURIComponent(new URL(req.url, "http://x").pathname)));
    if (!(f === ROOT || f.startsWith(ROOT + path.sep))) throw new Error("outside");
    if (fs.statSync(f).isDirectory()) f = path.join(f, "index.html");
    if (!fs.existsSync(f)) throw new Error("missing");
  } catch { res.writeHead(404).end(); return; }
  served.set(f, fs.statSync(f).mtimeMs);
  res.setHeader("Content-Type", TYPES[path.extname(f).toLowerCase()] || "application/octet-stream");
  res.setHeader("Cache-Control", "no-store");
  fs.createReadStream(f).pipe(res);
});
let browser = null, ctx = null, page = null, cur = null, errors = [], consoleMsgs = [];
function changed() {
  for (const [f, m] of served) { try { if (fs.statSync(f).mtimeMs !== m) return true; } catch { return true; } }
  return false;
}
async function open(req) {
  if (!browser) browser = await chromium.launch({ executablePath: process.env.STUDIO_CHROMIUM || undefined, headless: true,
    args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
  if (ctx) await ctx.close().catch(() => {});
  served.clear(); errors = []; consoleMsgs = [];
  const size = req.size || [960, 600];
  ctx = await browser.newContext({ viewport: { width: size[0], height: size[1] }, deviceScaleFactor: 1 });
  page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error" || m.type() === "warning") consoleMsgs.push(`${m.type()}: ${m.text()}`.slice(0, 300)); });
  page.on("pageerror", (e) => errors.push(String(e).slice(0, 400)));
  cur = { path: req.path, size: JSON.stringify(size) };
  await page.goto(`http://127.0.0.1:${server.address().port}/${req.path.replace(/^\/+/, "")}`, { waitUntil: "load", timeout: (req.timeout_s || 20) * 1000 });
}
async function handle(req) {
  const out = { id: req.id, ok: true, reloaded: false, errors: [], console: [], frames: [] };
  const to = (req.timeout_s || 20) * 1000;
  try {
    if (!page || !cur || cur.path !== req.path || cur.size !== JSON.stringify(req.size || [960, 600]) || req.reload || changed()) {
      await open(req);
      out.reloaded = true;
    }
    if (req.wait_for) await page.waitForFunction(req.wait_for, null, { timeout: to });
    const lk = req.look;
    if (lk && typeof lk === "object" && Array.isArray(lk.times)) {
      await page.waitForFunction(() => typeof window.renderAt === "function", null, { timeout: to });
      out.camera_names = await page.evaluate(() => Array.isArray(window.cameraNames) ? window.cameraNames : null);
      for (let i = 0; i < lk.times.length; i++) {
        const t = lk.times[i];
        const url = await page.evaluate(([t, cam]) => {
          window.renderAt(t, cam === null ? undefined : cam);
          const c = document.querySelector("canvas");
          return c ? c.toDataURL("image/png") : null;
        }, [t, lk.camera === undefined ? null : lk.camera]);
        if (!url) throw new Error("no <canvas> on the page");
        const f = path.join(TMP, `web_${req.id}_${i}.png`);
        fs.writeFileSync(f, Buffer.from(url.split(",")[1], "base64"));
        out.frames.push({ t, png: f });
      }
      out.canvas = await page.evaluate(() => { const c = document.querySelector("canvas"); return c ? [c.width, c.height] : null; });
    }
    if (req.js) {
      const v = await page.evaluate(req.js);
      try { out.js_result = JSON.stringify(v === undefined ? null : v).slice(0, 4000); } catch { out.js_result = String(v).slice(0, 4000); }
    }
    if (lk === true) {
      const f = path.join(TMP, `web_${req.id}_shot.png`);
      await page.screenshot({ path: f });
      out.png = f;
      out.canvas = await page.evaluate(() => { const c = document.querySelector("canvas"); return c ? [c.width, c.height] : null; });
    }
  } catch (e) {
    out.ok = false;
    errors.push(String(e).slice(0, 800));
  }
  out.errors = errors.splice(0); out.console = consoleMsgs.splice(0);
  return out;
}
(async () => {
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const rl = readline.createInterface({ input: process.stdin });
  for await (const line of rl) {
    if (!line.trim()) continue;
    let req;
    try { req = JSON.parse(line); } catch { process.stdout.write(JSON.stringify({ ok: false, errors: ["bad request"] }) + "\n"); continue; }
    process.stdout.write(JSON.stringify(await handle(req)) + "\n");
  }
  if (browser) await browser.close().catch(() => {});
  server.close();
  process.exit(0);
})();
