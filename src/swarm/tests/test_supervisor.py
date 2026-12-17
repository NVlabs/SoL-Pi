# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Supervisor pieces that need no model: work-line placement, the worker actor loop with a stand-in process,
lifecycle stops, the version request service, health interruption, resume guards and finalization."""
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import helpers
from sol_pi_swarm import supervisor as supervisor_module
from sol_pi_swarm.gateway import Ledger
from sol_pi_swarm.health import StreamHealth
from sol_pi_swarm.lines import TRUNK
from sol_pi_swarm.run import Run
from sol_pi_swarm.supervisor import Supervisor

REAL_POPEN = subprocess.Popen


class FastEvent(threading.Event):
    """The supervisor's stop event with every wait shortened, so loops poll quickly in tests."""

    def wait(self, timeout=None):
        return super().wait(min(timeout if timeout is not None else 0.05, 0.05))


class StopOnWait(threading.Event):
    """Ends the actor loop at its first back-off wait."""

    def wait(self, timeout=None):
        self.set()
        return True


def events(root):
    path = Path(root) / 'events.jsonl'
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


class SupervisorCase(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 3}, 'task': {'time_limit': '1h'}}
    REPO = True

    def make_supervisor(self, stop=None):
        sup = Supervisor(self.root)
        sup.stop = sup.run.stop = stop or FastEvent()
        sup.gateway = SimpleNamespace(ledger=Ledger(self.root, self.config))
        return sup


class LinePlacement(SupervisorCase):
    def setUp(self):
        super().setUp()
        settings = self.root / 'pi-project' / '.pi'
        settings.mkdir(parents=True)
        (settings / 'settings.json').write_text(json.dumps({'packages': ['/sol-pi']}))
        self.sup = self.make_supervisor()

    def test_workers_default_to_their_own_branch_and_coordinator_to_trunk(self):
        main_dir, main_place = self.sup.line_directory('main')
        w0, p0 = self.sup.line_directory('w00', {'id': 't1'})
        w1, p1 = self.sup.line_directory('w01', {'id': 't2'})
        self.assertEqual(main_place['line'], TRUNK)
        self.assertEqual((p0['line'], p1['line']), ('w00', 'w01'))
        self.assertNotEqual(w0, w1)
        # Pi's settings (SoL-Pi registration) live in the run's Pi directory; nothing is written into a line.
        self.assertFalse((w0 / '.pi').exists())
        self.assertFalse((main_dir / '.pi').exists())
        status = helpers.git(w0, 'status', '--porcelain', '--untracked-files=all')
        self.assertNotIn('.pi', status)
        exclude = Path(helpers.git(w0, 'rev-parse', '--git-path', 'info/exclude'))
        exclude = exclude if exclude.is_absolute() else w0 / exclude
        # A second placement keeps the worker's files and does not repeat the exclude entry.
        (w0 / 'notes.md').write_text('session memory')
        again, place = self.sup.line_directory('w00', {'id': 't3'})
        self.assertEqual((again, place['line']), (w0, 'w00'))
        self.assertEqual((w0 / 'notes.md').read_text(), 'session memory')
        self.assertEqual(exclude.read_text().splitlines().count('.pi/'), 1)

    def test_shared_line_by_dispatch_field(self):
        self.sup.line_directory('main')
        w0, p0 = self.sup.line_directory('w00', {'id': 't1', 'line': TRUNK})
        self.assertEqual(p0['line'], TRUNK)
        self.assertEqual(sorted(p0['members']), ['main', 'w00'])
        (self.root / 'lines/trunk/solver.py').write_text('def solve():\n    return 7\n')
        self.assertIn('return 7', (w0 / 'solver.py').read_text())
        self.assertNotIn('.pi', helpers.git(w0, 'status', '--porcelain', '--untracked-files=all'))

    def test_branch_from_a_named_source_line(self):
        self.sup.line_directory('w00', {'id': 't1', 'line': 'new:alpha'})
        (self.root / 'lines/alpha/solver.py').write_text('def solve():\n    return 9\n')
        directory, placed = self.sup.line_directory('w01', {'id': 't2', 'line': 'new:beta', 'source_line': 'alpha'})
        self.assertEqual(placed['line'], 'beta')
        self.assertIn('return 9', (directory / 'solver.py').read_text())


