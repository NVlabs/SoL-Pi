# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Coordinator tools: tool sets and dispatch fields per mode, the Adapter over a Run, long-wait observe,
merge/lines tools, accept/promote through the supervisor's version service, and the coordinator shell bound."""
import io
import json
import os
import shutil
import subprocess
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers
from sol_pi_swarm import coordinator_tools, setup
from sol_pi_swarm.coordinator_tools import Adapter, schema_for, tools_for
from sol_pi_swarm.lines import TRUNK
from sol_pi_swarm.run import Run
from sol_pi_swarm.supervisor import Supervisor

COORDINATOR_ENV = {'SWARM_ROLE': 'coordinator', 'SWARM_WORKER': 'main'}


def names(config):
    return [t['name'] for t in tools_for(config)]


class ToolSets(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name)

    def config(self, project_cfg=None):
        return helpers.resolve(self.project, project_cfg)

    def test_tool_lists_per_mode(self):
        plain = self.config()
        scored = self.config({'evaluation': {'command': 'true'}})
        single = self.config({'team': {'mode': 'single'}, 'features': {'single_mode': True}})
        single_scored = self.config({'team': {'mode': 'single'}, 'features': {'single_mode': True}, 'evaluation': {'command': 'true'}})
        self.assertEqual(names(plain), ['team', 'observe', 'dispatch', 'resolve', 'cancel', 'inspect', 'publish', 'accept', 'merge', 'lines', 'close_line'])
        self.assertEqual(names(scored), ['team', 'observe', 'dispatch', 'resolve', 'cancel', 'inspect', 'publish', 'promote', 'source', 'merge', 'lines', 'close_line'])
        self.assertEqual(names(single), ['observe', 'publish', 'accept'])
        self.assertEqual(names(single_scored), ['observe', 'publish', 'promote', 'source'])

    def test_dispatch_schema_per_mode(self):
        def fields(project_cfg=None):
            return set(schema_for(self.config(project_cfg), 'dispatch')['properties']['tasks']['items']['properties'])
        base = {'worker', 'goal', 'seconds', 'line', 'source_line'}
        self.assertEqual(fields(), base)
        self.assertEqual(fields({'evaluation': {'command': 'true'}}), base | {'baseline'})
        tuples = {'team': {'task_models': ['luna']}, 'features': {'task_models': True}}
        self.assertEqual(fields(tuples), base | {'context', 'tools', 'model'})
        schema = schema_for(self.config(tuples), 'dispatch')['properties']['tasks']['items']['properties']
        self.assertEqual(schema['model']['enum'], ['sol', 'luna'])
        # The shared tool definition is never mutated by a per-run schema.
        self.assertNotIn('baseline', coordinator_tools.DISPATCH['inputSchema']['properties']['tasks']['items']['properties'])
        with self.assertRaisesRegex(ValueError, 'not available'):
            schema_for(self.config(), 'promote')
        with self.assertRaisesRegex(ValueError, 'not available'):
            schema_for(self.config({'team': {'mode': 'single'}, 'features': {'single_mode': True}}), 'dispatch')

    def test_schemas_are_closed_objects(self):
        for tool in tools_for(self.config({'evaluation': {'command': 'true'}})):
            self.assertFalse(tool['inputSchema']['additionalProperties'], tool['name'])
            self.assertTrue(set(tool['inputSchema']['required']) <= set(tool['inputSchema']['properties']), tool['name'])


class AdapterCase(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 3}, 'task': {'time_limit': 2000}}

    def setUp(self):
        super().setUp()
        self.run = Run(self.root)
        self.adapter = Adapter(self.run)

    def call(self, name, args):
        return self.adapter.call(name, args)


