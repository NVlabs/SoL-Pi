// SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: MIT
// A fresh transport per Pi extension. The frozen list must match MCP tools/list
// before forwarding any calls. Images stay native MCP image content.
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { appendFileSync, createWriteStream, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const E = process.env;
const HERE = dirname(fileURLToPath(import.meta.url));
const RELEASE = resolve(HERE, "..");
const VERSION = readFileSync(join(RELEASE, "VERSION"), "utf8").trim();

export function createBridge({ schemaFile, command, workflow = false, profile }) {
  const SCHEMA_FILE = resolve(RELEASE, schemaFile);
  const SERVER_FILE = command ? resolve(command) : join(RELEASE, "bin", "solstudio");
  const root = E.STUDIO_NATIVE_DIR ? join(E.STUDIO_NATIVE_DIR, "studio") : join(process.cwd(), ".studio");
  const EVDIR = workflow ? join(root, "workflow") : root;
  const LEDGER = join(EVDIR, "bridge.jsonl");
  const schemaBytes = readFileSync(SCHEMA_FILE);
  const schema = JSON.parse(schemaBytes.toString("utf8"));
  const sha = (b) => createHash("sha256").update(b).digest("hex");
  const stable = (v) => Array.isArray(v) ? "[" + v.map(stable).join(",") + "]"
    : v && typeof v === "object" ? "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + stable(v[k])).join(",") + "}"
    : JSON.stringify(v);
  const view = (t) => ({ name: t.name, description: t.description ?? null, inputSchema: t.inputSchema });
  const SCHEMA_SHA = sha(stable(schema.tools.map(view)));
  // FastMCP serves docstrings as descriptions, and Python 3.13+ strips their common indentation.
  // Compare without that indentation so one frozen schema matches every supported Python.
  const cleandoc = (s) => {
    if (typeof s !== "string") return s ?? null;
    const lines = s.split("\n");
    const rest = lines.slice(1).filter((l) => l.trim());
    const margin = rest.length ? Math.min(...rest.map((l) => l.length - l.trimStart().length)) : 0;
    return [lines[0].trimStart(), ...lines.slice(1).map((l) => (l.trim() ? l.slice(margin) : ""))].join("\n");
  };
  const contract = (t) => ({ ...view(t), description: cleandoc(t.description) });
  const t0 = Date.now();
  const log = (o) => {
    try {
      mkdirSync(dirname(LEDGER), { recursive: true });
      appendFileSync(LEDGER, JSON.stringify({ utc: new Date().toISOString(), since_load_ms: Date.now() - t0, pid: process.pid, ...o }) + "\n");
    } catch {}
  };

  let stack = null;
  let starts = 0, calls = 0, imagesSeen = 0;

  function startStack() {
    starts += 1;
    const started = Date.now();
    const childEnv = {};
    for (const [k, v] of Object.entries(E)) if (!/KEY|TOKEN|SECRET|PASSW|AUTH|COOKIE/i.test(k)) childEnv[k] = v;
    if (!workflow) childEnv.PYTHONPATH = E.STUDIO_PYDEPS || "";
    childEnv.PYTHONNOUSERSITE = "1";
    childEnv.STUDIO_WORKSPACE = process.cwd();
    childEnv.STUDIO_EVIDENCE_DIR = EVDIR;
    const argv = command ? [SERVER_FILE] : [SERVER_FILE, profile ?? (workflow ? "w17" : "core")];
    mkdirSync(EVDIR, { recursive: true });
    const proc = spawn(argv[0], argv.slice(1), { cwd: process.cwd(), env: childEnv, stdio: ["pipe", "pipe", "pipe"] });
    const errLog = createWriteStream(join(EVDIR, `server-${starts}.stderr.log`), { flags: "a" });
    proc.stderr.on("data", (d) => { if (!errLog.writableEnded) errLog.write(d); });
    const s = { proc, pending: new Map(), nextId: 1, ready: null, dead: false, notifications: 0, exitCode: undefined };
    let buf = "";
    proc.stdout.setEncoding("utf8");
    proc.stdout.on("data", (chunk) => {
      buf += chunk;
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line) continue;
        let m;
        try { m = JSON.parse(line); } catch { log({ event: "stack_stdout_nonjson", text: line.slice(0, 300) }); continue; }
        if (m.id !== undefined && m.method === undefined) {
          const p = s.pending.get(m.id);
          if (p) { s.pending.delete(m.id); m.error ? p.reject(new Error(m.error.message || JSON.stringify(m.error))) : p.resolve(m.result); }
        } else if (m.method && m.id !== undefined) {
          const reply = m.method === "ping" ? { jsonrpc: "2.0", id: m.id, result: {} }
            : { jsonrpc: "2.0", id: m.id, error: { code: -32601, message: "Method not supported by client" } };
          proc.stdin.write(JSON.stringify(reply) + "\n");
          log({ event: "server_request", method: m.method });
        } else if (m.method) {
          s.notifications += 1;
        }
      }
    });
    proc.on("exit", (code, sig) => {
      s.dead = true;
      s.exitCode = code;
      for (const p of s.pending.values()) p.reject(new Error(`SoL-Studio MCP server exited (code ${code}, signal ${sig})`));
      s.pending.clear();
      log({ event: "stack_exit", start_index: starts, server_pid: proc.pid, code, signal: sig, lived_ms: Date.now() - started });
      if (stack === s) stack = null;
      try { errLog.end(); } catch {}
    });
    proc.on("error", (err) => {
      s.dead = true;
      for (const pending of s.pending.values()) pending.reject(err);
      s.pending.clear();
      errLog.end();
      log({ event: "stack_spawn_error", error: String(err) });
    });
    proc.stdin.on("error", (err) => {
      for (const pending of s.pending.values()) pending.reject(err);
      s.pending.clear();
    });
    const rpc = (method, params, signal) => new Promise((resolve_, reject) => {
      if (s.dead) return reject(new Error("SoL-Studio MCP server is not running"));
      const id = s.nextId++;
      s.pending.set(id, { resolve: resolve_, reject });
      proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
      signal?.addEventListener?.("abort", () => {
        if (!s.pending.has(id)) return;
        s.pending.delete(id);
        try { proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/cancelled", params: { requestId: id, reason: "aborted" } }) + "\n"); } catch {}
        reject(new Error("Cancelled"));
      }, { once: true });
    });
    s.rpc = rpc;
    log({ event: "stack_spawn", start_index: starts, server_pid: proc.pid, argv });
    s.ready = (async () => {
      const init = await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "pi-sol-studio", version: VERSION } });
      proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
      const listed = await rpc("tools/list", {});
      const live = listed.tools || [];
      const same = live.length === schema.tools.length && schema.tools.every((f) => {
        const l = live.find((t) => t.name === f.name); return l && stable(contract(l)) === stable(contract(f)); });
      log({ event: "stack_ready", start_index: starts, server_pid: proc.pid, startup_ms: Date.now() - started, server: init.serverInfo,
        protocol: init.protocolVersion, live_tools: live.map((t) => t.name), schema_match: same, schema_sha256: SCHEMA_SHA,
        instructions_sha256: init.instructions ? sha(init.instructions) : null, instructions_injected: false });
      if (!same) throw new Error("live MCP tools/list differs from " + SCHEMA_FILE);
    })();
    stack = s;
    return s;
  }

  async function stopStack(reason) {
    const s = stack;
    stack = null;
    if (!s || s.dead) { log({ event: "stack_teardown", reason, running: false }); return; }
    const exited = new Promise((r) => { if (s.dead) r(); else s.proc.once("exit", () => r()); });
    const wait = (ms) => new Promise((r) => { const t = setTimeout(r, ms); t.unref?.(); });
    log({ event: "stack_teardown", reason, running: true, start_index: starts, server_pid: s.proc.pid });
    let step = "stdin_closed";
    try { s.proc.stdin.end(); } catch {}
    await Promise.race([exited, wait(5000)]);
    if (!s.dead) { step = "sigterm"; try { s.proc.kill("SIGTERM"); } catch {} await Promise.race([exited, wait(3000)]); }
    if (!s.dead) { step = "sigkill"; try { s.proc.kill("SIGKILL"); } catch {} await Promise.race([exited, wait(2000)]); }
    for (const h of [s.proc.stdin, s.proc.stdout, s.proc.stderr]) { try { h?.destroy?.(); } catch {} }
    try { s.proc.unref(); } catch {}
    log({ event: "stack_teardown_done", reason, server_pid: s.proc.pid, exited: s.dead, exit_code: s.exitCode ?? null, final_step: step });
  }

  process.on("exit", () => { try { if (stack && !stack.dead) stack.proc.kill("SIGKILL"); } catch {} });

  async function getStack() {
    const s = stack && !stack.dead ? stack : startStack();
    try { await s.ready; } catch (e) { try { s.proc.kill("SIGKILL"); } catch {} if (stack === s) stack = null; throw e; }
    return s;
  }

  function convert(block) {
    if (block?.type === "text") return { type: "text", text: block.text };
    if (block?.type === "image") return { type: "image", data: block.data, mimeType: block.mimeType };
    return { type: "text", text: JSON.stringify(block) };
  }

  function register(pi) {
    log({ event: "extension_loaded", version: VERSION, release: RELEASE, schema_file: SCHEMA_FILE, server_file: SERVER_FILE,
      schema_file_sha256: sha(schemaBytes), tools: schema.tools.map((t) => t.name), schema_sha256: SCHEMA_SHA, cwd: process.cwd() });
    pi.on("session_start", async () => {
      try {
        const all = typeof pi.getAllTools === "function" ? pi.getAllTools() : null;
        if (Array.isArray(all)) log({ event: "tool_inventory", tools: all.map((t) => ({ name: t.name,
          description_sha256: sha(String(t.description ?? "")), parameters_sha256: t.parameters ? sha(stable(t.parameters)) : null })) });
      } catch (e) { log({ event: "tool_inventory_error", error: String(e).slice(0, 300) }); }
    });
    pi.on("session_shutdown", async (event) => {
      try { await stopStack("session_shutdown:" + String(event?.reason ?? "")); }
      catch (e) { log({ event: "stack_teardown_error", error: String(e).slice(0, 300) }); }
    });
    for (const tool of schema.tools) {
      pi.registerTool({
        name: tool.name,
        label: tool.name,
        description: tool.description,
        parameters: tool.inputSchema,
        async execute(toolCallId, params, signal) {
          const n = ++calls;
          const began = Date.now();
          log({ event: "call_start", n, tool: tool.name, id: toolCallId, args: params });
          let s;
          try {
            s = await getStack();
          } catch (e) {
            log({ event: "call_error", n, tool: tool.name, id: toolCallId, phase: "startup", error: String(e?.message || e).slice(0, 1000), elapsed_ms: Date.now() - began });
            throw e;
          }
          const ready = Date.now();
          let result;
          try {
            result = await s.rpc("tools/call", { name: tool.name, arguments: params ?? {} }, signal);
          } catch (e) {
            log({ event: "call_error", n, tool: tool.name, id: toolCallId, phase: "call", error: String(e?.message || e).slice(0, 1000), elapsed_ms: Date.now() - began });
            throw e;
          }
          const content = (result?.content || []).map(convert);
          const text = content.filter((b) => b.type === "text").map((b) => b.text).join("\n");
          const images = [];
          content.forEach((b, i) => {
            if (b.type !== "image") return;
            const bytes = Buffer.from(b.data, "base64");
            const rec = { index: i, mimeType: b.mimeType, bytes: bytes.length, sha256: sha(bytes) };
            const dir = join(EVDIR, "images");
            mkdirSync(dir, { recursive: true });
            rec.file = join(dir, `${String(n).padStart(4, "0")}-${tool.name}-${i}.png`);
            try { writeFileSync(rec.file, bytes); } catch {}
            images.push(rec);
          });
          imagesSeen += images.length;
          log({ event: "call_end", n, tool: tool.name, id: toolCallId, is_error: !!result?.isError, server_pid: s.proc.pid,
            block_types: content.map((b) => b.type), images, text_head: text.slice(0, 2000), text_sha256: sha(text),
            wait_stack_ms: ready - began, elapsed_ms: Date.now() - began, images_total: imagesSeen });
          if (result?.isError) throw new Error(text || "Tool error");
          return { content, details: { mcp_tool: tool.name, call: n, images } };
        },
      });
    }
  }
  return register;
}
