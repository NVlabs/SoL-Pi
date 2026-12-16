/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

// node --test tests/test_worker_handoff.mjs
// The worker's model-handoff extension, tested with a stand-in for Pi's extension API (no Pi needed).
import assert from 'node:assert/strict';
import {mkdtempSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';
import {modelHandoff, readOrder} from '../sol_pi_swarm/runtime/pi_extensions/worker-handoff.mjs';

const ORDER = {generation: 'gen1', provider: 'openai-responses', model: 'gpt-6-luna', thinking: 'xhigh', decided_at: 't'};
const SOL = {provider: 'openai-responses', id: 'gpt-6.1-sol'};
const LUNA = {provider: 'openai-responses', id: 'gpt-6-luna'};

function fakePi({setModel = async () => true} = {}) {
  const pi = {entries: [], models: [], thinking: [],
    appendEntry: (type, data) => pi.entries.push({type, data}),
    setModel: async model => { pi.models.push(model); return setModel(model); },
    setThinkingLevel: level => pi.thinking.push(level)};
  return pi;
}

const ctx = (model = SOL) => ({model, modelRegistry: {find: (provider, id) => (provider === LUNA.provider && id === LUNA.id ? LUNA : undefined)}});

test('reads only an order for this invocation', () => {
  const dir = mkdtempSync(join(tmpdir(), 'handoff-'));
  const path = join(dir, 'w00.json');
  assert.equal(readOrder(path, 'gen1'), null);
  writeFileSync(path, JSON.stringify(ORDER));
  assert.deepEqual(readOrder(path, 'gen1'), ORDER);
  assert.equal(readOrder(path, 'gen2'), null);
  writeFileSync(path, '{"generation": "gen1"');
  assert.equal(readOrder(path, 'gen1'), null);
});

test('does nothing until an order arrives, then switches once', async () => {
  const pi = fakePi();
  let order = null;
  const onTurnEnd = modelHandoff(pi, {path: 'x', generation: 'gen1', read: () => order});
  await onTurnEnd({}, ctx());
  assert.deepEqual(pi.models, []);
  order = ORDER;
  await onTurnEnd({}, ctx());
  await onTurnEnd({}, ctx(LUNA));
  assert.deepEqual(pi.models, [LUNA]);
  assert.deepEqual(pi.thinking, ['xhigh']);
  assert.equal(pi.entries.length, 1);
  assert.equal(pi.entries[0].type, 'swarm-model-handoff-v1');
  assert.equal(pi.entries[0].data.status, 'applied');
  assert.equal(pi.entries[0].data.from, `${SOL.provider}/${SOL.id}`);
});

test('records why a switch did not happen', async () => {
  for (const [setModel, model, registryModel, status] of [
    [async () => true, LUNA, LUNA, 'already_active'],
    [async () => false, SOL, LUNA, 'no_credentials'],
    [async () => { throw new Error('No API key'); }, SOL, LUNA, 'failed'],
    [async () => true, SOL, undefined, 'model_not_found'],
  ]) {
    const pi = fakePi({setModel});
    const context = {model, modelRegistry: {find: () => registryModel}};
    await modelHandoff(pi, {path: 'x', generation: 'gen1', read: () => ORDER})({}, context);
    assert.equal(pi.entries[0].data.status, status);
    assert.deepEqual(pi.thinking, []);
  }
});

test('applies a later escalation order after the first switch, each once', async () => {
  const pi = fakePi();
  let order = ORDER;
  const registry = {find: (provider, id) => ({[SOL.id]: SOL, [LUNA.id]: LUNA})[id]};
  const onTurnEnd = modelHandoff(pi, {path: 'x', generation: 'gen1', read: () => order});
  await onTurnEnd({}, {model: SOL, modelRegistry: registry});
  order = {...ORDER, seq: 2, model: SOL.id, thinking: 'xhigh'};
  await onTurnEnd({}, {model: LUNA, modelRegistry: registry});
  await onTurnEnd({}, {model: SOL, modelRegistry: registry});
  assert.deepEqual(pi.models, [LUNA, SOL]);
  assert.deepEqual(pi.entries.map(e => [e.data.seq, e.data.status]), [[1, 'applied'], [2, 'applied']]);
});
