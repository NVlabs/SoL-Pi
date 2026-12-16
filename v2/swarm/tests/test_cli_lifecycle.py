# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Run lifecycle outside the supervisor: importing a project without commits, runs that failed before they
started, and `status`, `stop` and `resume` for a run whose supervisor is gone."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers
from sol_pi_swarm import cli, setup
from sol_pi_swarm.util import lock_held, read_json, write_json

HOLD = '''
import sys, time
sys.path.insert(0, sys.argv[1])
from sol_pi_swarm.util import file_lock
with file_lock(sys.argv[2]):
    print("held", flush=True)
    time.sleep(60)
'''


class Holder:
    """Another process holding file_lock(path), like a live supervisor holds control/supervisor.lock."""

    def __init__(self, path):
        self.process = subprocess.Popen([sys.executable, '-c', HOLD, str(helpers.REPO), str(path)], stdout=subprocess.PIPE, text=True)
        assert self.process.stdout.readline().strip() == 'held'

    def close(self):
        self.process.kill()
        self.process.wait()
        self.process.stdout.close()


class LockHeld(unittest.TestCase):
    def test_lock_held_sees_another_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'control' / 'supervisor.lock'
            self.assertFalse(lock_held(path))          # no lock file yet
            holder = Holder(path)
            try:
                self.assertTrue(lock_held(path))
            finally:
                holder.close()
            self.assertFalse(lock_held(path))          # released when the holder dies


class ImportWithoutCommits(unittest.TestCase):
    def test_repository_without_commits_imports_its_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            project = base / 'project'
            project.mkdir()
            (project / 'solver.py').write_text('print(1)\n')
            helpers.git(project, 'init', '-q', '-b', 'main')
            root = base / 'run'
            root.mkdir()
            info = setup.import_project(project, root, 'swarm/test')
            self.assertIsNone(info['head'])
            self.assertEqual(helpers.git(root / 'main', 'rev-list', '--count', 'HEAD'), '1')
            self.assertEqual(helpers.git(root / 'main', 'show', 'HEAD:solver.py'), 'print(1)')
            self.assertEqual(helpers.git(root / 'main', 'branch', '--show-current'), 'swarm/test')


class FailedBeforeStart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        patch = mock.patch.dict(os.environ, {'SOL_PI_SWARM_CONFIG': helpers.NO_USER_CONFIG})
        patch.start()
        self.addCleanup(patch.stop)

    def test_failed_preparation_is_recorded(self):
        project = helpers.git_repo(self.base / 'project')
        with mock.patch.object(setup, 'import_project', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                setup.prepare(project, 'Do it.', None, {'runtime': {'pi': {'sol_pi': False}}}, runs_dir=self.base / 'runs')
        (root,) = (self.base / 'runs').iterdir()
        state = read_json(root / 'state.json')
        self.assertEqual(state['status'], 'failed')
        self.assertIn('boom', state['failure'])
        self.assertIn('failed before starting: preparation failed: boom', cli.status_line(root))


class Orphaned(helpers.RunCase):
    """state.json says running, but no process holds the supervisor lock."""

    def setUp(self):
        super().setUp()
        state = read_json(self.root / 'state.json')
        state.update(status='running', pid=os.getpid())
        write_json(self.root / 'state.json', state)

    def deadline(self, seconds_from_now):
        state = read_json(self.root / 'state.json')
        state['deadline_epoch'] = time.time() + seconds_from_now
        write_json(self.root / 'state.json', state)

    def call(self, *argv):
        return cli.main([*argv, str(self.root)])

    def test_status_and_stop_without_a_supervisor(self):
        self.assertIn('stopped unexpectedly', cli.status_line(self.root))
        with mock.patch.object(cli.os, 'kill') as kill:
            with self.assertRaises(SystemExit) as stopped:
                self.call('stop')
        kill.assert_not_called()                       # the recorded pid may belong to another process now
        self.assertIn('No supervisor is running this run', str(stopped.exception))

    def test_stop_and_resume_with_a_live_supervisor(self):
        holder = Holder(self.root / 'control' / 'supervisor.lock')
        try:
            self.assertNotIn('stopped unexpectedly', cli.status_line(self.root))
            with mock.patch.object(cli.os, 'kill') as kill:
                self.call('stop')
            kill.assert_called_once()
            with self.assertRaises(SystemExit) as resumed:
                self.call('resume')
            self.assertIn('still running', str(resumed.exception))
        finally:
            holder.close()

    def test_resume_before_the_deadline_restarts_the_supervisor(self):
        self.deadline(600)
        with mock.patch.object(cli, 'start') as start:
            self.call('resume')
        start.assert_called_once_with(self.root.resolve(), False, resume=True)

    def test_resume_after_the_deadline_audits_and_exports(self):
        self.deadline(-60)
        with mock.patch('sol_pi_swarm.supervisor.Supervisor.finalize') as finalize, mock.patch.object(cli, 'finish') as finish, \
                mock.patch.object(cli, 'start') as start:
            self.call('resume')
        start.assert_not_called()
        finalize.assert_called_once()
        finish.assert_called_once_with(self.root.resolve())
        state = read_json(self.root / 'state.json')
        self.assertEqual((state['status'], state['interruption_reason']), ('interrupted', 'supervisor_exited_unexpectedly'))
        with self.assertRaises(SystemExit):           # a second resume finds nothing to do
            self.call('resume')


class InitTemplate(unittest.TestCase):
    def test_template_keeps_the_default_team_size(self):
        import tomllib
        self.assertNotIn('max_workers', tomllib.loads(cli.SWARM_TOML).get('team', {}))


if __name__ == '__main__':
    unittest.main()
