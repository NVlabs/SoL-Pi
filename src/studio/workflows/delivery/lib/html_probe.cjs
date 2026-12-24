// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// html_probe.cjs - host-side browser engine of delivery_check (not an agent command).
// stdin: {"ws", "playwright", "exe", "ld", "checks": [{"id", "path", "actions": [...], "read": [...]}]}
// stdout: {"browser", "playwright", "results": {id: {...}}} or {"fatal": {"type", "message"}}
// One headless Chromium for all checks of a call, a fresh context per check. Offline: every request that is not a
// file inside the workspace (or data:/blob:) is aborted and listed. Actions are real Playwright user actions
// (actionability: attached, visible, stable, enabled, receives events) on the first match of the selector.
'use strict';
const fs = require('fs');
const path = require('path');
const url = require('url');

const ACTION_TIMEOUT = 5000;
const NAV_TIMEOUT = 15000;
const MAX_VALUES = 5;
const TEXT_CHARS = 300;
const LIST = 10;

function readStdin() {
  return new Promise((resolve, reject) => {
    const chunks = [];
    process.stdin.on('data', c => chunks.push(c));
    process.stdin.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    process.stdin.on('error', reject);
  });
}

function short(s, n) {
  s = String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  return s.length > n ? s.slice(0, n) + ' [...]' : s;
}

function firstLine(e) {
  return short(String((e && e.message) || e).split('\n')[0].replace(/^[a-zA-Z.]+: /, ''), 300);
}

function fpath(u) {   // file URL -> path; null for URLs that are not local paths (e.g. file://otherhost/x)
  try { return url.fileURLToPath(u); } catch (e) { return null; }
}

function classify(e, count) {
  const m = String((e && e.message) || e);
  if (/Unexpected token|is not a valid selector|Unknown engine|selector.*(parse|invalid)/i.test(m)) return 'bad_request';
  if (count === 0) return 'selector_not_found';
  if (/Timeout|timed out|not visible|not enabled|intercepts pointer|outside of the viewport|detached/i.test(m)) {
    return 'not_interactable';
  }
  if (/not an? (<select>|input|checkbox|radio)|Not a checkbox|Not an input|Element is not/i.test(m)) return 'bad_request';
  return 'engine_error';
}

async function main() {
  const req = JSON.parse(await readStdin());
  const ws = fs.realpathSync(req.ws);
  const inWs = p => { if (!p) return false; try { const r = fs.realpathSync(p); return r === ws || r.startsWith(ws + path.sep); } catch (e) { return path.resolve(p).startsWith(ws + path.sep); } };
  const rel = p => path.relative(ws, p).split(path.sep).join('/');
  let pw, browser;
  try {
    pw = require(req.playwright);
  } catch (e) {
    return {fatal: {type: 'engine_error', message: 'Playwright is not available: ' + firstLine(e)}};
  }
  const pwVersion = (() => { try { return require(path.join(req.playwright, 'package.json')).version; } catch (e) { return ''; } })();
  try {
    browser = await pw.chromium.launch({
      executablePath: req.exe || undefined, headless: true, chromiumSandbox: false, timeout: 60000,
      args: ['--disable-gpu', '--disable-dev-shm-usage', '--disable-extensions', '--no-first-run'],
      env: Object.assign({}, process.env, {LD_LIBRARY_PATH: req.ld}),
    });
  } catch (e) {
    return {fatal: {type: 'engine_error', message: 'Chromium did not start: ' + firstLine(e)}};
  }
  const out = {browser: browser.version(), playwright: pwVersion, results: {}};
  try {
    for (const c of req.checks) out.results[c.id] = await checkOne(browser, c, ws, inWs, rel);
  } finally {
    await browser.close().catch(() => {});
  }
  return out;
}

