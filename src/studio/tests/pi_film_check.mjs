// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Exercise the actual Pi extension and its live stdio schema without a model call.
import assert from "node:assert/strict";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const start = process.cwd();
const ws = mkdtempSync(join(tmpdir(), "studio-film-"));
const tools = new Map(), handlers = {};
try {
  delete process.env.STUDIO_NATIVE_DIR;
  process.chdir(ws);
  mkdirSync("inputs");
  cpSync(fileURLToPath(new URL("../examples/orrery/outputs", import.meta.url)), "outputs", { recursive: true });
  writeFileSync("inputs/timeline.json", JSON.stringify({
    width: 320, height: 180, fps: 24, frames: 24, rate: 44100, cues: [0, .75],
  }));
  (await import("../ext/studio-film.js")).default({
    on(event, cb) { handlers[event] = cb; },
    registerTool(t) { tools.set(t.name, t); },
    getAllTools() { return [...tools.values()]; },
  });
  await handlers.session_start();
  assert.deepEqual([...tools.keys()], ["preview", "deliver"]);
  const call = (name, args = {}) => tools.get(name).execute(name, args);
  const first = await call("deliver");
  assert.equal(first.details.images.length, 1);
  const change = await call("deliver", { gain_db: -6 });
  assert.equal(change.details.images.length, 0);
  assert.match(change.content[0].text, /audio .* -6 dB/);
  const ledger = readFileSync(".studio/workflow/bridge.jsonl", "utf8").trim().split("\n").map(JSON.parse);
  assert(ledger.some(r => r.event === "stack_ready" && r.schema_match));
  assert.equal(ledger.filter(r => r.event === "call_end").length, 2);
  console.log("Pi film: clean render and one-call audio revision OK");
} finally {
  await handlers.session_shutdown?.({reason:"test"});
  process.chdir(start);
  rmSync(ws, { recursive: true, force: true });
}
