/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

// node --test tests/test_worker_inbox.mjs
// The worker's team-updates extension, tested with a stand-in for Pi's extension API (no Pi needed).
import assert from 'node:assert/strict';
import {mkdtempSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';
import {MAX_CHARS, compose, readInbox, teamInbox} from '../sol_pi_swarm/runtime/pi_extensions/worker-inbox.mjs';

const item = (seq, text = `update ${seq}`) => ({seq, created: seq, text});

test('reads only the inbox of this invocation', () => {
  const dir = mkdtempSync(join(tmpdir(), 'inbox-'));
  const path = join(dir, 'w00.json');
  assert.equal(readInbox(path, 'gen1'), null);
  writeFileSync(path, JSON.stringify({generation: 'gen1', items: [item(1)]}));
  assert.equal(readInbox(path, 'gen1').items.length, 1);
  assert.equal(readInbox(path, 'gen2'), null);
  writeFileSync(path, '{"generation": "gen1"');
  assert.equal(readInbox(path, 'gen1'), null);
});

test('appends each update once to the next tool result', async () => {
  let inbox = null;
  const onToolResult = teamInbox({path: 'x', generation: 'gen1', read: () => inbox});
  const result = {content: [{type: 'text', text: 'ready'}]};
  assert.equal(await onToolResult(result), undefined);
  inbox = {generation: 'gen1', items: [item(1, 'Note from w01: runtime is penalized'), item(2)]};
  const patched = await onToolResult(result);
  assert.equal(patched.content[0].text, 'ready');
  assert.match(patched.content[1].text, /TEAM UPDATES/);
  assert.match(patched.content[1].text, /runtime is penalized/);
  assert.equal(await onToolResult(result), undefined);
  inbox = {generation: 'gen1', items: [item(1), item(2), item(3, 'Team best is now version 4')]};
  const next = await onToolResult(result);
  assert.match(next.content[1].text, /version 4/);
  assert.doesNotMatch(next.content[1].text, /update 1/);
});

test('a long backlog keeps the newest updates and counts the rest', () => {
  const items = Array.from({length: 30}, (_, i) => item(i + 1, `u${i + 1} ` + 'x'.repeat(400)));
  const text = compose(items);
  assert.ok(text.length < MAX_CHARS + 600);
  assert.match(text, /u30 /);
  assert.doesNotMatch(text, /u1 /);
  assert.match(text, /earlier updates omitted/);
});
