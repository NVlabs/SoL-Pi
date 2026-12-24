// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Resident headless Chromium for the SoL-Studio MCP server. Requests that leave the loopback origin are aborted.
// Serves <root> over a local static HTTP server (port 0) and answers JSON-line requests on stdin:
//   {"id", "path", "size":[w,h], "reload": bool, "wait_for": js-expr, "js": js, "look": true|false|{"times":[..],"camera"},
//    "selector": css (canvas for timed looks, default "canvas"), "timeout_s"}
// Replies one JSON line: {"id", "ok", "reloaded", "png" | "frames":[{"t","png"}], "camera_used", "console", "errors",
//    "js_result", "canvas", "secs"}.
const { chromium } = require(process.env.STUDIO_PW_MODULE || process.env.PW_MODULE || "playwright");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");

const root = fs.realpathSync(path.resolve(process.argv[2]));
const shotDir = process.argv[3];
const TYPES = { ".html": "text/html", ".htm": "text/html", ".js": "text/javascript", ".mjs": "text/javascript",
  ".cjs": "text/javascript", ".css": "text/css", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg", ".webp": "image/webp", ".glb": "model/gltf-binary", ".gltf": "model/gltf+json", ".bin": "application/octet-stream",
  ".svg": "image/svg+xml", ".wasm": "application/wasm", ".env": "image/vnd.radiance", ".hdr": "image/vnd.radiance",
  ".ktx2": "application/octet-stream", ".exr": "application/octet-stream" };

function inside(real, base) { return real === base || real.startsWith(base + path.sep); }

function resolveUrl(u) {
  const p = decodeURIComponent(new URL(u, "http://x").pathname);
  const base = root;
  const f = path.resolve(base, p.slice(1));
  let real;
  try { real = fs.realpathSync(f); } catch (e) { return null; }
  if (!inside(real, base)) return null;
  if (fs.statSync(real).isDirectory()) {
    try { real = fs.realpathSync(path.join(real, "index.html")); } catch (e) { return null; }
    if (!inside(real, base)) return null;
  }
  return fs.statSync(real).isFile() ? real : null;
}

// Track the actual HTML request graph, including missing files and dependencies
// in inputs/, vendor/ or elsewhere. Keep the first version seen in this page.
const dependencies = new Map();
function resource(url) {
  try {
    const file = resolveUrl(url);
    if (file) {
      const s = fs.statSync(file, { bigint: true });
      return { file, version: [file, s.dev, s.ino, s.size, s.mtimeNs, s.ctimeNs].join(":") };
    }
  } catch (e) {
    if (!(e instanceof URIError) && !e.code) throw e;
  }
  return { file: null, version: null };
}

const server = http.createServer((req, res) => {
  const url = req.url.split("?")[0];
  const { file: f, version } = resource(url);
  if (!dependencies.has(url)) dependencies.set(url, version);
  if (!f) { res.writeHead(404).end(); return; }
  res.setHeader("Content-Type", TYPES[path.extname(f).toLowerCase()] || "application/octet-stream");
  res.setHeader("Cache-Control", "no-store");
  fs.createReadStream(f).on("error", () => res.destroy()).pipe(res);
});