class Dispatch(AdapterCase):
    def test_team_and_dispatch_with_receipts(self):
        result = self.call('team', {'action': 'create_worker', 'request_id': 'adapter-test'})
        self.assertTrue(result['ok'])
        worker = result['result']['worker']
        self.assertEqual(self.call('team', {'action': 'create_worker', 'request_id': 'adapter-test'})['result']['worker'], worker)
        dispatched = self.call('dispatch', {'tasks': [{'worker': worker, 'goal': 'Short check', 'seconds': 5}]})
        self.assertTrue(dispatched['ok'])
        self.assertEqual(dispatched['result']['failed'], 0)
        self.assertEqual(dispatched['result']['entries'][0]['value']['seconds'], 5)
        unbounded = self.call('dispatch', {'tasks': [{'worker': worker, 'goal': 'Work within the run budget'}]})
        self.assertEqual(unbounded['result']['entries'][0]['value']['seconds'], self.config['duration_seconds'])
        self.assertIsNone(unbounded['result']['entries'][0]['value']['baseline'])
        self.assertIn('counts', unbounded['feedback'])

    def test_each_entry_fails_independently(self):
        w = self.worker()
        result = self.call('dispatch', {'tasks': [
            {'worker': w, 'goal': 'ok'},
            {'worker': w, 'goal': 'scored', 'baseline': 'a' * 64},          # no scorer: unknown field
            {'worker': 'w77', 'goal': 'unknown worker'},
            {'worker': w, 'goal': 'tuple', 'model': 'luna'},                 # task models disabled
            'not an object']})
        self.assertTrue(result['ok'])
        self.assertEqual(result['result']['failed'], 4)
        errors = [e.get('error', '') for e in result['result']['entries']]
        self.assertIn('Unknown dispatch field', errors[1])
        self.assertIn('Unknown dispatch field', errors[3])
        self.assertEqual(self.call('dispatch', {'tasks': []})['ok'], False)
        self.assertEqual(self.call('dispatch', {'tasks': [{'worker': w, 'goal': 'g'}] * 41})['ok'], False)

    def test_dispatch_rejects_invalid_line_names_and_accepts_underscores(self):
        a, b = self.workers(2)
        bad = self.call('dispatch', {'tasks': [{'worker': a, 'goal': 'g', 'line': 'new:Bad Name'}]})
        good = self.call('dispatch', {'tasks': [{'worker': b, 'goal': 'g', 'line': 'new:merge_search', 'source_line': 'trunk'}]})
        self.assertEqual(bad['result']['failed'], 1)
        self.assertIn('Line names', bad['result']['entries'][0]['error'])
        self.assertEqual(good['result']['failed'], 0, good)
        value = good['result']['entries'][0]['value']
        self.assertEqual((value['line'], value['source_line']), ('new:merge_search', 'trunk'))

    def test_resolve_cancel_inspect_and_publish(self):
        w = self.worker()
        task = self.call('dispatch', {'tasks': [{'worker': w, 'goal': 'g', 'seconds': 60}]})['result']['entries'][0]['value']
        self.start(w, 'g')
        self.slots.report(w, task['id'], 'g', 'blocked', 'Needs a decision')
        self.assertEqual(self.call('observe', {})['feedback']['counts']['pending_decisions'], 1)
        resolved = self.call('resolve', {'decisions': [{'task': task['id'], 'decision': 'defer', 'note': 'Revisit after t9'}]})
        self.assertEqual(resolved['result']['failed'], 0)
        self.assertEqual(resolved['feedback']['counts']['pending_decisions'], 0)
        bad = self.call('resolve', {'decisions': [{'task': task['id'], 'decision': 'maybe', 'note': 'x'}, {'task': task['id'], 'decision': 'accept', 'note': 'x', 'extra': 1}]})
        self.assertEqual(bad['result']['failed'], 2)
        self.assertEqual(self.call('inspect', {'task': task['id']})['result']['result']['review']['decision'], 'defer')
        self.team.acknowledge_exit(w, 'g')
        second = self.call('dispatch', {'tasks': [{'worker': w, 'goal': 'g2'}]})['result']['entries'][0]['value']
        self.assertEqual(self.call('cancel', {'task': second['id'], 'reason': 'Changed plan'})['result']['state'], 'cancelled')
        self.assertTrue(self.call('publish', {'summary': 'Direction: tiling; avoid 2-CTA'})['result']['published'])
        self.assertEqual(json.loads((self.root / 'control/global-summary.json').read_text())['summary'], 'Direction: tiling; avoid 2-CTA')

    def test_mutations_stop_at_the_deadline_but_observe_still_works(self):
        helpers.write_state(self.root, duration=-1)
        self.assertFalse(self.call('team', {'action': 'create_worker', 'request_id': 'after-deadline'})['ok'])
        self.assertFalse(self.call('publish', {'summary': 'late'})['ok'])
        self.assertTrue(self.call('observe', {})['ok'])
        self.assertTrue(self.call('inspect', {'query': ''})['ok'])


