# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Report snapshots: every report points to the reporter's committed work line, previews show its summary and snapshot,
and teammates can read (source --evidence) or adopt (adopt --evidence) it without coordinator publication."""
import subprocess
import unittest
from pathlib import Path

import helpers


def head(directory):
    return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=directory, capture_output=True, text=True).stdout.strip()


class Snapshots(helpers.RunCase):
    REPO = True
    PROJECT = {'team': {'max_workers': 4}}
    clock_start = 1000.0

    def setUp(self):
        super().setUp()
        self.a, self.b = self.workers(2)
        self.lines = self.slots.lines
        self.lines.place('main')
        self.da = Path(self.lines.place(self.a, f'new:{self.a}-line')['directory'])
        self.db = Path(self.lines.place(self.b, f'new:{self.b}-line')['directory'])

    def report(self, worker, files, note='measured: 3 more tests pass', summary='tests 12/20 -> 15/20'):
        for name, text in files.items():
            (getattr(self, 'da' if worker == self.a else 'db') / name).write_text(text)
        t = self.assign(worker)
        self.start(worker, 'g' + worker)
        self.slots.report(worker, t['id'], 'g' + worker, 'done', note, summary=summary)
        return 'e-' + t['id']

    def test_report_points_to_the_committed_line_and_previews_show_it(self):
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n'})
        snap = self.slots.evidence.read(self.a, eid=eid)['entries'][0]['backing']['report']['snapshot']
        self.assertEqual(snap['line'], f'{self.a}-line')
        self.assertEqual(snap['commit'], head(self.da))
        preview = self.slots.evidence.read(self.b)['entries'][0]
        self.assertEqual(preview['summary'], 'tests 12/20 -> 15/20')
        self.assertEqual(preview['snapshot']['commit'], snap['commit'])

    def test_source_shows_the_change_and_reads_a_file_at_the_snapshot(self):
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n'})
        (self.da / 'parser.py').write_text('def parse():\n    return 3\n')           # later edits do not change the snapshot
        view = self.slots.source_evidence(self.b, eid)
        self.assertEqual(view['owner'], self.a)
        self.assertIn('parser.py', view['changed_files'])
        self.assertIn('return 2', self.slots.source_evidence(self.b, eid, 'parser.py')['content'])
        with self.store.db() as c:
            self.assertEqual([r[0] for r in c.execute('SELECT action FROM evidence_use WHERE actor=?', (self.b,))], ['source', 'source'])

    def test_adopt_merges_the_snapshot_into_ones_own_line_with_a_backup(self):
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n'})
        (self.db / 'notes.md').write_text('b keeps its own work\n')
        result = self.slots.adopt_evidence(self.b, eid)
        self.assertTrue(result['adopted'])
        self.assertEqual((self.db / 'parser.py').read_text(), 'def parse():\n    return 2\n')
        self.assertEqual((self.db / 'notes.md').read_text(), 'b keeps its own work\n')
        backup = subprocess.run(['git', 'rev-parse', result['backup']], cwd=self.db, capture_output=True, text=True).stdout.strip()
        self.assertEqual(backup, result['previous_head'])

    def test_adopt_only_some_files(self):
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n', 'lexer.py': 'def lex():\n    return []\n'})
        self.assertTrue(self.slots.adopt_evidence(self.b, eid, ['lexer.py'])['adopted'])
        self.assertTrue((self.db / 'lexer.py').exists())
        self.assertFalse((self.db / 'parser.py').exists())

    def test_conflict_leaves_the_line_exactly_as_it_was(self):
        eid = self.report(self.a, {'solver.py': 'def solve():\n    return 2\n'})
        (self.db / 'solver.py').write_text('def solve():\n    return 9\n')
        result = self.slots.adopt_evidence(self.b, eid)
        self.assertFalse(result['adopted'])
        self.assertIn('solver.py', result['conflicts'])
        self.assertEqual((self.db / 'solver.py').read_text(), 'def solve():\n    return 9\n')
        self.assertEqual(head(self.db), result['head'])

    def test_a_pushed_report_still_shows_in_full_at_the_next_work(self):
        """Pushes are mid-task previews; the next `work` (where the worker decides what to do) still lists the report with
        its summary and snapshot instead of only its ID under already_shown."""
        from sol_pi_swarm.inbox import Inbox
        import types
        run = types.SimpleNamespace(root=self.root, store=lambda: self.store, event=lambda *a, **k: None)
        box = Inbox(run, self.b, 'g-' + self.b, self.root / 'control' / 'inbox' / f'{self.b}.json', store=self.store)
        self.clock[0] += 1
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n'})
        self.clock[0] += 60
        self.assertIn(f'Report by {self.a}', '\n'.join(box.poll()))
        self.assign(self.b)
        self.start(self.b, 'g' + self.b)
        view = self.slots.current(self.b)
        entries = {e['id']: e for e in view['shared_evidence']['entries']}
        self.assertNotIn(eid, view['shared_evidence'].get('already_shown', []))
        self.assertIn(eid, entries)
        self.assertEqual(entries[eid]['summary'], 'tests 12/20 -> 15/20')

    def test_an_attached_evaluation_output_is_kept_flagged_and_unfoldable(self):
        (self.da / 'eval-out.txt').write_text('round2-codegen 6/8\n' + 'x' * 20000 + '\nTOTAL 41/48\n')
        t = self.assign(self.a)
        self.start(self.a, 'g' + self.a)
        self.slots.report(self.a, t['id'], 'g' + self.a, 'done', 'measured', summary='41/48', result='eval-out.txt')
        eid = 'e-' + t['id']
        preview = self.slots.evidence.read(self.b)['entries'][0]
        self.assertEqual(preview['result_attached']['path'], 'eval-out.txt')
        out = self.slots.evidence.read(self.b, eid=eid)['entries'][0]['backing']['report']['result_output']
        self.assertTrue(out['truncated'])
        self.assertTrue(out['text'].startswith('round2-codegen 6/8'))
        self.assertTrue(out['text'].rstrip().endswith('TOTAL 41/48'))
        t2 = self.assign(self.a)
        self.start(self.a, 'g2' + self.a)
        with self.assertRaisesRegex(ValueError, 'inside your work line'):
            self.slots.report(self.a, t2['id'], 'g2' + self.a, 'done', 'x', result='/etc/hosts')

    def test_unknown_or_snapshotless_evidence_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'Unknown evidence ID'):
            self.slots.source_evidence(self.b, 'e-t999')


class OwnEvidenceSnapshots(Snapshots):
    PROJECT = {'team': {'max_workers': 4, 'shared_evidence': 'own'}}

    def test_report_points_to_the_committed_line_and_previews_show_it(self):
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n'})
        self.assertEqual(self.slots.evidence.read(self.b)['entries'], [])
        self.assertEqual(self.slots.evidence.read(self.a)['entries'][0]['id'], eid)

    def test_source_shows_the_change_and_reads_a_file_at_the_snapshot(self):
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n'})
        with self.assertRaisesRegex(ValueError, 'Unknown evidence ID'):
            self.slots.source_evidence(self.b, eid)
        self.assertIn('parser.py', self.slots.source_evidence(self.a, eid)['changed_files'])

    def test_adopt_merges_the_snapshot_into_ones_own_line_with_a_backup(self):
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n'})
        with self.assertRaisesRegex(ValueError, 'Unknown evidence ID'):
            self.slots.adopt_evidence(self.b, eid)

    test_adopt_only_some_files = test_conflict_leaves_the_line_exactly_as_it_was = None
    test_an_attached_evaluation_output_is_kept_flagged_and_unfoldable = None

    def test_a_pushed_report_still_shows_in_full_at_the_next_work(self):
        from sol_pi_swarm.inbox import Inbox
        import types
        run = types.SimpleNamespace(root=self.root, store=lambda: self.store, event=lambda *a, **k: None)
        box = Inbox(run, self.b, 'g-' + self.b, self.root / 'control' / 'inbox' / f'{self.b}.json', store=self.store)
        self.clock[0] += 1
        eid = self.report(self.a, {'parser.py': 'def parse():\n    return 2\n'})
        self.clock[0] += 60
        self.assertNotIn('Report by', '\n'.join(box.poll()))
        self.assign(self.b)
        self.start(self.b, 'g' + self.b)
        self.assertNotIn(eid, {e['id'] for e in self.slots.current(self.b)['shared_evidence']['entries']})


if __name__ == '__main__':
    unittest.main()