(async () => {
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${server.address().port}`;
  const launch = { headless: true, args: ["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
    "--disable-background-networking", "--disable-component-update", "--disable-domain-reliability", "--no-first-run"] };
  launch.executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || process.env.CORPUS_CHROMIUM || undefined;
  const browser = await chromium.launch({ ...launch, handleSIGTERM: false });
  process.once("SIGTERM", () => {
    browser.close().finally(() => process.exit(0));
  });
  const guard = async (ctx, sink) => ctx.route("**/*", (route) => {
    const u = route.request().url();
    if (u.startsWith(base + "/")) return route.continue();
    sink.push("blocked non-loopback request: " + u.slice(0, 200));
    return route.abort("blockedbyclient");
  });
  const ctx = await browser.newContext({ viewport: { width: 960, height: 600 }, deviceScaleFactor: 1, serviceWorkers: "block" });
  let cur = { url: null, size: null };
  let buf = { console: [], errors: [] };
  await guard(ctx, buf.errors);
  const page = await ctx.newPage();
  page.on("console", (m) => { if (!/GL Driver Message|GPU stall due to ReadPixels/.test(m.text())) buf.console.push(`${m.type()}: ${m.text()}`.slice(0, 300)); });
  page.on("pageerror", (e) => buf.errors.push(String(e).slice(0, 300)));
  let n = 0;
  process.stdout.write(JSON.stringify({ ready: true, base, browser: browser.version() }) + "\n");
  const rl = readline.createInterface({ input: process.stdin });
  for await (const line of rl) {
    let req;
    try { req = JSON.parse(line); } catch { continue; }
    const t0 = Date.now();
    const out = { id: req.id, ok: true, reloaded: false };
    const tmo = (req.timeout_s || 20) * 1000;
    try {                                             // ---- html page
      const [w, h] = req.size || [960, 600];
      const url = base + "/" + req.path.split("/").map(encodeURIComponent).join("/");
      const sizeKey = `${w}x${h}`;
      out.changed = [];
      for (const [key, version] of dependencies) {
        if (resource(key).version !== version) out.changed.push(key.slice(1));
      }
      if (req.reload || out.changed.length || cur.url !== url || cur.size !== sizeKey) {
        cur.url = null;  // failed navigation must be retried
        dependencies.clear();
        if (cur.size !== sizeKey) await page.setViewportSize({ width: w, height: h });
        buf.console.length = 0; buf.errors.length = 0;
        const response = await page.goto(url, { waitUntil: "load", timeout: tmo });
        if (!response?.ok()) throw new Error("page load failed: " + response?.status());
        cur = { url, size: sizeKey };
        out.reloaded = true;
      }
      if (req.wait_for) await page.waitForFunction(req.wait_for, null, { timeout: tmo });
      if (req.js) out.js_result = await page.evaluate(req.js);
      const look = req.look;
      if (look && typeof look === "object") {
        await page.waitForFunction(() => typeof window.renderAt === "function", null, { timeout: tmo })
          .catch(() => { throw new Error("the page defines no window.renderAt(t, camera) (waited " + (tmo / 1000) + " s)"); });
        const cam = look.camera == null ? null : String(look.camera);
        const names = await page.evaluate(() => Array.isArray(window.cameraNames) ? window.cameraNames.map(String) : null);
        out.camera_names = names;
        if (cam !== null && (!names || !names.includes(cam)))
          throw new Error(`no camera named ${JSON.stringify(cam)}; window.cameraNames = ${JSON.stringify(names)}`);
        out.camera_used = cam === null ? "default (renderAt called without a camera)" : cam;
        out.frames = [];
        for (const t of look.times) {
          const r = await page.evaluate(({ t, cam, sel }) => {
            const c = document.querySelector(sel);
            if (!c || !c.toDataURL) throw new Error(`no canvas matches ${sel}`);
            const ret = window.renderAt(t, cam === null ? undefined : cam);
            if (ret && typeof ret.then === "function") throw new Error("renderAt must draw synchronously (it returned a Promise)");
            return { url: c.toDataURL("image/png"), w: c.width, h: c.height };
          }, { t, cam, sel: req.selector || "canvas" });
          const png = path.join(shotDir, `web_${process.pid}_${++n}.png`);
          fs.writeFileSync(png, Buffer.from(r.url.split(",")[1], "base64"));
          out.frames.push({ t, png });
          out.canvas = [r.w, r.h];
        }
      } else if (look) {
        const png = path.join(shotDir, `web_${process.pid}_${++n}.png`);
        await page.screenshot({ path: png });
        out.png = png;
      }
    } catch (e) {
      out.ok = false;
      out.errors_call = String(e).slice(0, 800);
    }
    out.console = buf.console.slice(-20);
    out.errors = buf.errors.slice(-10);
    if (out.errors_call) out.errors.push(out.errors_call);
    delete out.errors_call;
    buf.console.length = 0; buf.errors.length = 0;
    out.secs = (Date.now() - t0) / 1000;
    process.stdout.write(JSON.stringify(out) + "\n");
  }
  await browser.close();
  server.close();
})();