class ActorLoop(SupervisorCase):
    def launch(self, children, script):
        """Replace only the agent runtime process; git and every other subprocess run for real."""
        pi = self.config['runtimes']['pi']['executable']

        def popen(args, **kwargs):
            if args and args[0] == pi:
                child = REAL_POPEN([sys.executable, '-c', script], **kwargs)
                children.append((args, kwargs, child))
                return child
            return REAL_POPEN(args, **kwargs)
        return patch.object(supervisor_module.subprocess, 'Popen', side_effect=popen)

    def run_worker(self, sup, worker):
        thread = threading.Thread(target=sup.actor_loop, args=(worker,), daemon=True)
        thread.start()
        return thread

    def wait_for(self, condition, seconds=20):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if condition():
                return True
            time.sleep(0.02)
        return False

    def test_release_waits_for_process_exit_and_preserves_the_work_line(self):
        sup = self.make_supervisor()
        w = self.worker()
        task = self.assign(w, seconds=600)
        children = []
        script = "from pathlib import Path; import time; Path('entered').write_text('yes'); time.sleep(60)"
        with self.launch(children, script):
            thread = self.run_worker(sup, w)
            try:
                line = self.root / 'lines' / w
                self.assertTrue(self.wait_for(lambda: (line / 'entered').exists()))
                args, kwargs, child = children[0]
                self.assertEqual(kwargs['cwd'], line)
                self.assertTrue(kwargs['start_new_session'])
                self.assertEqual((kwargs['env']['SWARM_ROLE'], kwargs['env']['SWARM_WORKER'], kwargs['env']['SWARM_TASK_ID']), ('worker', w, task['id']))
                self.assertEqual(kwargs['env']['SWARM_LINE'], w)
                self.assertTrue(kwargs['env']['SWARM_MODEL_TOKEN'])
                self.assertIn('--print', args)
                self.op('release', worker=w, reason='No longer needed')
                thread.join(timeout=20)
                self.assertFalse(thread.is_alive())
                self.assertIsNotNone(child.poll())
                self.assertEqual(self.team.state(w), 'released')
                self.assertEqual(self.slots.state(task['id']), 'checkpoint')
                result = self.slots.get('main', task['id'])['result']
                self.assertIn('lifecycle_stop', result['note'])
                self.assertEqual(helpers.git(line, 'show', 'HEAD:entered'), 'yes')            # work committed and kept
                self.assertTrue(self.slots.evidence.read('main', eid='e-' + task['id'])['entries'])
                self.assertTrue(self.team.audit()['no_reserved_invocations'])
                with sup.gateway.ledger.db() as c:
                    self.assertEqual(c.execute('SELECT enabled FROM identities').fetchone()[0], 0)  # token revoked
                kinds = [e['type'] for e in events(self.root)]
                for kind in ('line_placed', 'actor_start', 'actor_end', 'task_invocation_end'):
                    self.assertIn(kind, kinds)
            finally:
                sup.stop.set()
                for _, _, child in children:
                    if child.poll() is None:
                        supervisor_module.kill_owned(child)
                thread.join(timeout=10)

    def test_cancel_stops_only_the_task_and_the_worker_stays_ready(self):
        sup = self.make_supervisor()
        w = self.worker()
        task = self.assign(w, seconds=600)
        children = []
        with self.launch(children, "from pathlib import Path; import time; Path('entered').write_text('1'); time.sleep(60)"):
            thread = self.run_worker(sup, w)
            try:
                self.assertTrue(self.wait_for(lambda: (self.root / 'lines' / w / 'entered').exists()))
                self.slots.cancel('main', task['id'], 'Changed plan')
                self.assertTrue(self.wait_for(lambda: children[0][2].poll() is not None))
                self.assertTrue(self.wait_for(lambda: self.team.snapshot()['reserved_invocations'] == 0))
                self.assertEqual(self.slots.state(task['id']), 'cancelled')
                self.assertEqual(self.team.state(w), 'ready')
                self.assertTrue(thread.is_alive())                    # waits for the next assignment
            finally:
                sup.stop.set()
                thread.join(timeout=10)
        self.assertFalse(thread.is_alive())

    def test_unplaceable_line_checkpoints_task_and_keeps_worker(self):
        lines = Run(self.root).lines()
        config = json.loads((self.root / 'run.json').read_text())
        config['team']['shared_line_limit'] = 1
        (self.root / 'run.json').write_text(json.dumps(config))
        sup = self.make_supervisor(StopOnWait())
        lines.place('main', TRUNK)                                    # trunk is full (limit 1, coordinator on it)
        w = self.worker()
        task = self.assign(w, 'share trunk', 120, line=TRUNK)
        with patch.object(supervisor_module.subprocess, 'Popen', side_effect=AssertionError('no actor process may start')):
            sup.actor_loop(w)                                         # must return normally, not raise
        self.assertEqual(self.slots.state(task['id']), 'checkpoint')
        note = self.slots.get('main', task['id'])['result']['note']
        self.assertIn(f'Could not place {w}', note)
        self.assertIn('shared limit is 1', note)
        self.assertEqual(self.team.snapshot()['reserved_invocations'], 0)  # invocation released, worker can take the next task
        follow = self.assign(w, 'own branch', 120, line='new:retry_1')
        self.assertEqual(self.slots.state(follow['id']), 'pending')
        self.assertIn('line_placement_failed', [e['type'] for e in events(self.root)])

    def test_idle_worker_waits_without_starting_a_process(self):
        sup = self.make_supervisor(StopOnWait())
        w = self.worker()
        with patch.object(supervisor_module.subprocess, 'Popen', side_effect=AssertionError('no task, no process')):
            sup.actor_loop(w)
        status = json.loads((self.root / 'control/workers' / f'{w}.json').read_text())
        self.assertEqual(status['status'], 'idle_waiting_for_assignment')

    def test_stopped_worker_thread_ends(self):
        sup = self.make_supervisor()
        w = self.worker()
        self.op('stop', worker=w, reason='pause')
        sup.actor_loop(w)                                             # returns at once: the worker is not ready


