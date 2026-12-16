# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Dynamic team lifecycle (team.py) and the one-active/one-next task slots (slots.py)."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor

import helpers
from sol_pi_swarm.slots import dispatch_fields


class DynamicTeam(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 3, 'max_concurrent': 2}, 'task': {'time_limit': 2000}}
    clock_start = 1000.0

    def test_empty_roster_arbitrary_group_sizes_and_ungrouped_workers(self):
        self.assertEqual(self.slots.board()['workers'], [])
        g = self.op('create_group', name='question')['group']
        a, b, c = self.worker(g), self.worker(g), self.worker()
        self.assertEqual((a, b, c), ('w00', 'w01', 'w02'))
        self.assertEqual(self.store.actor(a), self.store.actor(b))
        self.assertNotEqual(self.store.actor(a), self.store.actor(c))
        self.assertIsNone(self.store.actor('main'))
        with self.assertRaises(PermissionError):
            self.store.actor('w99')
        # A group note reaches the rest of the group, not the sender; with the default team.knowledge_scope a targeted
        # note may cross groups (tests/test_inbox.py covers "group", where it may not).
        self.assertEqual(self.store.note(a, 'read this')['recipients'], [b])
        self.assertEqual(self.store.note(a, 'across groups', c)['recipients'], [c])
        with self.assertRaises(PermissionError):
            self.store.note('main', 'coordinators publish summaries')

    def test_retry_replays_original_receipt_and_conflicting_retry_fails(self):
        x = self.team.operate('main', 'create_worker', 'retry')
        self.assertEqual(x, self.team.operate('main', 'create_worker', 'retry'))
        self.assertEqual(len(self.team.snapshot()['workers']), 1)
        with self.assertRaisesRegex(ValueError, 'request_id already used'):
            self.team.operate('main', 'create_group', 'retry', name='other')
        with self.assertRaises(PermissionError):
            self.team.operate(x['worker'], 'create_worker', 'unauthorized')
        with self.assertRaisesRegex(ValueError, 'Unknown team operation'):
            self.team.operate('main', 'create_worker', 'extra-field', name='x')
        with self.assertRaisesRegex(ValueError, 'Unknown or closed group'):
            self.team.operate('main', 'create_worker', 'bad-group', group=99)

    def test_concurrent_creation_respects_capacity(self):
        def create(i):
            try:
                return self.team.operate('main', 'create_worker', str(i))
            except RuntimeError:
                return None
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(create, range(24)))
        self.assertEqual(sum(r is not None for r in results), 3)
        self.assertEqual(len({r['worker'] for r in results if r}), 3)

    def test_stop_does_not_release_capacity_before_process_exit(self):
        workers = self.workers(3)
        tasks = [self.assign(w) for w in workers]
        self.start(workers[0], 'g0')
        self.start(workers[1], 'g1')
        self.op('release', worker=workers[0], reason='done with direction')
        self.assertEqual(self.team.state(workers[0]), 'releasing')
        self.assertIsNone(self.start(workers[2], 'g2'))                  # concurrency still reserved
        with self.assertRaises(RuntimeError):
            self.worker()                                                # capacity still reserved
        self.assertFalse(self.team.acknowledge_exit(workers[0], 'stale'))
        self.slots.checkpoint(workers[0], tasks[0]['id'], 'g0', 'Stopped; work preserved')
        self.assertTrue(self.team.acknowledge_exit(workers[0], 'g0'))
        self.assertEqual(self.team.state(workers[0]), 'released')
        self.assertIsNotNone(self.start(workers[2], 'g2'))
        self.assertNotEqual(self.worker(), workers[0])                   # released IDs are never recycled
        history = self.team.audit()
        self.assertTrue(history['capacity_history_respected'])
        self.assertTrue(history['concurrency_history_respected'])
        self.assertTrue(history['task_group_provenance_preserved'])
        self.assertEqual(history['peak_concurrent_workers'], 2)

    def test_capacity_telemetry_keeps_stopping_invocations_reserved(self):
        a, b, c = self.workers(3)
        task = self.assign(a)
        for w in (b, c):
            self.assign(w)
        self.start(a, 'a')
        self.start(b, 'b')
        snap = self.team.snapshot()
        self.assertEqual((snap['available_worker_slots'], snap['available_invocation_slots']), (0, 0))
        self.op('release', worker=a, reason='finished direction')
        self.assertEqual(self.team.snapshot()['available_invocation_slots'], 0)
        self.slots.checkpoint(a, task['id'], 'a', 'Work retained')
        self.team.acknowledge_exit(a, 'a')
        snap = self.team.snapshot()
        self.assertEqual((snap['available_worker_slots'], snap['available_invocation_slots']), (1, 1))
        self.assertEqual(snap['idle_ready_workers'], 1)

    def test_handoff_drains_cancels_pending_and_can_resume(self):
        w = self.worker()
        active = self.assign(w)
        self.start(w, 'g')
        pending = self.assign(w, 'Next question', 30)
        self.op('handoff', worker=w, reason='Reconsider direction')
        self.assertEqual(self.team.state(w), 'draining')
        self.assertEqual(self.slots.state(pending['id']), 'cancelled')
        self.assertEqual(self.slots.state(active['id']), 'leased')
        updates = self.slots.current(w)['peer_updates']
        self.assertTrue(any(x['kind'] == 'handoff' and x['data']['reason'] == 'Reconsider direction' for x in updates))
        with self.assertRaises(RuntimeError):
            self.op('resume', worker=w)
        self.slots.report(w, active['id'], 'g', 'negative', 'No effect under these conditions')
        self.team.acknowledge_exit(w, 'g')
        self.assertEqual(self.team.state(w), 'stopped')
        self.op('resume', worker=w)
        self.assertEqual(self.team.state(w), 'ready')

    def test_stop_of_an_idle_worker_takes_effect_at_once(self):
        w = self.worker()
        self.assign(w)
        self.assertEqual(self.op('stop', worker=w, reason='Pause')['state'], 'stopped')
        self.assertEqual(self.slots.board()['workers'][0]['next'], None)          # pending work never silently resumes
        self.op('resume', worker=w)
        self.assertEqual(self.op('release', worker=w, reason='Retire')['state'], 'released')
        with self.assertRaisesRegex(RuntimeError, 'immutable'):
            self.op('resume', worker=w)

    def test_move_preserves_historical_group_and_global_evidence(self):
        g = self.op('create_group', name='old')['group']
        w = self.worker(g)
        task = self.assign(w)
        self.start(w, 'g')
        with self.assertRaises(RuntimeError):
            self.op('move', worker=w, group=None)
        with self.assertRaisesRegex(RuntimeError, 'Move or release members'):
            self.op('close_group', group=g)
        self.slots.report(w, task['id'], 'g', 'negative', 'Qualified finding worth retaining')
        self.team.acknowledge_exit(w, 'g')
        self.op('move', worker=w, group=None)
        self.op('close_group', group=g)
        self.op('release', worker=w, reason='Retire')
        reader = self.worker()
        item = self.slots.evidence.read(reader, eid='e-' + task['id'])['entries'][0]
        self.assertEqual(item['backing']['assignment']['group'], g)
        self.assertEqual(item['owner'], w)
        with self.assertRaises(RuntimeError):
            self.assign(w)
        with self.assertRaises(RuntimeError):
            self.op('resume', worker=w)
        with self.assertRaisesRegex(ValueError, 'Unknown or closed group'):
            self.worker(g)

    def test_allowance_is_coordinator_choice_clamped_by_global_deadline(self):
        w = self.worker()
        self.assign(w, seconds=1200)
        task = self.slots.start(w, 'g', 1040)
        self.assertEqual(task['deadline_at'], 1040)
        self.assertEqual(task['checkpoint_at'], 1040)
        self.assertEqual(task['started_at'], 1000)
        w2 = self.worker()
        self.assign(w2, seconds=30)
        task = self.slots.start(w2, 'g2', 5000)
        self.assertEqual((task['checkpoint_at'], task['deadline_at']), (1030, 1090))

    def test_start_after_the_deadline_releases_the_reservation(self):
        w = self.worker()
        task = self.assign(w)
        self.assertIsNone(self.slots.start(w, 'late', 1000))
        self.assertEqual(self.slots.state(task['id']), 'pending')
        self.assertEqual(self.team.snapshot()['reserved_invocations'], 0)
        self.assertIsNotNone(self.slots.start(w, 'next', 2000))

    def test_cancel_fences_stale_result_and_retains_concurrency_until_exit(self):
        w = self.worker()
        task = self.assign(w)
        self.start(w, 'old')
        self.assertEqual(self.slots.cancel('main', task['id'], 'Changed input')['state'], 'cancelled')
        self.assertTrue(self.slots.cancel('main', task['id'], 'again')['unchanged'])
        next_task = self.assign(w)
        self.assertIsNone(self.start(w, 'new'))
        with self.assertRaises(PermissionError):
            self.slots.report(w, task['id'], 'old', 'done', 'late')
        self.team.acknowledge_exit(w, 'old')
        self.assertEqual(self.start(w, 'new')['id'], next_task['id'])

    def test_recovery_checkpoints_dangling_invocations_without_losing_reports(self):
        w = self.worker()
        task = self.assign(w)
        self.start(w, 'crashed')
        self.op('release', worker=w, reason='Retire after exit')
        self.team.recover(self.slots)
        self.assertEqual(self.slots.state(task['id']), 'checkpoint')
        self.assertEqual(self.team.state(w), 'released')
        self.assertTrue(self.slots.get('main', task['id'])['result']['automatic'])
        self.assertTrue(self.team.audit()['no_reserved_invocations'])


