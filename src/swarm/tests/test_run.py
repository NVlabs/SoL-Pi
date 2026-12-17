# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""The run context (run.py) with the optional scorer (scoring.py): baseline, submissions through the
scoring relay, promotion, acceptance with the task's check, and board views. No model calls."""
import json
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers
from sol_pi_swarm import scoring, setup
from sol_pi_swarm.lines import TRUNK
from sol_pi_swarm.run import Run

FILES = {'answer.txt': '1\n', 'src/a.py': 'x=0\n'}


class ScorerOutput(unittest.TestCase):
    def test_parse_output(self):
        self.assertEqual(scoring.parse_output('building\n0.75\n', 0), {'correct': True, 'score': 0.75})
        self.assertEqual(scoring.parse_output('{"score": 3, "summary": "ok", "feedback": "details"}', 0),
                         {'correct': True, 'score': 3, 'summary': 'ok', 'feedback': 'details'})
        long = 'm' * 50000   # the scorer's feedback is kept whole, however long
        self.assertEqual(scoring.parse_output(json.dumps({'score': 1, 'feedback': long}), 0)['feedback'], long)
        invalid = scoring.parse_output('{"score": 3, "valid": false, "reason": "wrong answer"}', 0)
        self.assertEqual((invalid['correct'], invalid['score'], invalid['reason']), (False, 3, 'wrong answer'))
        for stdout, code, reason in (('5', 1, 'status 1'), ('', 0, 'printed nothing'), ('done', 0, 'neither a number'),
                                     ('true', 0, 'must be a number'), ('[1]', 0, 'number or a JSON object'),
                                     ('{"score": "high"}', 0, 'finite'), ('{"score": NaN}', 0, 'finite'), ('{}', 0, 'no score')):
            result = scoring.parse_output(stdout, code)
            self.assertFalse(result['correct'], stdout)
            self.assertIn(reason, result['reason'], stdout)

    def test_objective_and_improves(self):
        good, bad = {'correct': True, 'score': 2}, {'correct': False, 'score': 9}
        self.assertEqual(scoring.objective(good, 'maximize'), -2)
        self.assertEqual(scoring.objective(good, 'minimize'), 2)
        self.assertIsNone(scoring.objective(bad, 'maximize'))
        self.assertTrue(scoring.improves(good, bad, 'maximize'))
        self.assertTrue(scoring.improves(good, {}, 'maximize'))
        self.assertFalse(scoring.improves(bad, good, 'maximize'))
        self.assertTrue(scoring.improves({'correct': True, 'score': 1}, good, 'minimize'))
        self.assertFalse(scoring.improves(good, good, 'maximize'))
        self.assertEqual(scoring.summary(None), 'no result')
        self.assertTrue(scoring.summary(bad).startswith('invalid'))

    def test_command_env_drops_credentials(self):
        with patch.dict(os.environ, {'SWARM_MODEL_TOKEN': 't', 'OPENAI_API_KEY': 'k', 'MY_SECRET': 's', 'HOME_DIR_OK': 'v'}):
            env = scoring.command_env('/run/x')
        self.assertNotIn('SWARM_MODEL_TOKEN', env)
        self.assertNotIn('OPENAI_API_KEY', env)
        self.assertNotIn('MY_SECRET', env)
        self.assertEqual((env['HOME_DIR_OK'], env['SOL_PI_SWARM_RUN']), ('v', '/run/x'))

    def test_run_command_times_out_the_whole_group(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            ran = scoring.run_command('echo start; sleep 30 & wait', tmp, 1, Path(tmp) / 'log.txt')
            self.assertTrue(ran['timed_out'])
            self.assertIn('start', ran['output'])
            self.assertIn('start', (Path(tmp) / 'log.txt').read_text())


class ScorerRun(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 3}, 'evaluation': {'command': 'cat answer.txt', 'timeout': '30s', 'parallel': 2}}
    REPO = True
    FILES = FILES

    def setUp(self):
        super().setUp()
        self.run = Run(self.root)
        self.baseline = setup.record_baseline(self.root)
        self.lines = self.run.lines()

    def submit(self, actor, line, note='try', slots=None):
        return self.run.record_submission({'op': 'submit', 'actor': actor, 'line': line, 'note': note}, slots or threading.BoundedSemaphore(1))

    def test_baseline_is_scored_version_zero(self):
        self.assertEqual((self.baseline['version'], self.baseline['score'], self.baseline['correct']), (0, 1, True))
        record = json.loads((self.root / 'control/baseline.json').read_text())
        self.assertEqual(record['id'], self.baseline['candidate'])
        self.assertEqual(self.store.artifact(record['id'])['worker'], 'baseline')
        self.assertEqual(self.run.versions()['mode'], 'score')
        self.assertEqual(self.run.versions()['direction'], 'maximize')

    def test_candidate_records_the_submitting_invocation(self):
        entry = self.run.record_submission({'op': 'submit', 'actor': 'main', 'line': TRUNK, 'note': 'n', 'generation': 'gen7'},
                                           threading.BoundedSemaphore(1))
        self.assertEqual(entry['generation'], 'gen7')
        self.assertEqual(json.loads((self.root / 'candidates' / entry['id'] / 'candidate.json').read_text())['generation'], 'gen7')

    def test_a_temporarily_unavailable_scorer_records_nothing(self):
        command = self.run.config['evaluation']['command']
        self.run.config['evaluation']['command'] = 'echo judge unreachable; exit 75'
        with self.assertRaisesRegex(RuntimeError, 'temporarily unavailable'):
            self.submit('main', TRUNK)
        self.assertEqual(list((self.root / 'candidates').glob('*/candidate.json')), [])
        kept = list((self.root / 'evidence' / 'scorer-unavailable').glob('*.log'))
        self.assertEqual(len(kept), 1)
        self.assertIn('judge unreachable', kept[0].read_text())
        events = [json.loads(l)['type'] for l in (self.root / 'events.jsonl').read_text().splitlines()]
        self.assertIn('scoring_unavailable', events)
        self.run.config['evaluation']['command'] = command
        entry = self.submit('main', TRUNK)
        self.assertNotIn('duplicate', entry)
        self.assertTrue(entry['evaluation']['correct'])

    def test_submit_packs_the_committed_line_snapshot(self):
        w = self.worker()
        line = Path(self.lines.place(w, 'new:' + w)['directory'])
        (line / 'answer.txt').write_text('4\n')
        entry = self.submit(w, w, 'branch result')
        self.assertEqual(entry['evaluation']['score'], 4)
        self.assertEqual(entry['id'], scoring.candidate_id(entry['tree']))
        self.assertEqual(entry['evaluation']['source_sha256'], entry['id'])
        log = helpers.git(line, 'log', '--oneline', '-1')
        self.assertIn(f'{w}: submit', log)
        self.assertEqual(helpers.git(line, 'status', '--porcelain'), '')
        self.assertTrue(Path(entry['evaluation']['result_path']).exists())
        with self.assertRaisesRegex(PermissionError, 'own work line'):
            self.submit(w, TRUNK, 'not mine')
        # The same content is scored once.
        self.assertTrue(self.submit(w, w, 'again')['duplicate'])
        # A comparison finding is recorded against the best version at submission time.
        finding = self.store.search('main')['items'][0]
        self.assertEqual((finding['candidate'], finding['baseline'], finding['outcome']), (entry['id'], self.baseline['candidate'], 'improved'))

    def test_invalid_submission_is_recorded_not_promoted(self):
        (self.root / 'lines/trunk/answer.txt').write_text('not a number\n')
        entry = self.submit('main', TRUNK)
        self.assertFalse(entry['evaluation']['correct'])
        self.assertIn('neither a number', entry['evaluation']['reason'])
        result = self.run.promote_direct(entry['id'], 'try anyway')
        self.assertFalse(result['accepted'])
        with self.assertRaisesRegex(ValueError, 'full candidate ID'):
            self.run.promote_direct('abc', 'x')

    def test_relay_scores_outside_the_submitting_process(self):
        relay = scoring.ScoreRelay(self.run)
        relay.thread = threading.Thread(target=relay.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        relay.start()
        self.addCleanup(relay.close)
        (self.root / 'lines/trunk/answer.txt').write_text('9\n')
        with patch.dict(os.environ, {'SWARM_ACTOR_GENERATION': 'g'}):
            entry = self.run.submit('main', TRUNK, 'relay test', timeout=60)
        self.assertEqual(entry['evaluation']['score'], 9)
        self.assertEqual(json.loads((self.root / 'candidates' / entry['id'] / 'candidate.json').read_text())['note'], 'relay test')
        with self.assertRaisesRegex(RuntimeError, 'Unknown relay operation'):
            scoring.relay_submit(self.root, {'op': 'delete'}, 10)
        self.assertTrue(self.run.promote_direct(entry['id'], 'relay')['accepted'])

    def test_submissions_stop_with_the_run(self):
        helpers.write_state(self.root, duration=-1)
        with self.assertRaisesRegex(RuntimeError, 'not running'):
            self.submit('main', TRUNK)
        with self.assertRaisesRegex(RuntimeError, 'not running'):
            self.run.submit('main', TRUNK, 'late', 5)

    def test_board_lists_unaccepted_improvements_for_the_coordinator(self):
        (self.root / 'lines/trunk/answer.txt').write_text('3\n')
        better = self.submit('main', TRUNK)
        (self.root / 'lines/trunk/answer.txt').write_text('0\n')
        self.submit('main', TRUNK)
        board = self.run.board('main')
        self.assertEqual(board['candidate_count'], 2)
        self.assertEqual([x['id'] for x in board['unaccepted_improvements']], [better['id']])
        w = self.worker()
        self.assertNotIn('unaccepted_improvements', self.run.board(w))


class AcceptRun(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 3}, 'task': {'check': 'grep -q "^[0-9]" answer.txt', 'check_timeout': '30s'}}
    REPO = True
    FILES = FILES

    def setUp(self):
        super().setUp()
        self.run = Run(self.root)
        self.run.record_baseline()

    def test_accept_runs_the_check_first(self):
        trunk = self.root / 'lines/trunk'
        (trunk / 'answer.txt').write_text('oops\n')
        rejected = self.run.accept_direct(TRUNK, 'broken')
        self.assertFalse(rejected['accepted'])
        self.assertEqual(rejected['reason'], 'check failed')
        self.assertEqual(len(self.run.versions()['versions']), 1)
        (trunk / 'answer.txt').write_text('2\n')
        accepted = self.run.accept_direct(TRUNK, 'fixed')
        self.assertTrue(accepted['accepted'])
        self.assertTrue(accepted['check']['ok'])
        self.assertEqual((self.root / 'main/answer.txt').read_text(), '2\n')
        self.assertEqual(helpers.git(self.root / 'main', 'log', '-1', '--format=%s'), 'swarm version 1: fixed')
        self.assertEqual(self.run.versions()['mode'], 'accept')
        events = [json.loads(x)['type'] for x in (self.root / 'events.jsonl').read_text().splitlines()]
        self.assertIn('accept_rejected', events)
        self.assertIn('version_recorded', events)

    def test_accept_any_line_and_nothing_after_the_deadline(self):
        w = self.worker()
        line = Path(self.run.lines().place(w, 'new:' + w)['directory'])
        (line / 'src/a.py').write_text('x=2\n')
        self.assertTrue(self.run.accept_direct(w, 'branch result')['accepted'])
        self.assertEqual((self.root / 'main/src/a.py').read_text(), 'x=2\n')
        helpers.write_state(self.root, duration=-1)
        self.assertIn('deadline', self.run.accept_direct(TRUNK, 'late')['reason'])

    def test_merge_check_uses_the_task_check(self):
        check = self.run.merge_check()
        tree = helpers.git(self.root / 'lines/trunk', 'rev-parse', 'HEAD^{tree}')
        self.assertTrue(check(tree)['ok'])
        self.assertEqual(Run.__dict__['merge_check'](type('R', (), {'config': {'task': {'check': None}}})()), None)

    def test_submit_needs_a_scorer(self):
        with self.assertRaisesRegex(ValueError, 'no scorer'):
            self.run.submit('main', TRUNK, 'x', 5)


if __name__ == '__main__':
    unittest.main()
