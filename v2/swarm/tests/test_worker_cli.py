# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Worker controller (worker_cli.py): work / report / evidence / note, scorer-only commands, role checks."""
import io
import json
import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers
from sol_pi_swarm import worker_cli
from sol_pi_swarm.lines import TRUNK
from sol_pi_swarm.run import Run


class CliCase(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 4}, 'task': {'time_limit': '1h'}}
    REPO = True

    def setUp(self):
        super().setUp()
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))

    def cli(self, worker, *argv, **env):
        role = 'coordinator' if worker == 'main' else 'worker'
        out = io.StringIO()
        with patch.dict(os.environ, {'SWARM_ROOT': str(self.root), 'SWARM_ROLE': role, 'SWARM_WORKER': worker, **env}), patch('sys.stdout', new=out):
            code = worker_cli.main(list(argv))
        return code, json.loads(out.getvalue())


class Commands(CliCase):
    def test_worker_cli_uses_actual_membership_for_peer_notes(self):
        group = self.op('create_group', name='arbitrary group')['group']
        a, b = self.worker(group), self.worker(group)
        env = {**os.environ, 'SWARM_ROOT': str(self.root), 'SWARM_ROLE': 'worker', 'SWARM_WORKER': a, 'PYTHONPATH': str(helpers.REPO)}
        result = subprocess.run([sys.executable, '-m', 'sol_pi_swarm.worker_cli', 'note', '--target', b, '--text', 'Scoped evidence'],
                                env=env, capture_output=True, text=True, timeout=30, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['recipients'], [b])
        self.assertEqual(self.slots.current(b)['peer_updates'][0]['data']['note'], 'Scoped evidence')
        c = self.worker()
        code, response = self.cli(a, 'note', '--target', c, '--text', 'outside the group')
        self.assertEqual(code, 0)
        self.assertEqual(response['recipients'], [c])
        code, response = self.cli(a, 'note', '--target', 'w99', '--text', 'nobody')
        self.assertEqual(code, 2)
        self.assertIn('not an active worker', response['error'])

    def test_work_report_cycle(self):
        w = self.worker()
        Run(self.root).lines().place(w, 'new:' + w)
        task = self.assign(w, 'Measure the hot path', 600)
        self.start(w, 'gen-1')
        env = {'SWARM_TASK_ID': task['id'], 'SWARM_ACTOR_GENERATION': 'gen-1'}
        code, view = self.cli(w, 'work', **env)
        self.assertEqual(code, 0)
        self.assertEqual(view['task']['goal'], 'Measure the hot path')
        self.assertEqual(view['work_line']['line'], w)
        code, response = self.cli(w, 'report', '--outcome', 'done', '--note', 'Hot path 2% faster', '--summary', 'done: 2% faster',
                                  '--files', 'solver.py, notes.md', '--needs-decision', **env)
        self.assertEqual(code, 0)
        self.assertEqual(response['state'], 'done')
        self.assertEqual(response['result']['files'], [str(self.root / 'lines' / w / 'solver.py'), str(self.root / 'lines' / w / 'notes.md')])
        self.assertTrue(response['result']['needs_decision'])
        code, board = self.cli(w, 'board', '--task', task['id'])
        self.assertEqual(board['result']['summary'], 'done: 2% faster')
        code, evidence = self.cli(w, 'evidence', '--id', 'e-' + task['id'])
        self.assertEqual(evidence['entries'][0]['owner'], w)
        helpers.write_json(self.root / 'control/global-summary.json', {'summary': 'Direction: tiling', 'updated': 'now'})
        self.assertEqual(self.cli(w, 'summary')[1]['summary'], 'Direction: tiling')

    def test_errors_are_reported_as_json_with_help(self):
        w = self.worker()
        code, response = self.cli(w, 'report', '--outcome', 'done', '--note', 'no task', SWARM_ACTOR_GENERATION='g')
        self.assertEqual(code, 2)
        self.assertIn('help', response)
        self.assertIn('work, then report', response['help'])
        code, response = self.cli('main', 'work')
        self.assertEqual(code, 2)
        self.assertIn('coordinator_cli.py observe', response['error'])

    def test_role_and_actor_must_match(self):
        w = self.worker()
        out = io.StringIO()
        with patch.dict(os.environ, {'SWARM_ROOT': str(self.root), 'SWARM_ROLE': 'coordinator', 'SWARM_WORKER': w}), patch('sys.stdout', new=out):
            self.assertEqual(worker_cli.main(['summary']), 2)
        self.assertIn('Actor and role do not match', json.loads(out.getvalue())['error'])
        with patch.dict(os.environ, {'SWARM_ROOT': str(self.root), 'SWARM_ROLE': 'worker', 'SWARM_WORKER': 'w99'}), patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(worker_cli.main(['summary']), 2)

    def test_mutations_stop_with_the_run(self):
        w = self.worker()
        helpers.write_state(self.root, status='complete')
        code, response = self.cli(w, 'note', '--text', 'late')
        self.assertEqual(code, 2)
        self.assertIn('not running', response['error'])
        self.assertEqual(self.cli(w, 'evidence')[0], 0)                  # reading still works

    def test_scorer_commands_exist_only_with_a_scorer(self):
        plain = worker_cli.parser_for(False)
        scored = worker_cli.parser_for(True)
        with patch('sys.stderr', new=io.StringIO()):
            with self.assertRaises(SystemExit):
                plain.parse_args(['submit', '--note', 'x'])
            with self.assertRaises(SystemExit):
                plain.parse_args(['report', '--outcome', 'done', '--note', 'x', '--candidate', 'c'])
        self.assertEqual(scored.parse_args(['submit', '--note', 'x', '--line', 'w00']).line, 'w00')
        self.assertEqual(scored.parse_args(['findings']).limit, 12)