class SlotRules(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 8}, 'task': {'time_limit': 2000}}
    clock_start = 1000.0

    def setUp(self):
        super().setUp()
        self.workers(2)

    def test_latest_pending_replaces_old_not_queue_growth(self):
        old = self.assign('w00')
        new = self.assign('w00', 'Different question')
        self.assertEqual(self.slots.state(old['id']), 'superseded')
        self.assertEqual(self.slots.board()['workers'][0]['next']['id'], new['id'])

    def test_assign_retry_is_idempotent_while_pending(self):
        a = self.assign('w00')
        again = self.assign('w00')
        self.assertEqual(a['id'], again['id'])
        self.assertTrue(again['duplicate'])

    def test_new_assignment_does_not_implicitly_cancel_active(self):
        a = self.assign('w00')
        self.start('w00', 'gen1')
        b = self.assign('w00', 'Next step')
        board = self.slots.board()['workers'][0]
        self.assertEqual(board['active']['id'], a['id'])
        self.assertEqual(board['next']['id'], b['id'])
        with self.assertRaisesRegex(RuntimeError, 'hand off'):
            self.slots.start('w00', 'gen2', 5000)

    def test_report_closes_exact_task_and_exposes_receipt(self):
        a = self.assign('w00')
        self.start('w00', 'gen1')
        self.slots.report('w00', a['id'], 'gen1', 'done', 'Evidence in local note; no measured candidate', needs_decision=True)
        self.assertEqual(self.slots.state(a['id']), 'done')
        self.assertEqual(self.slots.board()['unreviewed_total'], 1)
        self.slots.review('main', a['id'], 'followup', 'Assign a discriminating test next')
        self.assertEqual(self.slots.board()['unreviewed_total'], 0)
        self.assertTrue(self.slots.review('main', a['id'], 'reject', 'second review')['unchanged'])
        self.assertIsNone(self.start('w00', 'gen2'))                          # nothing pending

    def test_cancelled_report_cannot_complete_replacement(self):
        old = self.assign('w00')
        self.start('w00', 'old')
        self.slots.cancel('main', old['id'], 'Obsolete assumption')
        self.team.acknowledge_exit('w00', 'old')
        new = self.assign('w00', 'Replacement')
        self.start('w00', 'new')
        with self.assertRaises(PermissionError):
            self.slots.report('w00', old['id'], 'old', 'done', 'late result')
        with self.assertRaises(PermissionError):
            self.slots.report('w00', new['id'], 'old', 'done', 'wrong generation')

    def test_only_the_coordinator_assigns_reviews_and_cancels(self):
        a = self.assign('w00')
        with self.assertRaises(PermissionError):
            self.slots.assign('w01', 'w00', 'peer assignment')
        with self.assertRaises(PermissionError):
            self.slots.cancel('w01', a['id'], 'no')
        with self.assertRaises(PermissionError):
            self.slots.review('w01', a['id'], 'accept', 'no')
        with self.assertRaisesRegex(ValueError, 'Assign to a worker'):
            self.slots.assign('main', 'main', 'self assignment')

    def test_assignment_validation(self):
        for kwargs in ({'seconds': 0}, {'seconds': 2001}, {'seconds': 1.5}):
            with self.assertRaisesRegex(ValueError, 'allowance', msg=kwargs):
                self.assign('w00', **kwargs)
        with self.assertRaisesRegex(ValueError, 'task contract'):
            self.assign('w00', ' ')
        with self.assertRaisesRegex(ValueError, 'four'):
            self.assign('w00', findings=['a', 'b', 'c', 'd', 'e'])
        with self.assertRaisesRegex(ValueError, 'Unknown finding'):
            self.assign('w00', findings=['missing'])
        # The default allowance is the whole run.
        self.assertEqual(self.slots.assign('main', 'w00', 'Unbounded')['seconds'], 2000)

    def test_baseline_needs_a_scorer(self):
        with self.assertRaisesRegex(ValueError, 'no scorer'):
            self.assign('w00', baseline='a' * 64)
        a = self.assign('w00')
        self.start('w00', 'g')
        with self.assertRaisesRegex(ValueError, 'no scorer'):
            self.slots.report('w00', a['id'], 'g', 'done', 'With a candidate', candidate='b' * 64)

    def test_report_validation(self):
        a = self.assign('w00')
        self.start('w00', 'g')
        with self.assertRaisesRegex(ValueError, 'Invalid outcome'):
            self.slots.report('w00', a['id'], 'g', 'great', 'x')
        with self.assertRaisesRegex(ValueError, 'needs_decision'):
            self.slots.report('w00', a['id'], 'g', 'done', 'x', needs_decision='yes')
        with self.assertRaises(ValueError):
            self.slots.report('w00', a['id'], 'g', 'done', 'n' * 1601)
        self.assertEqual(self.slots.state(a['id']), 'leased')

    def test_worker_reads_own_and_group_tasks_only(self):
        a = self.assign('w00')
        self.assertEqual(self.slots.get('w00', a['id'])['worker'], 'w00')
        with self.assertRaises(PermissionError):
            self.slots.get('w01', a['id'])
        with self.assertRaisesRegex(ValueError, 'Unknown task'):
            self.slots.get('main', 't999')

    def test_board_lists_active_next_and_feedback(self):
        a = self.assign('w00', 'G' * 400)
        self.start('w00', 'g')
        board = self.slots.board()
        entry = board['workers'][0]
        self.assertEqual((entry['worker'], entry['lifecycle'], entry['active']['id']), ('w00', 'ready', a['id']))
        self.assertEqual(len(entry['active']['goal']), 260)
        self.assertEqual(entry['active']['checkpoint_in_seconds'], 360)
        self.assertIn('feedback', board)
        self.assertEqual(board['team']['capacity'], 8)


class DispatchFields(unittest.TestCase):
    def test_fields_per_mode(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            plain = helpers.resolve(project)
            scored = helpers.resolve(project, {'evaluation': {'command': 'true'}})
            tuples = helpers.resolve(project, {'team': {'task_models': ['luna']}, 'features': {'task_models': True}})
        self.assertEqual(dispatch_fields(plain), {'worker', 'goal', 'seconds', 'line', 'source_line'})
        self.assertEqual(dispatch_fields(scored), {'worker', 'goal', 'seconds', 'line', 'source_line', 'baseline'})
        self.assertEqual(dispatch_fields(tuples), {'worker', 'goal', 'seconds', 'line', 'source_line', 'context', 'tools', 'model'})
        self.assertEqual(json.loads(json.dumps(sorted(dispatch_fields(plain)))), sorted(dispatch_fields(plain)))


if __name__ == '__main__':
    unittest.main()