class ScoredDispatch(AdapterCase):
    PROJECT = {'team': {'max_workers': 3}, 'evaluation': {'command': 'true'}}

    def test_baseline_defaults_to_the_current_best_candidate(self):
        base = helpers.fake_baseline(self.root)
        w = self.worker()
        value = self.call('dispatch', {'tasks': [{'worker': w, 'goal': 'g'}]})['result']['entries'][0]['value']
        self.assertEqual(value['baseline'], base)
        other = helpers.fake_candidate(self.root, 'main', 5)
        value = self.call('dispatch', {'tasks': [{'worker': w, 'goal': 'g2', 'baseline': other}]})['result']['entries'][0]['value']
        self.assertEqual(value['baseline'], other)
        failed = self.call('dispatch', {'tasks': [{'worker': w, 'goal': 'g3', 'baseline': 'f' * 64}]})
        self.assertIn('no run-local evaluation', failed['result']['entries'][0]['error'])
        self.assertEqual(self.call('source', {'candidate': other})['result']['id'], other)


class LongWait(AdapterCase):
    def test_wait_bounds(self):
        self.assertFalse(self.call('observe', {'wait_seconds': coordinator_tools.LONG_WAIT_MAX + 1})['ok'])
        self.assertFalse(self.call('observe', {'wait_seconds': -1})['ok'])
        self.assertFalse(self.call('observe', {'wait_seconds': 1.5})['ok'])
        self.assertTrue(self.call('observe', {'wait_seconds': 0})['ok'])

    def test_long_wait_returns_when_a_report_arrives(self):
        worker = self.worker()
        task = self.assign(worker, 'Short check', 60)
        self.start(worker, 'g1')
        timer = threading.Timer(1.0, lambda: self.slots.report(worker, task['id'], 'g1', 'negative', 'No effect; neutral fixture'))
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        with patch.object(coordinator_tools, 'HEARTBEAT_SECONDS', 0.2), patch('sys.stdout', new_callable=io.StringIO) as out:
            result = self.call('observe', {'wait_seconds': 30})
        self.assertTrue(result['ok'])
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(len(result['feedback']['notifications']), 1)
        self.assertIn('observe: waiting', out.getvalue())   # heartbeat keeps the coordinator stream alive

    def test_long_wait_ignores_already_idle_workers_but_wakes_on_newly_idle_ones(self):
        parked = self.worker()
        worker = self.worker()
        task = self.assign(worker, 'Busy', 60)
        self.start(worker, 'g1')
        self.assertEqual(self.adapter.idle_workers(), {parked})
        started = time.monotonic()
        result = self.call('observe', {'wait_seconds': 2})
        self.assertGreaterEqual(time.monotonic() - started, 1.5)      # standing idle capacity does not end the wait
        self.assertTrue(result['ok'])
        # The busy worker's task is cancelled: it becomes newly idle and ends the next wait early.
        timer = threading.Timer(0.5, lambda: self.slots.cancel('main', task['id'], 'test'))
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        self.call('observe', {'wait_seconds': 20})
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(self.adapter.idle_workers(), {parked, worker})

    def test_pending_decision_returns_at_once(self):
        worker = self.worker()
        task = self.assign(worker, 'Busy', 60)
        self.start(worker, 'g1')
        self.slots.report(worker, task['id'], 'g1', 'blocked', 'Need input')
        self.call('observe', {})                                       # deliver the notification
        started = time.monotonic()
        result = self.call('observe', {'wait_seconds': 20})
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(len(result['feedback']['decisions']), 1)

    def test_wait_ends_at_the_deadline(self):
        helpers.write_state(self.root, duration=1)
        started = time.monotonic()
        self.assertTrue(self.call('observe', {'wait_seconds': 30})['ok'])
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.call('observe', {'wait_seconds': 30})['result']['woke_by'], 'run_ended')


