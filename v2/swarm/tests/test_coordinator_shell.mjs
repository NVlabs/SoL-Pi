/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

// node --test tests/test_coordinator_shell.mjs
// The coordinator's bounded shell, tested with a stand-in for Pi's bash tool (no Pi needed).
import assert from 'node:assert/strict';
import test from 'node:test';
import {coordinatorShell} from '../sol_pi_swarm/runtime/pi_extensions/coordinator-shell.mjs';

function fakeBash() {
  const calls = [];
  return {
    calls,
    tool: {
      name: 'bash',
      description: 'Run a shell command.',
      async execute(id, args) {
        calls.push(args);
        if (args.command === 'fail') return {isError: true, content: [{type: 'text', text: 'exit 1'}]};
        return {content: [{type: 'text', text: `ran ${args.command}`}]};
      },
    },
  };
}

test('blocks shell sleeps and filtered controller output without running them', async () => {
  const {tool, calls} = fakeBash();
  const receipts = [];
  const shell = coordinatorShell(tool, 60, r => receipts.push(r), 660);
  let result = await shell.execute('a', {command: 'sleep 900'});
  assert.equal(result.details.reason, 'blocking_sleep');
  result = await shell.execute('b', {command: 'python3 /run/harness/coordinator_cli.py observe | head -30'});
  assert.equal(result.details.reason, 'filtered_controller_output');
  assert.equal(calls.length, 0);
  assert.deepEqual(receipts.map(r => r.reason), ['blocking_sleep', 'filtered_controller_output']);
});

test('bounds every command; only a standalone observe gets the long limit', async () => {
  const {tool, calls} = fakeBash();
  const shell = coordinatorShell(tool, 60, () => {}, 660);
  await shell.execute('a', {command: 'make test', timeout: 900});
  await shell.execute('b', {command: 'python3 /run/harness/coordinator_cli.py observe --json \'{"wait_seconds":600}\''});
  await shell.execute('c', {command: 'cd /run && python3 /run/harness/coordinator_cli.py observe --json \'{"wait_seconds":600,"watch":[4242,"/tmp/fit/out.json"]}\''});
  await shell.execute('d', {command: 'python3 /run/harness/coordinator_cli.py dispatch --file t.json; ls'});
  assert.deepEqual(calls.map(c => c.timeout), [60, 660, 660, 60]);
});

test('blocks observe chained with other commands and points to watch', async () => {
  const {tool, calls} = fakeBash();
  const receipts = [];
  const shell = coordinatorShell(tool, 60, r => receipts.push(r), 660);
  for (const command of [
    'cd /run && python3 /run/harness/coordinator_cli.py observe; ls',
    'python3 /run/harness/coordinator_cli.py observe --json \'{"wait_seconds":50}\'; cat /tmp/bd/*.log',
    'tail -5 /tmp/fit.log && python3 /run/harness/coordinator_cli.py observe --json \'{"wait_seconds":600}\'',
    'python3 /run/harness/coordinator_cli.py observe\ncat /tmp/fit.log',
  ]) {
    const result = await shell.execute('a', {command});
    assert.equal(result.details.reason, 'compound_observe', command);
    assert.match(result.content[0].text, /"watch":\[/);
  }
  assert.equal(calls.length, 0);
  assert.deepEqual(receipts.map(r => r.reason), Array(4).fill('compound_observe'));
});

test('without the long wait a compound observe is only bounded', async () => {
  const {tool, calls} = fakeBash();
  const shell = coordinatorShell(tool, 60, () => {}, 0);
  await shell.execute('a', {command: 'python3 /run/harness/coordinator_cli.py observe; ls'});
  assert.deepEqual(calls.map(c => c.timeout), [60]);
});

test('adds recovery guidance to a failed command', async () => {
  const {tool} = fakeBash();
  const shell = coordinatorShell(tool, 60, () => {}, 0);
  const result = await shell.execute('a', {command: 'fail'});
  assert.equal(result.isError, true);
  assert.match(result.content.at(-1).text, /bounded to 60 seconds/);
  const long = await coordinatorShell(tool, 60, () => {}, 660).execute('b', {command: 'fail'});
  assert.match(long.content.at(-1).text, /process ID or result file to observe as watch/);
});
