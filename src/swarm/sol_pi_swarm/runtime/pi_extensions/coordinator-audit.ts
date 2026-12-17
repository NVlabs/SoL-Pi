/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

// Coordinator request evidence and bounded shell via the public Pi extension API.
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { createBashTool } from "@earendil-works/pi-coding-agent";
import { coordinatorShell } from "./coordinator-shell.mjs";

export default function (pi: any) {
  const observeLimit = Number(process.env.SWARM_COORDINATOR_OBSERVE_LIMIT ?? 0) || 0;
  pi.registerTool(coordinatorShell(createBashTool(process.cwd()), 60, (data: any) =>
    pi.appendEntry("swarm-coordinator-shell-v1", data), observeLimit));
  pi.on("before_provider_request", (event: any) => {
    const payload = event.payload as any;
    const policy = readFileSync(`${process.env.SWARM_ROOT}/control/coordinator-policy.md`, "utf8");
    // Messages API carries the system prompt in `system`; the Responses API (single Luna agent)
    // carries it as a developer/system item in `input`.
    const text = (value: any) => typeof value === "string" ? value :
      (value ?? []).map((block: any) => block.text ?? "").join("\n");
    const system = payload.system !== undefined ? text(payload.system) :
      (payload.input ?? []).filter((item: any) => item.role === "developer" || item.role === "system")
        .map((item: any) => text(item.content)).join("\n");
    pi.appendEntry("swarm-coordinator-request-v1", {
      model: payload.model,
      thinking: payload.thinking?.type,
      effort: payload.output_config?.effort ?? payload.reasoning?.effort,
      policy_sha256: system.includes(policy) ? createHash("sha256").update(policy).digest("hex") : null,
    });
  });
}