class WatchOwnJobs(AdapterCase):
    """observe's watch: the coordinator's own background jobs end the wait like a report does."""

    def test_watch_validation(self):
        for bad in ([0], [1], [True], [''], [1.5], [{'pid': 3}], list(range(2, 2 + coordinator_tools.WATCH_MAX + 1))):
            self.assertFalse(self.call('observe', {'wait_seconds': 0, 'watch': bad})['ok'], bad)
        self.assertTrue(self.call('observe', {'wait_seconds': 0, 'watch': [os.getpid(), str(self.root / 'none')]})['ok'])

    def test_wakes_when_a_watched_process_exits(self):
        job = subprocess.Popen(['python3', '-c', 'import time; time.sleep(1)'])
        threading.Thread(target=job.wait, daemon=True).start()     # reaped as soon as it exits, like a shell's job
        started = time.monotonic()
        result = self.call('observe', {'wait_seconds': 30, 'watch': [job.pid]})
        self.assertTrue(result['ok'])
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(result['result']['woke_by'], f'process {job.pid} exited')
        self.assertEqual(result['result']['watched'], [{'pid': job.pid, 'running': False}])

    def test_wakes_once_a_watched_file_has_settled_and_shows_its_end(self):
        log = self.root / 'tmp' / 'job.log'
        log.parent.mkdir(exist_ok=True)
        log.write_text('starting\n')

        def writer():
            for i in range(4):          # keeps changing for about 1 s, then stays as it is
                time.sleep(0.3)
                with log.open('a') as handle:
                    handle.write(f'step {i}\n')
        threading.Thread(target=writer, daemon=True).start()
        started = time.monotonic()
        with patch.object(coordinator_tools, 'WATCH_SETTLE_SECONDS', 1.5):
            result = self.call('observe', {'wait_seconds': 30, 'watch': [str(log)]})
        waited = time.monotonic() - started
        self.assertGreaterEqual(waited, 2.0)       # not on the first write: only after the file stopped changing
        self.assertLess(waited, 10)
        self.assertEqual(result['result']['woke_by'], f'{log} changed and settled')
        [entry] = result['result']['watched']
        self.assertEqual((entry['changed'], entry['tail'], entry['tail_is_whole_file']), (True, 'starting\nstep 0\nstep 1\nstep 2\nstep 3\n', True))

    def test_an_unchanged_file_does_not_end_the_wait(self):
        log = self.root / 'tmp' / 'quiet.log'
        log.parent.mkdir(exist_ok=True)
        log.write_text('x' * (coordinator_tools.WATCH_TAIL_CHARS + 10))
        started = time.monotonic()
        result = self.call('observe', {'wait_seconds': 2, 'watch': [str(log)]})
        self.assertGreaterEqual(time.monotonic() - started, 1.5)
        self.assertEqual(result['result']['woke_by'], 'timeout')
        [entry] = result['result']['watched']
        self.assertEqual((entry['changed'], len(entry['tail']), entry['tail_is_whole_file']), (False, coordinator_tools.WATCH_TAIL_CHARS, False))


class SingleMode(helpers.RunCase):
    PROJECT = {'team': {'mode': 'single'}, 'features': {'single_mode': True}}

    def test_single_mode_tools(self):
        run = Run(self.root)
        adapter = Adapter(run)
        self.assertIsNone(adapter.slots)
        observed = adapter.call('observe', {})
        self.assertTrue(observed['ok'])
        self.assertNotIn('research', observed['result'])
        self.assertEqual(observed['feedback'], {'notifications': [], 'decisions': [], 'counts': {}})
        for name, args in (('dispatch', {'tasks': [{'worker': 'w00', 'goal': 'g'}]}), ('team', {'action': 'create_worker', 'request_id': 'x'}),
                           ('merge', {'source': 'trunk'})):
            result = adapter.call(name, args)
            self.assertFalse(result['ok'])
            self.assertIn('not available', result['result']['error'])
        self.assertTrue(adapter.call('publish', {'summary': 'Working alone'})['ok'])


