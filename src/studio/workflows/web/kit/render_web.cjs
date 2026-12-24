// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Cold one-shot page look for `kit-pair`. Same look as the resident Studio browser
// (harness/browser_server.cjs timed look): serves <root> over a local static HTTP server (port 0), fresh headless
// Chromium (swiftshader WebGL, deviceScaleFactor 1) at viewport <size>, waits for window.renderAt, checks the camera
// against window.cameraNames, then for each time calls renderAt(t, camera) and reads the canvas with toDataURL in the
// SAME evaluate. Prints one JSON line {ok, frames:[{t, png}], canvas, camera_names, console, errors}.
// usage: node render_web.cjs '<json>'
// json = {root, page, times, camera|null, size:[w,h], out_dir, timeout_s}
const { chromium } = require(process.env.PW_MODULE || "playwright");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const TYPES = { ".html": "text/html", ".htm": "text/html", ".js": "text/javascript", ".mjs": "text/javascript",
  ".cjs": "text/javascript", ".css": "text/css", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg", ".glb": "model/gltf-binary", ".gltf": "model/gltf+json", ".bin": "application/octet-stream",
  ".svg": "image/svg+xml", ".wasm": "application/wasm", ".env": "image/vnd.radiance", ".hdr": "image/vnd.radiance" };

(async () => {
  const spec = JSON.parse(process.argv[2]);
  const root = path.resolve(spec.root);
  const out = { ok: true, frames: [], console: [], errors: [], camera_used: null, canvas: null, camera_names: null };
  const server = http.createServer((req, res) => {
    let p = decodeURIComponent(new URL(req.url, "http://x").pathname);
    let f = path.join(root, p);
    if (!f.startsWith(root)) { res.writeHead(403).end(); return; }
    if (fs.existsSync(f) && fs.statSync(f).isDirectory()) f = path.join(f, "index.html");
    if (!fs.existsSync(f)) { res.writeHead(404).end(); return; }
    res.setHeader("Content-Type", TYPES[path.extname(f).toLowerCase()] || "application/octet-stream");
    res.setHeader("Cache-Control", "no-store");
    fs.createReadStream(f).pipe(res);
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const browser = await chromium.launch({ executablePath: process.env.CORPUS_CHROMIUM || undefined, headless: true,
    args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
  try {
    const [w, h] = spec.size || [960, 600];
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    const page = await ctx.newPage();
    page.on("console", (m) => { if (!/GL Driver Message|GPU stall due to ReadPixels/.test(m.text())) out.console.push(`${m.type()}: ${m.text()}`.slice(0, 300)); });
    page.on("pageerror", (e) => out.errors.push(String(e).slice(0, 300)));
    const tmo = (spec.timeout_s || 20) * 1000;
    await page.goto(`http://127.0.0.1:${server.address().port}/${spec.page.replace(/^\.?\/+/, "")}`, { waitUntil: "load", timeout: tmo });
    await page.waitForFunction(() => typeof window.renderAt === "function", null, { timeout: tmo })
      .catch(() => { throw new Error("the page defines no window.renderAt(t, camera) (waited " + (tmo / 1000) + " s)"); });
    const cam = spec.camera == null ? null : String(spec.camera);
    const names = await page.evaluate(() => Array.isArray(window.cameraNames) ? window.cameraNames.map(String) : null);
    out.camera_names = names;
    if (cam !== null && (!names || !names.includes(cam)))
      throw new Error(`no camera named ${JSON.stringify(cam)}; window.cameraNames = ${JSON.stringify(names)}`);
    out.camera_used = cam === null ? "default (renderAt called without a camera)" : cam;
    let n = 0;
    for (const t of spec.times) {
      const r = await page.evaluate(({ t, cam }) => {
        const c = document.querySelector("canvas");
        if (!c || !c.toDataURL) throw new Error("no canvas on the page");
        const ret = window.renderAt(t, cam === null ? undefined : cam);
        if (ret && typeof ret.then === "function") throw new Error("renderAt must draw synchronously (it returned a Promise)");
        return { url: c.toDataURL("image/png"), w: c.width, h: c.height };
      }, { t, cam });
      const png = path.join(spec.out_dir, `web_${++n}.png`);
      fs.writeFileSync(png, Buffer.from(r.url.split(",")[1], "base64"));
      out.frames.push({ t, png });
      out.canvas = [r.w, r.h];
    }
  } catch (e) {
    out.ok = false;
    out.errors.push(String(e).slice(0, 800));
  } finally {
    await browser.close();
    server.close();
  }
  out.console = out.console.slice(-20);
  out.errors = out.errors.slice(-10);
  process.stdout.write(JSON.stringify(out) + "\n");
})();