class SubmitLine(CliCase):
    PROJECT = {'team': {'max_workers': 4}, 'evaluation': {'command': 'cat solver.py | wc -l'}}

    def args(self, **values):
        return type('Args', (), {'line': None, 'file': None, **values})()

    def test_submit_line_resolution(self):
        run = Run(self.root)
        lines = run.lines()
        w = self.worker()
        lines.place(w, 'new:' + w)
        lines.place('main', TRUNK)
        mine = self.root / 'lines' / w
        self.assertEqual(worker_cli.submit_line(run, w, self.args(line=w)), w)
        self.assertEqual(worker_cli.submit_line(run, w, self.args(file=str(mine / 'solver.py'))), w)
        with patch.object(Path, 'cwd', return_value=mine):
            self.assertEqual(worker_cli.submit_line(run, w, self.args()), w)
        with self.assertRaisesRegex(ValueError, 'not inside a work line'):
            worker_cli.submit_line(run, w, self.args(file=str(self.root / 'main' / 'solver.py')))
        with self.assertRaisesRegex(PermissionError, 'own work line'):
            worker_cli.submit_line(run, w, self.args(line=TRUNK))
        # The coordinator may submit any line.
        self.assertEqual(worker_cli.submit_line(run, 'main', self.args(line=w)), w)
        other = self.worker()
        with patch.object(Path, 'cwd', return_value=self.base):
            with self.assertRaisesRegex(ValueError, 'run work first'):
                worker_cli.submit_line(run, other, self.args())


class SnapshotCommands(unittest.TestCase):
    def test_source_and_adopt_parse_with_and_without_a_scorer(self):
        from sol_pi_swarm import worker_cli
        for scored in (False, True):
            p = worker_cli.parser_for(scored)
            self.assertEqual(p.parse_args(['source', '--evidence', 'e-t3', '--file', 'a.py']).file, 'a.py')
            self.assertEqual(p.parse_args(['adopt', '--evidence', 'e-t3', '--files', 'a.py,b.py']).files, 'a.py,b.py')
        self.assertEqual(worker_cli.parser_for(True).parse_args(['source', '--candidate', 'abc']).candidate, 'abc')
        with self.assertRaises(SystemExit):
            worker_cli.parser_for(False).parse_args(['source', '--candidate', 'abc'])


if __name__ == '__main__':
    unittest.main()
