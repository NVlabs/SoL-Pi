// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// Check representative calls against schema/studio_tools.json using Pi's argument validator.
// Run node tests/pi_validation_check.mjs [out.json]. Set PI_CLI to use a specific Pi installation.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const REL = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const schema = JSON.parse(readFileSync(join(REL, "schema", "studio_tools.json"), "utf8"));
const cli = process.env.PI_CLI;
const piAi = cli ? resolve(dirname(cli), "../../../pi-ai")
  : resolve(dirname(fileURLToPath(import.meta.resolve("@earendil-works/pi-ai"))), "..");
const { validateToolArguments } = await import(pathToFileURL(join(piAi, "dist/utils/validation.js")).href);
const piAiVersion = JSON.parse(readFileSync(join(piAi, "package.json"), "utf8")).version;
const tool = (n) => { const t = schema.tools.find((x) => x.name === n); return { name: t.name, description: t.description, parameters: t.inputSchema }; };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const cases = [
  ["blender_code_only", "blender", { code: "print(1)" }, (r) => r.ok && same(r.out, { code: "print(1)" })],
  ["blender_full_look", "blender", { code: "", file: "work/a.blend", look: { times: [0, 1.5], camera: "Cam", size: [854, 480] } },
    (r) => r.ok && same(r.out.look, { times: [0, 1.5], camera: "Cam", size: [854, 480] })],
  ["blender_nulls_stay_null", "blender", { code: "x=1", file: null, look: null }, (r) => r.ok && r.out.file === null && r.out.look === null],
  ["blender_camera_path", "blender", { look: { times: [0], camera: "outputs/camera_path.json" } }, (r) => r.ok && r.out.look.camera === "outputs/camera_path.json"],
  ["blender_look_missing_times_rejected", "blender", { look: { camera: "Cam" } }, (r) => !r.ok],
  ["blender_look_extra_key_rejected", "blender", { look: { times: [0], view: "front" } }, (r) => !r.ok],
  ["web_look_true", "web", { path: "outputs/index.html", look: true }, (r) => r.ok && r.out.look === true],
  ["web_look_false", "web", { path: "outputs/index.html", look: false }, (r) => r.ok && r.out.look === false],
  ["web_look_times", "web", { path: "outputs", look: { times: [0, 2, 4] } }, (r) => r.ok && same(r.out.look, { times: [0, 2, 4] })],
  ["web_look_times_camera_crop", "web", { path: "outputs/index.html", look: { times: [1], camera: "main", crop: [0, 0, 100, 50] }, size: [960, 540] },
    (r) => r.ok && same(r.out.look.crop, [0, 0, 100, 50]) && same(r.out.size, [960, 540])],
  ["web_size_null", "web", { path: "outputs/index.html", size: null, wait_for: null, js: null }, (r) => r.ok && r.out.size === null],
  ["web_missing_path_rejected", "web", { look: true }, (r) => !r.ok],
  ["mujoco_world_look", "mujoco", { model: "outputs/world.py", code: null, look: { times: [0, 0.5], camera: "free", size: [640, 360] } },
    (r) => r.ok && same(r.out.look, { times: [0, 0.5], camera: "free", size: [640, 360] }) && r.out.code === null],
  ["mujoco_t_zero_stays_zero", "mujoco", { look: { times: [0] } }, (r) => r.ok && r.out.look.times[0] === 0],
  ["mujoco_code_only", "mujoco", { code: "print(model.nbody)" }, (r) => r.ok && r.out.code === "print(model.nbody)"],
];
const results = [];
for (const [label, name, args, expect] of cases) {
  let r;
  try { r = { ok: true, out: validateToolArguments(tool(name), { name, arguments: structuredClone(args) }) }; }
  catch (e) { r = { ok: false, error: String(e.message).split("\n\nReceived")[0].slice(0, 600) }; }
  results.push({ label, tool: name, args, pi_validation_ok: r.ok, reaches_server_as: r.ok ? r.out : null, error: r.error ?? null, expectation_met: !!expect(r) });
}
const report = { pi_cli: cli, pi_ai_dir: piAi, pi_ai_version: piAiVersion, all_expectations_met: results.every((x) => x.expectation_met), results };
if (process.argv[2]) writeFileSync(process.argv[2], JSON.stringify(report, null, 1));
console.log(JSON.stringify({ pi_ai_version: piAiVersion, checks: results.length, all_expectations_met: report.all_expectations_met,
  failed: results.filter((x) => !x.expectation_met).map((x) => [x.label, x.error, x.reaches_server_as]) }));
process.exit(report.all_expectations_met ? 0 : 1);
