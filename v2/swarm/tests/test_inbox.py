# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Team-wide sharing (store.note, store._visible with team.knowledge_scope) and team updates pushed to working
workers (inbox.py)."""
import json
import types
import unittest

import helpers
from sol_pi_swarm import inbox as inbox_module
from sol_pi_swarm.inbox import Inbox
from sol_pi_swarm.util import write_json


class SharingCase(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 4}, 'evaluation': {'command': 'true'}}
    clock_start = 1000.0

    def setUp(self):
        super().setUp()
        self.base = helpers.fake_baseline(self.root)
        self.events = []
        self.run = types.SimpleNamespace(root=self.root, store=lambda: self.store,
                                         event=lambda kind, **data: self.events.append((kind, data)))

    def tick(self, seconds=inbox_module.PUSH_SECONDS):
        self.clock[0] += seconds

    def record(self, worker, score, label, claim='a measured claim'):
        cid = helpers.fake_candidate(self.root, worker, score, label=label)
        self.store.ingest(worker, cid, self.base)
        return self.store.discover(worker, {'candidate': cid, 'baseline': self.base, 'mechanism': label,
                                            'conditions': 'on the stated baseline', 'claim': claim})


class TeamScope(SharingCase):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = self.workers(3)

    def inbox(self, worker):
        return Inbox(self.run, worker, 'g-' + worker, self.root / 'control' / 'inbox' / f'{worker}.json', store=self.store)

    def test_an_ungrouped_note_reaches_every_teammate_but_not_the_sender(self):
        self.assertEqual(sorted(self.store.note(self.a, 'the scorer penalizes runtime')['recipients']), sorted([self.b, self.c]))
        self.assertEqual(self.store.note(self.a, 'only for you', target=self.c)['recipients'], [self.c])
        with self.assertRaises(ValueError):
            self.store.note(self.a, 'nobody', target='w99')

    def test_findings_are_visible_to_the_whole_team(self):
        finding = self.record(self.a, 5.0, 'cache')
        self.assertIn(finding['id'], [x['id'] for x in self.store.search(self.c)['items']])

    def test_teammates_updates_are_pushed_once(self):
        box = self.inbox(self.b)
        self.tick(1)
        self.store.note(self.a, 'judge timeout is 20 s per case')
        self.record(self.a, 7.0, 'fastpath', claim='halving the time budget doubled the score')
        write_json(self.root / 'control' / 'global-summary.json', {'summary': 'Focus on runtime first', 'updated': 't1'})
        write_json(self.root / 'control' / 'best.json', {'version': 1, 'line': 'fast', 'worker': self.a, 'score': 7.0, 'note': 'fast path'})
        self.assertEqual(box.poll(), [])  # throttled: within PUSH_SECONDS of the invocation start
        self.tick()
        text = '\n'.join(box.poll())
        for expected in ('judge timeout', 'halving the time budget', f'{self.a} line trunk: score 7.0', 'Focus on runtime', 'version 1'):
            self.assertIn(expected, text)
        items = json.loads(box.path.read_text())['items']
        self.assertEqual([i['seq'] for i in items], list(range(1, len(items) + 1)))
        self.tick()
        self.assertEqual(box.poll(), [])
        self.assertEqual(self.events[0][0], 'team_updates_pushed')
        box.close()
        self.assertFalse(box.path.exists())

    def test_own_items_and_earlier_history_are_not_pushed(self):
        self.record(self.b, 3.0, 'before')
        box = self.inbox(self.b)
        self.tick()
        self.record(self.b, 4.0, 'mine')
        self.tick()
        self.assertEqual(box.poll(), [])

    def test_reports_arrive_as_previews(self):
        box = self.inbox(self.b)
        task = self.assign(self.a, baseline=self.base)
        self.start(self.a, 'ga')
        self.tick(1)
        self.slots.report(self.a, task['id'], 'ga', 'negative', 'Compaction does not pay for its time on any case')
        self.tick()
        text = '\n'.join(box.poll())
        self.assertIn(f'Report by {self.a}', text)
        self.assertIn('does not pay for its time', text)
        with self.store.db() as c:
            self.assertEqual(c.execute("SELECT action FROM evidence_use WHERE actor=?", (self.b,)).fetchone()[0], 'pushed')


class GroupedTeam(SharingCase):
    def test_a_grouped_note_goes_to_the_group_and_can_target_anyone(self):
        g1 = self.op('create_group', name='a')['group']
        a, b = self.worker(g1), self.worker(g1)
        c = self.worker()
        self.assertEqual(self.store.note(a, 'group news')['recipients'], [b])
        self.assertEqual(self.store.note(a, 'cross-group', target=c)['recipients'], [c])

    def test_a_lone_worker_cannot_note_itself(self):
        a = self.worker()
        with self.assertRaisesRegex(ValueError, 'No other active worker'):
            self.store.note(a, 'hello?')


class GroupScope(SharingCase):
    PROJECT = {'team': {'max_workers': 4, 'knowledge_scope': 'group'}, 'evaluation': {'command': 'true'}}

    def test_findings_and_notes_stay_in_the_group(self):
        g1 = self.op('create_group', name='a')['group']
        g2 = self.op('create_group', name='b')['group']
        a, b, c = self.worker(g1), self.worker(g1), self.worker(g2)
        finding = self.record(a, 5.0, 'cache')
        self.assertEqual([x['id'] for x in self.store.search(b)['items'] if x['mechanism'] == 'cache'], [finding['id']])
        self.assertEqual(self.store.search(c)['items'], [])
        self.assertEqual(self.store.note(a, 'group only')['recipients'], [b])
        with self.assertRaises(PermissionError):
            self.store.note(a, 'cross-group', target=c)


class OwnEvidence(SharingCase):
    PROJECT = {'team': {'max_workers': 4, 'shared_evidence': 'own'}, 'evaluation': {'command': 'true'}}

    def test_teammates_reports_are_not_pushed_but_notes_are(self):
        a, b = self.workers(2)
        box = Inbox(self.run, b, 'g-' + b, self.root / 'control' / 'inbox' / f'{b}.json', store=self.store)
        task = self.assign(a, baseline=self.base)
        self.start(a, 'ga')
        self.tick(1)
        self.slots.report(a, task['id'], 'ga', 'negative', 'Compaction does not pay for its time on any case')
        self.store.note(a, 'try the other layout')
        self.tick()
        text = '\n'.join(box.poll())
        self.assertNotIn('Report by', text)
        self.assertNotIn('does not pay for its time', text)
        self.assertIn('try the other layout', text)
        with self.store.db() as c:
            self.assertIsNone(c.execute("SELECT action FROM evidence_use WHERE actor=?", (b,)).fetchone())


class NotesOff(SharingCase):
    PROJECT = {'team': {'max_workers': 4, 'worker_notes': False, 'push_updates': False, 'knowledge_scope': 'group'},
               'evaluation': {'command': 'true'}}

    def test_workers_cannot_send_notes(self):
        a, b = self.workers(2)
        with self.assertRaisesRegex(PermissionError, 'Notes between workers are off'):
            self.store.note(a, 'try the other layout')
        with self.assertRaisesRegex(PermissionError, 'Notes between workers are off'):
            self.store.note(a, 'targeted', target=b)
        with self.store.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM deliveries WHERE kind='note'").fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