class Environment(SupervisorCase):
    def test_base_env_strips_credentials_and_keeps_loopback_off_the_proxy(self):
        sup = self.make_supervisor()
        secrets = {'OPENAI_API_KEY': 'k', 'GITHUB_TOKEN': 't', 'DB_PASSWORD': 'p', 'AWS_SECRET_ACCESS_KEY': 's', 'GCP_CREDENTIALS': 'c'}
        with patch.dict(os.environ, {**secrets, 'NO_PROXY': 'corp.example', 'HTTPS_PROXY': 'http://proxy:3128'}):
            os.environ.pop('no_proxy', None)
            env = sup.base_env()
        for name in secrets:
            self.assertNotIn(name, env)
        self.assertEqual(env['NO_PROXY'], 'corp.example,localhost,127.0.0.1,::1')
        self.assertEqual(env['no_proxy'], 'localhost,127.0.0.1,::1')
        self.assertEqual(env['SWARM_ROOT'], str(self.root))
        self.assertEqual(env['PI_CODING_AGENT_DIR'], str(self.root / 'pi-agent'))
        self.assertEqual(env['PI_TELEMETRY'], '0')


class VersionRequests(SupervisorCase):
    def test_only_coordinator_requests_for_this_mode_are_performed(self):
        sup = self.make_supervisor()
        Run(self.root).record_baseline()
        service = threading.Thread(target=sup.version_service, daemon=True)
        service.start()
        self.addCleanup(service.join, 5)
        self.addCleanup(sup.stop.set)
        folder = self.root / 'control/version-requests'
        requests = {'forged': {'id': 'forged', 'action': 'accept', 'line': TRUNK, 'note': 'x', 'actor': 'w00'},
                    'mismatch': {'id': 'other', 'action': 'accept', 'line': TRUNK, 'note': 'x', 'actor': 'main'},
                    'promote': {'id': 'promote', 'action': 'promote', 'candidate': 'a' * 64, 'note': 'x', 'actor': 'main'},
                    'broken': {'id': 'broken', 'action': 'accept', 'line': 'missing', 'note': 'x', 'actor': 'main'}}
        folder.mkdir(exist_ok=True)
        for name, data in requests.items():
            helpers.write_json(folder / f'{name}.json', data)
        replies = {}
        deadline = time.time() + 20
        while len(replies) < len(requests) and time.time() < deadline:
            for name in requests:
                reply = folder / f'{name}.reply.json'
                if reply.exists():
                    replies[name] = json.loads(reply.read_text())
            time.sleep(0.05)
        self.assertEqual(replies['forged']['reason'], 'invalid coordinator request identity')
        self.assertEqual(replies['mismatch']['reason'], 'invalid coordinator request identity')
        self.assertEqual(replies['promote']['reason'], 'unknown or unavailable action')
        self.assertIn('Unknown line', replies['broken']['reason'])
        self.assertTrue(all(not r['accepted'] for r in replies.values()))
        self.assertEqual(len(Run(self.root).versions()['versions']), 1)


