# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Compact controller output: coordinator observe/feedback (compact.board, compact.packet) and the worker `work` view."""
import json
import os
import unittest
from unittest.mock import patch

import helpers
from sol_pi_swarm import compact, prompts
from sol_pi_swarm.coordinator_tools import Adapter
from sol_pi_swarm.lines import TRUNK
from sol_pi_swarm.run import Run

def board_fixture():
    goal = 'G' * 900
    return {'run': 'x', 'elapsed_seconds': 790.4, 'remaining_seconds': 5810.6, 'status': 'running',
            'best': {'version': 3, 'candidate': 'a' * 64, 'line': 'w01', 'commit': 'c' * 40, 'worker': 'w01', 'note': 'N' * 700,
                     'score': 0.8447, 'correct': True, 'summary': 'valid=true final_score=0.8447', 'feedback': 'F' * 3000,
                     'result_path': '/x', 'parent': 'p', 'elapsed_seconds': 18.2, 'tree': 't' * 40},
            'global_summary': {'updated': '2026-10-08T04:27:01', 'retrieve_full_with': 'summary'},
            'candidate_count': 3, 'unaccepted_improvements': [{'id': 'b' * 64, 'worker': 'w02', 'score': 0.85, 'note': 'U' * 500}],
            'usage': {'settled_usd': 8.59, 'by_role_usd': {'coordinator': 1.0}, 'provider_errors': {'provider_rate_limit': 18},
                      'basis': 'T' * 400},
            'research': {'team': {'capacity': 20, 'max_concurrent_workers': 20, 'allocated_workers': 2, 'reserved_invocations': 2,
                                  'available_worker_slots': 18, 'available_invocation_slots': 18, 'idle_ready_workers': 0,
                                  'capacity_semantics': 'S' * 150,
                                  'workers': [{'seq': 1, 'id': 'w00', 'gid': None, 'state': 'ready', 'generation': 'g' * 32},
                                              {'seq': 2, 'id': 'w01', 'gid': None, 'state': 'released', 'generation': None}],
                                  'groups': [{'id': 1, 'name': 'kernels', 'state': 'open'}]},
                         'workers': [{'worker': 'w00', 'group': None, 'lifecycle': 'ready',
                                      'active': {'id': 't6', 'goal': goal, 'baseline': 'a' * 64, 'age_seconds': 790.5, 'checkpoint_in_seconds': 1609.7, 'seconds': 2400},
                                      'next': {'id': 't9', 'goal': goal, 'baseline': 'a' * 64, 'age_seconds': 3.0, 'checkpoint_in_seconds': 0, 'seconds': 600}},
                                     {'worker': 'w01', 'group': None, 'lifecycle': 'released', 'active': None, 'next': None}],
                         'unreviewed_total': 1, 'rule': 'R' * 130}}