class LinesTools(AdapterCase):
    REPO = True
    FILES = {'answer.txt': '1\n', 'src/a.py': 'x=0\n'}

    def test_merge_tool_integrates_branches_and_reports_conflicts(self):
        lines = self.run.lines()
        lines.place('main', TRUNK)
        w0 = Path(lines.place('w00', 'new:w00')['directory'])
        w1 = Path(lines.place('w01', 'new:w01')['directory'])
        (w0 / 'answer.txt').write_text('8\n')
        (w1 / 'src/a.py').write_text('x=1\n')
        first = self.call('merge', {'source': 'w00'})
        second = self.call('merge', {'source': 'w01', 'target': 'trunk'})
        self.assertTrue(first['ok'] and first['result']['merged'], first)
        self.assertTrue(second['result']['merged'], second)
        trunk = self.root / 'lines/trunk'
        self.assertEqual((trunk / 'answer.txt').read_text(), '8\n')
        self.assertEqual((trunk / 'src/a.py').read_text(), 'x=1\n')
        (w1 / 'answer.txt').write_text('9\n')
        conflict = self.call('merge', {'source': 'w01'})
        self.assertTrue(conflict['ok'])
        self.assertFalse(conflict['result']['merged'])
        self.assertEqual(conflict['result']['conflicts'], ['answer.txt'])
        self.assertEqual((trunk / 'answer.txt').read_text(), '8\n')
        listing = self.call('lines', {})
        self.assertEqual({x['name'] for x in listing['result']['lines']}, {'trunk', 'w00', 'w01'})
        self.assertFalse(self.call('close_line', {'line': 'w00'})['ok'])          # still has a member
        lines.leave('w00')
        self.assertEqual(self.call('close_line', {'line': 'w00'})['result']['state'], 'closed')
        self.assertFalse(self.call('merge', {'source': 'missing'})['ok'])


class MergeCheck(AdapterCase):
    REPO = True
    PROJECT = {'team': {'max_workers': 3}, 'task': {'check': 'grep -q good answer.txt', 'check_timeout': '30s'}}
    FILES = {'answer.txt': 'good\n'}

    def test_failed_task_check_leaves_trunk_unchanged(self):
        lines = self.run.lines()
        branch = Path(lines.place('w00', 'new:w00')['directory'])
        (branch / 'answer.txt').write_text('bad\n')
        before = helpers.git(self.root / 'lines/trunk', 'rev-parse', 'HEAD')
        result = self.call('merge', {'source': 'w00'})['result']
        self.assertFalse(result['merged'])
        self.assertEqual(result['reason'], 'check_failed')
        self.assertFalse(result['check']['ok'])
        self.assertEqual(result['check']['command'], 'grep -q good answer.txt')
        self.assertTrue(Path(result['check']['log']).exists())
        self.assertEqual(helpers.git(self.root / 'lines/trunk', 'rev-parse', 'HEAD'), before)
        (branch / 'answer.txt').write_text('good and better\n')
        self.assertTrue(self.call('merge', {'source': 'w00'})['result']['merged'])


class VersionService(AdapterCase):
    """accept / promote are queued by the coordinator and performed by the supervisor's version service."""
    REPO = True
    FILES = {'answer.txt': '1\n', 'src/a.py': 'x=0\n'}

    def setUp(self):
        super().setUp()
        self.supervisor = Supervisor(self.root)
        self.service = threading.Thread(target=self.supervisor.version_service, daemon=True)
        self.service.start()
        self.addCleanup(self.service.join, 5)
        self.addCleanup(self.supervisor.stop.set)
        env = patch.dict(os.environ, COORDINATOR_ENV)
        env.start()
        self.addCleanup(env.stop)