class HealthInterruption(SupervisorCase):
    def test_persistent_coordinator_failure_interrupts_with_the_gateway_reason(self):
        sup = self.make_supervisor()
        clock = [time.time() - 300]
        sup.health = StreamHealth(sup.runtimes, clock=lambda: clock[0])
        log = self.root / 'logs' / 'main-turn0001.jsonl'
        error = json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'error', 'errorMessage': '403 gateway_identity_expired'}})
        log.write_text('\n'.join([error] * 3) + '\n')
        sup.health.register('main', 'g', log, 'pi')
        sup.gateway.ledger.reject(sup.gateway.ledger.identity('main', 'g'), PermissionError('expired'))
        sup.health_tick()
        state = json.loads((self.root / 'state.json').read_text())
        self.assertEqual(state['status'], 'interrupted')
        self.assertEqual(state['interruption_reason'], 'gateway_authorization_rejected')
        self.assertTrue(sup.stop.is_set())
        self.assertIn('health_interrupted', [e['type'] for e in events(self.root)])

    def test_healthy_streams_keep_running(self):
        sup = self.make_supervisor()
        log = self.root / 'logs' / 'main-turn0001.jsonl'
        log.write_text(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop'}}) + '\n')
        sup.health.register('main', 'g', log, 'pi')
        sup.health_tick()
        self.assertEqual(json.loads((self.root / 'state.json').read_text())['status'], 'running')
        self.assertFalse(sup.stop.is_set())


class ResumeAndFinish(SupervisorCase):
    def test_resume_needs_a_running_run_before_its_deadline(self):
        helpers.write_state(self.root, status='interrupted')
        with self.assertRaisesRegex(RuntimeError, 'Only a running run'):
            Supervisor(self.root).supervise(resume=True)
        helpers.write_state(self.root, duration=10, start=time.time() - 60)
        with self.assertRaisesRegex(RuntimeError, 'Only a running run'):
            Supervisor(self.root).supervise(resume=True)

    def test_a_started_run_cannot_be_started_again(self):
        with self.assertRaisesRegex(RuntimeError, 'already started'):
            Supervisor(self.root).supervise()

    def test_finalize_records_the_end_and_commits_open_lines(self):
        sup = self.make_supervisor()
        Run(self.root).record_baseline()
        w = self.worker()
        sup.run.lines().place(w, 'new:' + w)
        (self.root / 'lines' / w / 'solver.py').write_text('def solve():\n    return 4\n')
        (self.root / 'lines/trunk/notes.md').write_text('final notes\n')
        helpers.write_state(self.root, duration=1, start=time.time() - 5)
        sup.finalize()
        state = json.loads((self.root / 'state.json').read_text())
        self.assertEqual(state['status'], 'complete')
        self.assertEqual(state['actual_elapsed_seconds'], 1)
        self.assertEqual(json.loads((self.root / 'versions.json').read_text())['status'], 'complete')
        self.assertEqual(helpers.git(self.root / 'lines' / w, 'status', '--porcelain'), '')
        self.assertIn('return 4', helpers.git(self.root / 'lines' / w, 'show', 'HEAD:solver.py'))
        self.assertEqual(helpers.git(self.root / 'lines/trunk', 'show', 'HEAD:notes.md'), 'final notes')
        self.assertIn('findings', json.loads((self.root / 'research_metrics.json').read_text()))
        self.assertTrue((self.root / 'health_runtime.json').exists())

    def test_finalize_clears_a_stale_index_lock_and_still_commits(self):
        # Seen in an EdgeBench run: a worker's git command killed at the deadline left index.lock in its line; the final
        # checkpoint failed and the run ended without an audit or export.
        sup = self.make_supervisor()
        Run(self.root).record_baseline()
        w = self.worker()
        sup.run.lines().place(w, 'new:' + w)
        (self.root / 'lines' / w / 'solver.py').write_text('def solve():\n    return 5\n')
        git_dir = Path(helpers.git(self.root / 'lines' / w, 'rev-parse', '--absolute-git-dir'))
        (git_dir / 'index.lock').write_text('')
        helpers.write_state(self.root, duration=1, start=time.time() - 5)
        sup.finalize()
        self.assertFalse((git_dir / 'index.lock').exists())
        self.assertIn('return 5', helpers.git(self.root / 'lines' / w, 'show', 'HEAD:solver.py'))
        recovered = [e for e in events(self.root) if e['type'] == 'final_checkpoint_recovered']
        self.assertEqual([e['line'] for e in recovered], [w])
        self.assertIn('index.lock', recovered[0]['error'])
        self.assertTrue((self.root / 'health_runtime.json').exists())

    def test_finalize_skips_a_line_that_cannot_be_committed(self):
        sup = self.make_supervisor()
        w = self.worker()
        sup.run.lines().place(w, 'new:' + w)
        helpers.write_state(self.root, duration=1, start=time.time() - 5)
        real = sup.run.lines().__class__.checkpoint

        def broken(lines, name, message):
            if name == w:
                raise RuntimeError('git add failed: disk full')
            return real(lines, name, message)
        with patch.object(sup.run.lines().__class__, 'checkpoint', broken):
            sup.finalize()
        failed = [e for e in events(self.root) if e['type'] == 'final_checkpoint_failed']
        self.assertEqual([(e['line'], e['error']) for e in failed], [(w, 'git add failed: disk full')])
        self.assertTrue((self.root / 'health_runtime.json').exists())
        self.assertTrue(any(e['type'] == 'run_end' for e in events(self.root)))

    def test_finalize_before_the_deadline_marks_an_interruption(self):
        sup = self.make_supervisor()
        sup.finalize()
        state = json.loads((self.root / 'state.json').read_text())
        self.assertEqual((state['status'], state['interruption_reason']), ('interrupted', 'stopped_by_operator'))


if __name__ == '__main__':
    unittest.main()