class CompactBoard(unittest.TestCase):
    def test_keeps_ids_scores_and_timers(self):
        out = compact.board(board_fixture())
        text = json.dumps(out)
        for needed in ('t6', 't9', 'w00', 'a' * 64, 'b' * 64, '0.8447', 'kernels'):
            self.assertIn(needed, text)
        self.assertEqual((out['elapsed_seconds'], out['remaining_seconds']), (790, 5810))
        self.assertEqual(out['workers'], ['w00 ready active t6 (1609s of 2400s left) next t9 (600s)'])
        self.assertEqual(out['team']['released_workers'], ['w01'])
        self.assertEqual(out['team']['groups'], [{'id': 1, 'name': 'kernels', 'state': 'open'}])
        self.assertNotIn('workers_without_task', out)
        self.assertEqual(out['usage'], {'settled_usd': 8.59, 'provider_errors': {'provider_rate_limit': 18}})
        self.assertEqual(out['unreviewed_total'], 1)
        self.assertEqual(out['global_summary_updated'], '2026-10-08T04:27:01')
        self.assertEqual(out['best']['commit'], 'c' * 12)
        self.assertEqual(out['best']['version'], 3)
        idle = board_fixture()
        idle['research']['workers'][0].update(active=None, next=None, lifecycle='draining')
        self.assertEqual((compact.board(idle)['workers'], compact.board(idle)['workers_without_task']), ([], 'w00 (draining)'))

    def test_drops_long_text(self):
        full = board_fixture()
        out = compact.board(full)
        self.assertLess(len(json.dumps(out)), len(json.dumps(full)) / 4)
        self.assertEqual(len(out['best']['note']), compact.BEST_NOTE_PREVIEW)
        for gone in ('feedback', 'result_path', 'tree', 'parent'):
            self.assertNotIn(gone, out['best'])
        self.assertEqual(len(out['unaccepted_improvements'][0]['note']), 160)
        for gone in ('rule', 'capacity_semantics', 'basis', 'G' * 20):
            self.assertNotIn(gone, json.dumps(out))

    def test_missing_sections_and_grouped_workers(self):
        out = compact.board({'elapsed_seconds': 1.9, 'status': 'running', 'best': {}, 'research': {
            'workers': [{'worker': 'w03', 'group': 2, 'lifecycle': 'ready', 'active': {'id': 't1', 'checkpoint_in_seconds': -5, 'seconds': 60}, 'next': None},
                        {'worker': 'w04', 'group': 2, 'lifecycle': 'ready', 'active': None, 'next': None}]}})
        self.assertEqual(out['workers'], ['w03 g2 ready active t1 (0s of 60s left)'])
        self.assertEqual(out['workers_without_task'], 'w04')
        self.assertEqual(out['best'], {})
        self.assertNotIn('usage', out)
        self.assertNotIn('team', out)

    def test_large_board_shrinks_and_keeps_every_id(self):
        sample = board_fixture()
        busy = [{'worker': f'w{i:02d}', 'group': i % 3, 'lifecycle': 'ready',
                 'active': {'id': f't{i + 10}', 'goal': 'Investigate ' + 'detail ' * 150, 'baseline': None, 'age_seconds': 30.0,
                            'checkpoint_in_seconds': 300.5, 'seconds': 600},
                 'next': None} for i in range(12)]
        sample['research']['workers'] = busy
        out = compact.board(sample)
        self.assertLess(len(json.dumps(out, separators=(',', ':'))), len(json.dumps(sample, indent=2)) * 0.2)
        for w in busy:
            self.assertIn(w['worker'], json.dumps(out))
            self.assertIn(w['active']['id'], json.dumps(out))
        self.assertNotIn('feedback', out['best'])


class CompactPieces(unittest.TestCase):
    def test_invalid_index_rejected(self):
        long = compact.report_fields('x' * (compact.SUMMARY_LIMIT + 50), None)['summary']
        self.assertEqual((len(long), long[-1]), (compact.SUMMARY_LIMIT, '…'))       # cut, the report is not refused
        for bad in ({'summary': '  '}, {'summary': 3}, {'files': ['/etc/passwd']},
                    {'files': ['../w01/a.py']}, {'files': ['src/../../x']}, {'files': ['a'] * (compact.FILES_LIMIT + 1)},
                    {'files': 'a.py'}, {'files': ['']}):
            with self.assertRaises(ValueError, msg=bad):
                compact.report_fields(bad.get('summary'), bad.get('files'))

    def test_valid_index_is_normalized(self):
        self.assertEqual(compact.report_fields(' done: 2% faster ', [' src/a.py ', 'notes.md']),
                         {'summary': 'done: 2% faster', 'files': ['src/a.py', 'notes.md']})
        self.assertEqual(compact.report_fields(None, []), {})
        self.assertEqual(compact.report_fields(None, None), {})

    def test_resolve_files(self):
        self.assertEqual(compact.resolve_files('/run/lines/w00', ['src/a.py', 'b']), ['/run/lines/w00/src/a.py', '/run/lines/w00/b'])

    def test_evaluation_keeps_scores_and_drops_feedback(self):
        ev = {'score': 0.93, 'correct': True, 'reason': None, 'summary': 's' * 900, 'feedback': 'x' * 100000, 'result_path': '/x'}
        out = compact.evaluation(ev)
        self.assertEqual({k: out[k] for k in ('score', 'correct')}, {'score': 0.93, 'correct': True})
        self.assertNotIn('feedback', out)
        self.assertNotIn('reason', out)
        self.assertNotIn('result_path', out)
        self.assertEqual(len(out['summary']), compact.EVALUATION_SUMMARY)
        self.assertIsNone(compact.evaluation(None))

    def test_work_header_drops_best_feedback(self):
        header = {'elapsed_seconds': 10.5, 'remaining_seconds': 7000, 'status': 'running',
                  'best': {'candidate': 'c' * 64, 'worker': 'main', 'score': 0.9, 'summary': 'ok', 'feedback': 'x' * 50000, 'note': 'n'}}
        out = compact.work_header(header)
        self.assertNotIn('feedback', out['best'])
        self.assertEqual(out['best']['score'], 0.9)
        self.assertEqual(out['status'], 'running')
        self.assertEqual(compact.work_header({'best': {}})['best'], {})

    def test_packet_entry(self):
        item = {'receipt': 4, 'task': 't2', 'worker': 'w00', 'outcome': 'done', 'needs_decision': True, 'candidate': None,
                'note': 'n' * 600, 'goal': 'g', 'evaluation': {'correct': True, 'score': 2, 'source_sha256': 'x'}}
        out = compact.entry(item, {'note': 'n' * 900, 'summary': 'one line', 'files': ['/a']})
        self.assertEqual(out['note'], 'n' * compact.NOTE_PREVIEW)
        self.assertTrue(out['note_truncated'])
        self.assertEqual((out['summary'], out['files'], out['evaluation']), ('one line', ['/a'], {'correct': True, 'score': 2}))
        self.assertNotIn('goal', out)