async function checkOne(browser, c, ws, inWs, rel) {
  const r = {};
  const blocked = [], outside = [], failed = [], jsErrors = [], dialogs = [], popups = [];
  const routed = new Set();
  let context;
  try {
    context = await browser.newContext({viewport: {width: 1280, height: 900}, serviceWorkers: 'block', acceptDownloads: false});
    await context.route('**/*', route => {
      const u = route.request().url();
      routed.add(u);
      if (u.startsWith('file:')) {
        const p = fpath(u);
        if (inWs(p)) return route.continue().catch(() => {});
        // listed relative to the workspace (as the page referenced it), never as a host absolute path
        if (outside.length < LIST) outside.push(short(p ? path.relative(ws, p).split(path.sep).join('/') : u, 200));
        return route.abort('accessdenied').catch(() => {});
      }
      if (u.startsWith('data:') || u.startsWith('blob:')) return route.continue().catch(() => {});
      if (blocked.length < LIST) blocked.push(short(u, 200));
      return route.abort('internetdisconnected').catch(() => {});
    });
    await context.routeWebSocket(/.*/, w => { if (blocked.length < LIST) blocked.push(short(w.url(), 200)); w.close(); }).catch(() => {});
    const unrouted = [];
    context.on('request', q => {
      const u = q.url();
      if (u.startsWith('file:') && !inWs(fpath(u)) && !routed.has(u)) unrouted.push(u);
    });
    context.on('requestfailed', q => {
      const u = q.url();
      if (u.startsWith('file:') && inWs(fpath(u)) && failed.length < LIST) {
        failed.push(rel(fpath(u)));
      }
    });
    const page = await context.newPage();
    context.on('page', p => { if (p !== page) { popups.push(short(p.url(), 200)); p.close().catch(() => {}); } });
    page.on('pageerror', e => { if (jsErrors.length < LIST) jsErrors.push(short(e.message, 300)); });
    page.on('console', m => { if (m.type() === 'error' && jsErrors.length < LIST && !/Failed to load resource/.test(m.text())) jsErrors.push(short('console: ' + m.text(), 300)); });
    page.on('dialog', d => { dialogs.push(short(d.type() + ': ' + d.message(), 200)); d.accept().catch(() => {}); });
    page.setDefaultTimeout(ACTION_TIMEOUT);
    try {
      await page.goto(url.pathToFileURL(c.path).href, {waitUntil: 'load', timeout: NAV_TIMEOUT});
    } catch (e) {
      r.error = {type: /Timeout/i.test(String(e.message)) ? 'timeout' : 'engine_error', message: 'page did not load: ' + firstLine(e)};
    }
    if (!r.error) {
      await page.waitForTimeout(200);
      const steps = [];
      for (const s of c.actions) {
        if (s.wait !== undefined) { await page.waitForTimeout(s.wait); steps.push({wait: s.wait, ok: true}); continue; }
        const loc = page.locator(s.sel);
        const step = {[s.do]: s.sel};
        let n = null;
        try {
          n = await loc.count();
          step.matched = n;
          const el = loc.first();
          if (s.do === 'click') await el.click();
          else if (s.do === 'fill') await el.fill(s.value);
          else if (s.do === 'select') await el.selectOption(s.value);
          else if (s.do === 'check') await el.check();
          else if (s.do === 'uncheck') await el.uncheck();
          else if (s.do === 'press') await el.press(s.key);
          else if (s.do === 'hover') await el.hover();
          step.ok = true;
          steps.push(step);
          await page.waitForLoadState('load', {timeout: NAV_TIMEOUT}).catch(() => {});
          await page.waitForTimeout(150);
        } catch (e) {
          if (n === null) n = await loc.count().catch(() => null);
          const type = classify(e, n);
          step.ok = false;
          steps.push(step);
          r.error = {type, message: `${s.do} ${s.sel}: ` + (type === 'selector_not_found' ? 'no element matches' : firstLine(e))};
          break;   // later steps would act on an unexpected page state
        }
      }
      if (steps.length) r.actions = steps;
      // reads: always done (also after a failed step), so the state the page is in is visible
      const reads = {};
      for (const sel of c.read) {
        try {
          const loc = page.locator(sel);
          const n = await loc.count();
          let vis = 0;
          const values = [];
          for (let i = 0; i < Math.min(n, 50); i++) {
            const el = loc.nth(i);
            if (await el.isVisible()) vis++;
            if (i < MAX_VALUES) {
              values.push(await el.evaluate((e, k) => {
                const t = e.tagName.toLowerCase();
                if (t === 'input' && (e.type === 'checkbox' || e.type === 'radio')) return e.checked;
                if (t === 'select') return e.selectedOptions.length ? e.selectedOptions[0].text.trim() : '';
                if (t === 'input' || t === 'textarea') return e.value;
                const s = (e.innerText !== undefined && e.innerText !== '' ? e.innerText : e.textContent) || '';
                const v = s.replace(/\s+/g, ' ').trim();
                return v.length > k ? v.slice(0, k) + ' [...]' : v;
              }, TEXT_CHARS));
            }
          }
          reads[sel] = {count: n, visible: vis, values};
        } catch (e) {
          const type = classify(e, null) === 'bad_request' ? 'bad_request' : 'engine_error';
          reads[sel] = {error: {type, message: firstLine(e)}};
          if (!r.error) r.error = {type, message: `read ${sel}: ` + firstLine(e)};
        }
      }
      if (c.read.length) r.read = reads;
      try { r.title = await page.title(); } catch (e) { r.title = ''; }
      const u = page.url();
      if (u.startsWith('file:') && fpath(u)) r.url = rel(fpath(u)) + (new URL(u).hash || '');
      else r.url = short(u, 200);
    }
    if (unrouted.some(u => !routed.has(u))) {   // checked at the end: the request event may precede the route handler
      // a file outside the workspace loaded without passing the router: do not report anything read from the page
      delete r.read;
      r.error = {type: 'outside_workspace', message: 'the page loaded files outside the workspace; values withheld'};
    }
  } catch (e) {
    r.error = {type: 'engine_error', message: firstLine(e)};
  } finally {
    if (context) await context.close().catch(() => {});
  }
  r.js_errors = jsErrors;
  r.missing_files = failed;
  r.blocked = blocked;
  if (outside.length) r.outside_blocked = outside;
  if (dialogs.length) r.dialogs = dialogs;
  if (popups.length) r.popups_closed = popups;
  return r;
}

// a late rejection (e.g. an event handler racing a crashed page or closed context) must not kill the batch
process.on('unhandledRejection', () => {});

main().then(o => process.stdout.write(JSON.stringify(o)), e => {
  process.stdout.write(JSON.stringify({fatal: {type: 'engine_error', message: firstLine(e)}}));
});
