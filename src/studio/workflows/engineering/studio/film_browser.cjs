// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Frame source for Studio's procedural video workflow. Only the declared modules
// and timeline are visible to the page. stdout carries a PNG stream on full runs.
const { createHash } = require("node:crypto");
const { createReadStream, readFileSync, writeFileSync } = require("node:fs");
const { dirname, join } = require("node:path");
const { once } = require("node:events");
const { chromium } = require(process.env.PW_MODULE || "playwright");
const browserPath = process.env.CORPUS_CHROMIUM || chromium.executablePath();
const three = dirname(require.resolve("three"));
const modules = new Map([
  ["/scene.mjs", readFileSync("outputs/scene.mjs")],
  ["/three.module.js", readFileSync(join(three, "three.module.js"))],
  ["/three.core.js", readFileSync(join(three, "three.core.js"))],
]);
const [mode, dir, request] = process.argv.slice(2);
const origin = "https://film.invalid";
const shell = `<!doctype html><canvas></canvas>
<script type="importmap">{"imports":{"three":"/three.module.js"}}</script>`;

async function run() {
  if (mode === "identity") {
    const hash = createHash("sha256");
    for (const [name, data] of modules) hash.update(name).update(createHash("sha256").update(data).digest());
    // Launching Chrome on macOS can change ctime without changing the binary.
    // Hash the executable in chunks so metadata changes cannot invalidate a render.
    for await (const chunk of createReadStream(browserPath)) hash.update(chunk);
    console.log(hash.update([browserPath, process.version,
      require.resolve(process.env.PW_MODULE || "playwright")].join("|")).digest("hex"));
    return;
  }
  const spec = JSON.parse(readFileSync("inputs/timeline.json"));
  const frames = mode === "preview" ? JSON.parse(request) : Array.from({ length: spec.frames }, (_, i) => i);
  const browser = await chromium.launch({ executablePath: browserPath, args: ["--enable-unsafe-swiftshader"] });
  try {
    const page = await browser.newPage({ serviceWorkers: "block" });
    const errors = [];
    page.on("pageerror", err => errors.push(err.message));
    page.on("console", msg => { if (msg.type() === "error") errors.push(msg.text()); });
    await page.route("**/*", route => {
      const { origin: host, pathname } = new URL(route.request().url());
      if (host === origin && pathname === "/") return route.fulfill({ contentType: "text/html", body: shell });
      if (host === origin && modules.has(pathname))
        return route.fulfill({ contentType: "text/javascript", body: modules.get(pathname) });
      errors.push("Undeclared page dependency: " + pathname);
      return route.abort();
    });
    await page.goto(origin);
    await page.evaluate(async spec => {
      const canvas = document.querySelector("canvas");
      canvas.width = spec.width;
      canvas.height = spec.height;
      const stage = (await import("/scene.mjs")).default;
      const paint = await stage(canvas, spec);
      window.snapshot = async i => {
        await paint(i / spec.fps, i);
        if (canvas.width !== spec.width || canvas.height !== spec.height) throw Error("Canvas dimensions changed");
        return canvas.toDataURL("image/png").split(",")[1];
      };
    }, spec);
    for (const i of frames) {
      const bytes = Buffer.from(await page.evaluate(i => window.snapshot(i), i), "base64");
      if (errors.length) throw Error(errors.slice(-3).join("\n"));
      if (mode === "preview") writeFileSync(join(dir, i + ".png"), bytes);
      else if (!process.stdout.write(bytes)) await once(process.stdout, "drain");
    }
  } finally {
    await browser.close();
  }
}
run().catch(err => { console.error(err); process.exitCode = 1; });