class CompactFeedback(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 3}, 'task': {'time_limit': '1h'}}
    REPO = True

    def setUp(self):
        super().setUp()
        self.run = Run(self.root)
        self.adapter = Adapter(self.run)

    def finish(self, line=None, **index):
        worker = self.worker()
        self.slots.lines.place(worker, line or 'new:' + worker)
        task = self.assign(worker, seconds=60)['id']
        self.start(worker, 'gen-1')
        return worker, task, self.slots.report(worker, task, 'gen-1', 'negative', 'M' * 1200, **index)

    def test_packet_carries_summary_and_files_under_the_work_line(self):
        worker, task, result = self.finish(summary='negative: blocked tiling 2% slower', files=['src/kernel.py', 'notes.md'])
        line = self.root / 'lines' / worker
        self.assertEqual(result['result']['files'], [str(line / 'src/kernel.py'), str(line / 'notes.md')])
        response = self.adapter.call('observe', {})
        note = response['feedback']['notifications'][0]
        self.assertEqual((note['task'], note['worker'], note['summary']), (task, worker, 'negative: blocked tiling 2% slower'))
        self.assertTrue(note['note_truncated'])
        self.assertEqual(len(note['note']), compact.NOTE_PREVIEW)
        self.assertNotIn('goal', note)
        self.assertEqual(note['files'], result['result']['files'])
        full = self.adapter.call('inspect', {'task': task})['result']
        self.assertEqual(full['result']['note'], 'M' * 1200)

    def test_shared_line_files_resolve_to_the_shared_directory(self):
        _, _, result = self.finish(line=TRUNK, files=['solver.py'])
        self.assertEqual(result['result']['files'], [str(self.root / 'lines' / TRUNK / 'solver.py')])

    def test_unplaced_worker_keeps_relative_paths(self):
        worker = self.worker()
        task = self.assign(worker, seconds=60)['id']
        self.start(worker, 'g')
        result = self.slots.report(worker, task, 'g', 'negative', 'note', files=['a.py'])
        self.assertEqual(result['result']['files'], ['a.py'])

    def test_receipts_still_confirm(self):
        self.finish()
        first = self.adapter.call('observe', {})['feedback']
        self.assertEqual(len(first['notifications']), 1)
        self.assertEqual(self.adapter.call('observe', {})['feedback']['notifications'], [])

    def test_observe_view_is_compact_and_lists_work_lines(self):
        worker, task, _ = self.finish(summary='done')
        other = self.worker()
        self.assign(other, 'G' * 900, seconds=600)
        view = self.run.observe_view()
        self.assertEqual(view['workers'], [f'{other} ready next t2 (600s)'])
        self.assertEqual(view['workers_without_task'], worker)
        self.assertEqual({x['name'] for x in view['work_lines']['lines']}, {TRUNK, worker})
        self.assertNotIn('G' * 20, json.dumps(view))
        self.assertNotIn('unreviewed_results', json.dumps(view))
        response = self.adapter.call('observe', {})
        self.assertTrue(response['ok'])
        self.assertEqual(response['result']['work_lines'], view['work_lines'])

    def test_prompts_carry_the_compact_contracts(self):
        contract = prompts.runtime_contract(self.root, self.config)
        self.assertIn('compact_output_contract', contract)
        worker = prompts.worker_prompt(self.root, self.config, 'w00', 1)
        self.assertIn('REPORT INDEX', worker)
        self.assertIn('COMPACT WORK OUTPUT', worker)


