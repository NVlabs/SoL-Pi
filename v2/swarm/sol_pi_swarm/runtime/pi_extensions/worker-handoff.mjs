/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

// Worker model handoff through the public Pi extension API (worker.model_handoff).
// The supervisor writes an order file once its judge approves a handoff (or, with upgrade_to, once the
// trajectory shows the worker is stuck); at the next turn end this extension switches the session's model
// in place with pi.setModel, so the next model call continues the same native session (full history, same
// work line). Orders carry a sequence number (1: down to the cheaper model, 2: escalation); each applies once.
import {existsSync, readFileSync} from 'node:fs';

export function readOrder(path, generation) {
  if (!path || !existsSync(path)) return null;
  let order;
  try {
    order = JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return null;  // the supervisor writes the file atomically; a partial read is retried next turn
  }
  return order && order.generation === generation ? order : null;
}

export function modelHandoff(pi, {path, generation, read = readOrder}) {
  let applied = 0;
  return async (_event, ctx) => {
    const order = read(path, generation);
    if (!order) return;
    const seq = order.seq ?? 1;
    if (seq <= applied) return;
    applied = seq;
    const record = (status, extra = {}) => pi.appendEntry('swarm-model-handoff-v1', {
      status, seq, provider: order.provider, model: order.model, thinking: order.thinking ?? null,
      decided_at: order.decided_at ?? null, ...extra,
    });
    if (ctx?.model?.provider === order.provider && ctx?.model?.id === order.model) {
      record('already_active');
      return;
    }
    const model = ctx?.modelRegistry?.find(order.provider, order.model);
    if (!model) {
      record('model_not_found');
      return;
    }
    try {
      if (await pi.setModel(model) === false) {
        record('no_credentials');
        return;
      }
      if (order.thinking) pi.setThinkingLevel(order.thinking);
      record('applied', {from: ctx?.model ? `${ctx.model.provider}/${ctx.model.id}` : null});
    } catch (error) {
      record('failed', {error: String(error?.message ?? error).slice(0, 300)});
    }
  };
}

export default function (pi) {
  const path = process.env.SWARM_MODEL_HANDOFF_FILE;
  if (!path) return;
  pi.on('turn_end', modelHandoff(pi, {path, generation: process.env.SWARM_ACTOR_GENERATION}));
}
