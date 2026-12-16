/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

// Team updates for a working worker through the public Pi extension API (team.push_updates).
// The supervisor appends teammates' notes, findings, scored candidates, reports, a new team best and a new
// coordinator summary to the worker's inbox file (sol_pi_swarm/inbox.py). When one of the worker's tool calls
// finishes, this extension appends the items it has not delivered yet to that tool's result, so they reach the
// next model call and stay in the session as part of the result (later calls keep them; the cached prefix is
// unchanged). Items carry increasing sequence numbers, so each is delivered once.
// A steering message (pi.sendMessage) is not used: in print mode it was recorded in the session but not added to
// the running conversation, so the model never saw it.
import {existsSync, readFileSync} from 'node:fs';

export const MAX_CHARS = 5000;

export function readInbox(path, generation) {
  if (!path || !existsSync(path)) return null;
  let inbox;
  try {
    inbox = JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return null;  // the supervisor writes the file atomically; a partial read is retried at the next tool result
  }
  return inbox && inbox.generation === generation && Array.isArray(inbox.items) ? inbox : null;
}

export function compose(items) {
  const lines = [];
  let used = 0;
  for (const item of [...items].reverse()) {  // newest first fills the budget; earlier ones are counted
    const line = `- ${item.text}`;
    if (used + line.length > MAX_CHARS && lines.length) break;
    lines.unshift(line);
    used += line.length;
  }
  const omitted = items.length - lines.length;
  return '[TEAM UPDATES, appended by the harness, not part of the tool output: what teammates and the coordinator '
    + 'reported since your last step. Teammates\' statements are their own, not verified. Use what bears on your task.]\n'
    + (omitted ? `- (${omitted} earlier updates omitted; summary, evidence and findings have them)\n` : '')
    + lines.join('\n');
}

export function teamInbox({path, generation, read = readInbox}) {
  let delivered = 0;
  return async (event) => {
    const inbox = read(path, generation);
    if (!inbox) return undefined;
    const fresh = inbox.items.filter((item) => item.seq > delivered);
    if (!fresh.length) return undefined;
    delivered = fresh[fresh.length - 1].seq;
    const content = Array.isArray(event?.content) ? event.content : [];
    return {content: [...content, {type: 'text', text: '\n\n' + compose(fresh)}]};
  };
}

export default function (pi) {
  const path = process.env.SWARM_INBOX_FILE;
  if (!path) return;
  pi.on('tool_result', teamInbox({path, generation: process.env.SWARM_ACTOR_GENERATION}));
}
