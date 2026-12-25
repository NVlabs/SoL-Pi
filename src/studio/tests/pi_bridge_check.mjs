// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Exercise both real Pi entrypoints under a lightweight registration host, without a model.
import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const start = process.cwd();
const ws = mkdtempSync(join(tmpdir(), "studio-pi-"));
process.chdir(ws);
for (const dir of ["inputs", "outputs"]) mkdirSync(dir);
for (const key of ["STUDIO_NATIVE_DIR", "STUDIO_SCHEMA", "STUDIO_SERVER_CMD"]) delete process.env[key];
const tools = new Map();
const handlers = { session_start: [], session_shutdown: [] };
const host = {
  on(event, cb) { handlers[event].push(cb); },
  registerTool(tool) {
    assert(!tools.has(tool.name));
    tools.set(tool.name, tool);
  },
  getAllTools: () => [...tools.values()],
};
const call = (name, args) => tools.get(name).execute(name, args);
const web = () => call("web", { path: "outputs/index.html", js: "window.value", size: [320, 180] });
try {
  for (const path of ["../ext/studio-mcp-tools.js", "../ext/studio-tools.js"]) {
    (await import(path)).default(host);
  }
  for (const cb of handlers.session_start) await cb();
  assert.deepEqual([...tools.keys()].sort(), ["blender", "chain_start", "look", "mujoco", "page", "svg", "web"]);
  writeFileSync("outputs/index.html", '<body><script src="../inputs/data.js"></script><script>document.body.append(value)</script>');
  writeFileSync("inputs/data.js", "window.value=101");
  const first = await web();
  writeFileSync("inputs/data.js", "window.value=202");
  const second = await web();
  assert.equal(JSON.parse(first.content[0].text).js_result, 101);
  assert.equal(JSON.parse(second.content[0].text).js_result, 202);
  assert.notEqual(first.details.images[0].sha256, second.details.images[0].sha256);
  writeFileSync("outputs/example.typ", "Revision 202");
  const preview = await call("chain_start", {});
  assert(preview.content.some(x => x.type === "image"));
  writeFileSync("outputs/example.typ", "#wrong-function()");
  await assert.rejects(call("look", {}), /STALE/);
  await assert.rejects(call("page", { n: 1 }), /STALE/);
  writeFileSync("outputs/example.typ", "Revision 404");
  const fixed = await call("page", { n: 1 });
  assert(fixed.content.some(x => x.type === "text" && x.text.includes("404")));
  for (const dir of [".studio", ".studio/workflow"]) {
    const ledger = join(dir, "bridge.jsonl");
    assert(existsSync(ledger));
    const rows = readFileSync(ledger, "utf8").trim().split("\n").map(line => JSON.parse(line));
    assert(rows.some(row => row.event === "stack_ready" && row.schema_match));
  }
  console.log("Pi bridges: 7 tools, 2 live schemas, dependency refresh, stale preview rejection, recovery OK");
} finally {
  await Promise.all(handlers.session_shutdown.map(cb => cb({ reason: "test" })));
  process.chdir(start);
  rmSync(ws, { recursive: true, force: true });
}