class CompactWork(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 8}, 'task': {'time_limit': '1h'}}
    clock_start = 1000.0

    def setUp(self):
        super().setUp()
        self.workers(5)

    def publish(self, worker='w00', note='Measured: case 3 still fails'):
        t = self.assign(worker)
        self.start(worker, 'g' + worker)
        self.slots.report(worker, t['id'], 'g' + worker, 'negative', note)
        return 'e-' + t['id']

    def active(self, worker='w04', goal='Measure the hot path, then ' + 'g' * 900):
        t = self.assign(worker, goal)
        self.start(worker, 'g4')
        return t

    def test_evidence_already_shown_is_listed_by_id(self):
        eid = self.publish()
        first = self.slots.current('w04')['shared_evidence']
        self.assertEqual([x['id'] for x in first['entries']], [eid])
        second = self.slots.current('w04')['shared_evidence']
        self.assertEqual(second['entries'], [])
        self.assertEqual(second['already_shown'], [eid])
        self.assertIn('evidence --id', second['unfold'])
        # Unfolding by ID still returns the full sealed report.
        self.assertEqual(self.slots.evidence.read('w04', eid=eid)['entries'][0]['backing']['report']['note'], 'Measured: case 3 still fails')

    def test_new_evidence_still_appears_after_old_is_shown(self):
        old = self.publish()
        self.slots.current('w04')
        new = self.publish(worker='w01', note='Second observation')
        view = self.slots.current('w04')['shared_evidence']
        self.assertEqual([x['id'] for x in view['entries']], [new])
        self.assertEqual(view['already_shown'], [old])

    def test_task_goal_full_once_then_preview(self):
        t = self.active()
        goal = self.slots.get('main', t['id'])['assignment']['goal']
        first = self.slots.current('w04')['task']
        self.assertEqual(first['goal'], goal)
        second = self.slots.current('w04')['task']
        self.assertNotIn('goal', second)
        self.assertEqual(second['goal_preview'], goal[:compact.GOAL_PREVIEW])
        self.assertEqual(second['id'], t['id'])
        self.assertEqual(second['seconds_to_checkpoint'], 360)
        self.assertTrue(second['goal_truncated'])
        self.assertEqual(second['full_goal'], f"board --task {t['id']}")

    def test_short_goal_has_no_pointer(self):
        self.active(goal='Short goal')
        self.slots.current('w04')
        second = self.slots.current('w04')['task']
        self.assertEqual(second['goal_preview'], 'Short goal')
        self.assertNotIn('full_goal', second)

    def test_idle_worker_view(self):
        view = self.slots.current('w03')
        self.assertIsNone(view['task'])
        self.assertNotIn('work_line', view)
        self.assertIn('No new task is claimed here', view['instruction'])


class WorkView(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 2}, 'task': {'time_limit': '1h'}}
    REPO = True

    def test_work_view_has_header_line_and_task(self):
        run = Run(self.root)
        w = self.worker()
        run.lines().place(w, 'new:' + w)
        run.lines().place('main', TRUNK)
        self.assign(w, 'Short goal')
        self.start(w, 'g')
        helpers.write_json(self.root / 'control/best.json', {'version': 0, 'worker': 'baseline', 'note': 'n' * 500, 'feedback': 'f' * 900})
        view = run.work_view(w)
        self.assertEqual(set(view) >= {'elapsed_seconds', 'remaining_seconds', 'status', 'best', 'task', 'shared_evidence', 'work_line'}, True)
        self.assertEqual(view['work_line'], {'line': w, 'directory': str(self.root / 'lines' / w), 'shared_with': []})
        self.assertNotIn('feedback', view['best'])
        self.assertEqual(view['task']['goal'], 'Short goal')
        with patch.dict(os.environ, {'SWARM_ROLE': 'worker', 'SWARM_WORKER': w}):
            self.assertEqual(run.actor(), w)
        with patch.dict(os.environ, {'SWARM_ROLE': 'coordinator', 'SWARM_WORKER': w}):
            with self.assertRaises(PermissionError):
                run.actor()


if __name__ == '__main__':
    unittest.main()