class AcceptMode(VersionService):
    def test_accept_records_a_line_as_the_next_version(self):
        self.run.record_baseline()
        (self.root / 'lines/trunk/answer.txt').write_text('6\n')
        result = self.call('accept', {'line': 'trunk', 'note': 'coordinator fix'})
        self.assertTrue(result['ok'], result)
        self.assertTrue(result['result']['accepted'], result)
        self.assertEqual(result['result']['version'], 1)
        self.assertEqual((self.root / 'main/answer.txt').read_text(), '6\n')
        self.assertEqual([v['version'] for v in self.run.versions()['versions']], [0, 1])
        self.assertEqual(self.run.best()['line'], 'trunk')
        again = self.call('accept', {'line': 'trunk', 'note': 'nothing new'})['result']
        self.assertFalse(again['accepted'])
        self.assertIn('no change', again['reason'])
        self.assertFalse(self.call('promote', {'candidate': 'a' * 64, 'note': 'x'})['ok'])

    def test_requests_need_the_coordinator_role(self):
        with patch.dict(os.environ, {'SWARM_ROLE': 'worker'}):
            result = self.call('accept', {'line': 'trunk', 'note': 'x'})
        self.assertFalse(result['ok'])
        self.assertEqual(result['result']['type'], 'PermissionError')


class PromoteMode(VersionService):
    PROJECT = {'team': {'max_workers': 3}, 'evaluation': {'command': 'cat answer.txt', 'timeout': '30s', 'parallel': 1}}

    def test_coordinator_submits_its_line_and_promotes_it(self):
        baseline = setup.record_baseline(self.root)
        self.assertEqual(baseline['score'], 1)
        (self.root / 'lines/trunk/answer.txt').write_text('6\n')
        entry = self.run.record_submission({'op': 'submit', 'actor': 'main', 'line': 'trunk', 'note': 'coordinator fix'}, threading.BoundedSemaphore(1))
        self.assertEqual((entry['worker'], entry['evaluation']['score'], entry['evaluation']['correct']), ('main', 6, True))
        self.assertEqual(entry['comparison_baseline'], baseline['candidate'])
        observed = self.call('observe', {})['result']
        self.assertEqual(observed['unaccepted_improvements'][0]['id'], entry['id'])
        result = self.call('promote', {'candidate': entry['id'], 'note': 'coordinator candidate'})['result']
        self.assertTrue(result['accepted'], result)
        self.assertEqual((self.root / 'main/answer.txt').read_text(), '6\n')
        self.assertEqual(self.run.best()['candidate'], entry['id'])
        again = self.call('promote', {'candidate': entry['id'], 'note': 'again'})['result']
        self.assertFalse(again['accepted'])
        self.assertIn('not a scored improvement', again['reason'])
        self.assertFalse(self.call('accept', {'line': 'trunk', 'note': 'x'})['ok'])
        unknown = self.call('promote', {'candidate': 'f' * 64, 'note': 'x'})['result']
        self.assertFalse(unknown['accepted'])
        self.assertIn('Unknown candidate', unknown['reason'])


class CoordinatorShell(unittest.TestCase):
    def test_shell_gives_only_a_bare_observe_the_long_bound(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node required')
        module = (helpers.REPO / 'sol_pi_swarm/runtime/pi_extensions/coordinator-shell.mjs').as_uri()
        source = '''import assert from 'node:assert/strict';
import {coordinatorShell} from MODULE;
const calls=[];const base={description:'bash',execute:async(...a)=>{calls.push(a[1].timeout);return {content:[]};}};
const tool=coordinatorShell(base,60,()=>{},660);
await tool.execute('a',{command:'cd /run/main && python3 /run/harness/coordinator_cli.py observe --json \\'{"wait_seconds":600}\\''});
const chained=await tool.execute('b',{command:'python3 /run/harness/coordinator_cli.py observe; cat /etc/passwd'});
assert.equal(chained.details.reason,'compound_observe');
await tool.execute('c',{command:'python3 /run/harness/coordinator_cli.py dispatch --file x.json'});
await tool.execute('d',{command:'ls'});
assert.deepEqual(calls,[660,60,60]);
const blocked=await tool.execute('e',{command:'sleep 30'});
assert.equal(blocked.details.reason,'blocking_sleep');
const filtered=await tool.execute('f',{command:'python3 /run/harness/coordinator_cli.py observe | jq .'});
assert.equal(filtered.details.reason,'filtered_controller_output');
assert.equal(calls.length,3);
const off=coordinatorShell(base,60);calls.length=0;
await off.execute('g',{command:'python3 /run/harness/coordinator_cli.py observe'});
assert.deepEqual(calls,[60]);
'''.replace('MODULE', json.dumps(module))
        result = subprocess.run([node, '--input-type=module', '-e', source], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
