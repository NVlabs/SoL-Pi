// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Resident form of capture.mjs for the studio: ONE headless Chromium (SwiftShader) and ONE static server
// on SITE_DIR stay up; every request line on stdin {"out": PNG, "query": "storey=...", "size": [w, h]} opens a fresh
// page (viewport w x h, deviceScaleFactor 1, no network but 127.0.0.1), waits for window.AEC_VIEW.ready, screenshots it
// and answers one JSON line {report, timings, console, blocked} on stdout (the same record capture.mjs prints).
// usage: node studio_browser.mjs SITE_DIR [--timeout 90]      ("ready" line once the browser is up)
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)(process.env.STUDIO_PW_MODULE || 'playwright');

const args = process.argv.slice(2);
const root = path.resolve(args[0]);
const timeoutS = Number(args.includes('--timeout') ? args[args.indexOf('--timeout') + 1] : '90');
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json',
  '.wasm': 'application/wasm', '.ifc': 'application/octet-stream', '.png': 'image/png', '.css': 'text/css', '.frag': 'application/octet-stream' };
const server = http.createServer((req, res) => {
  const u = decodeURIComponent(new URL(req.url, 'http://x').pathname);
  const p = path.resolve(root, '.' + (u.endsWith('/') ? u + 'index.html' : u));
  if (!p.startsWith(root) || !fs.existsSync(p) || fs.statSync(p).isDirectory()) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { 'Content-Type': MIME[path.extname(p)] || 'application/octet-stream', 'Cache-Control': 'no-store' });
  fs.createReadStream(p).pipe(res);
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const port = server.address().port;
const glArgs = ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'];
const tb = performance.now();
const browser = await chromium.launch({ headless: true, executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH, args: [...glArgs, '--no-sandbox', '--disable-dev-shm-usage'] });
const launchS = (performance.now() - tb) / 1000;
process.stdout.write(JSON.stringify({ ready: true, browser_launch_s: launchS }) + '\n');

async function shot(req) {
  const t0 = performance.now();
  const [W, H] = req.size || [960, 640];
  const out = { report: null, timings: {}, console: [], blocked: [] };
  let page;
  try {
    page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
    page.on('console', (m) => { if (out.console.length < 20) out.console.push(`${m.type()}: ${m.text()}`.slice(0, 300)); });
    page.on('pageerror', (e) => { if (out.console.length < 20) out.console.push(`pageerror: ${String(e).slice(0, 300)}`); });
    await page.route('**/*', (r) => {
      const u = new URL(r.request().url());
      if (u.origin === `http://127.0.0.1:${port}`) return r.continue();
      out.blocked.push(u.href.slice(0, 200));
      return r.abort();
    });
    const tl = performance.now();
    await page.goto(`http://127.0.0.1:${port}/index.html${req.query ? '?' + req.query : ''}`);
    await page.waitForFunction(() => window.AEC_VIEW && window.AEC_VIEW.ready === true, null, { timeout: timeoutS * 1000 });
    out.timings.page_ready_s = (performance.now() - tl) / 1000;
    out.report = await page.evaluate(() => JSON.parse(JSON.stringify(window.AEC_VIEW)));
    const ts = performance.now();
    await page.screenshot({ path: req.out });
    out.timings.screenshot_s = (performance.now() - ts) / 1000;
  } catch (e) {
    out.error = String(e).slice(0, 2000);
  } finally {
    if (page) await page.close().catch(() => {});
    out.timings.total_s = (performance.now() - t0) / 1000;
  }
  return out;
}

const rl = readline.createInterface({ input: process.stdin });
for await (const line of rl) {
  if (!line.trim()) continue;
  const req = JSON.parse(line);
  if (req.op === 'quit') break;
  process.stdout.write(JSON.stringify(await shot(req)) + '\n');
}
await browser.close();
server.close();
process.exit(0);
