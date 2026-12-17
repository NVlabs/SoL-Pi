# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Work lines: shared/branch placement, merge with conflict and check rollback, dependency seeding and the shared-line limit."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

import helpers
from sol_pi_swarm import lines as lines_module
from sol_pi_swarm.lines import TRUNK, Lines, seed_untracked


def lines_config(limit=4):
    return {'team': {'shared_line_limit': limit}}


def make_lines(root, limit=4, files=None):
    helpers.seed_repo(root, files, branch='experiment-main')
    return Lines(root, lines_config(limit))


def head(directory):
    return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=directory, capture_output=True, text=True).stdout.strip()


def status(directory, *extra):
    return subprocess.run(['git', 'status', '--porcelain', *extra], cwd=directory, capture_output=True, text=True).stdout


class LinesCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.lines = make_lines(self.root)


class Placement(LinesCase):
    def test_trunk_is_cloned_from_main_and_idempotent(self):
        first = self.lines.ensure_trunk()
        second = self.lines.ensure_trunk()
        self.assertEqual(first['head'], second['head'])
        self.assertEqual(first['state'], 'open')
        self.assertEqual((self.root / 'lines/trunk/solver.py').read_text(), 'def solve():\n    return 1\n')
        branch = subprocess.run(['git', 'branch', '--show-current'], cwd=self.root / 'lines/trunk', capture_output=True, text=True).stdout.strip()
        self.assertEqual(branch, TRUNK)

    def test_trunk_is_created_on_first_use(self):
        fresh = Path(tempfile.mkdtemp(dir=self.root))
        helpers.git_repo(fresh / 'main', branch='experiment-main')
        (fresh / 'control').mkdir()
        lines = Lines(fresh, lines_config())
        self.assertEqual(lines.overview()['lines'], [])
        entry = lines.place('main')
        self.assertEqual(entry['line'], TRUNK)
        self.assertEqual(lines.overview()['lines'][0]['head'], head(fresh / 'main')[:12])
        self.assertEqual((fresh / 'lines/trunk/notes.md').read_text(), 'starter\n')

    def test_shared_line_edits_are_visible_to_every_member(self):
        a = self.lines.place('main')
        b = self.lines.place('w00', TRUNK)
        self.assertEqual(a['directory'], b['directory'])
        Path(a['directory'], 'solver.py').write_text('def solve():\n    return 2\n')
        self.assertIn('return 2', Path(b['directory'], 'solver.py').read_text())
        self.assertEqual(b['members'], ['main', 'w00'])
        self.assertEqual(self.lines.directory('w00'), self.root / 'lines' / TRUNK)
        self.assertIsNone(self.lines.directory('w09'))

    def test_branch_is_independent_until_merged(self):
        self.lines.place('main')
        branch = self.lines.place('w01', 'new:fast-path')
        Path(branch['directory'], 'solver.py').write_text('def solve():\n    return 3\n')
        self.assertIn('return 1', (self.root / 'lines/trunk/solver.py').read_text())
        result = self.lines.merge('fast-path', TRUNK)
        self.assertTrue(result['merged'])
        self.assertEqual(result['members_notified'], ['main'])
        self.assertIn('return 3', (self.root / 'lines/trunk/solver.py').read_text())

    def test_branch_from_another_line_includes_its_uncommitted_edits(self):
        source = Path(self.lines.place('w00', 'new:alpha')['directory'])
        (source / 'solver.py').write_text('def solve():\n    return 7\n')
        derived = Path(self.lines.place('w01', 'new:beta', source='alpha')['directory'])
        self.assertIn('return 7', (derived / 'solver.py').read_text())
        self.assertEqual({x['name']: x['parent'] for x in self.lines.overview()['lines']}, {'trunk': None, 'alpha': 'trunk', 'beta': 'alpha'})
        with self.assertRaisesRegex(ValueError, 'Unknown source line'):
            self.lines.place('w02', 'new:gamma', source='missing')

    def test_shared_limit_refuses_and_names_members(self):
        lines = Lines(self.root, lines_config(2))
        lines.place('main')
        lines.place('w00', TRUNK)
        with self.assertRaisesRegex(ValueError, r'shared limit is 2.*main, w00|main, w00.*shared limit is 2'):
            lines.place('w01', TRUNK)
        # An actor already on the line can be placed there again.
        self.assertEqual(lines.place('w00', TRUNK)['line'], TRUNK)

    def test_moving_to_another_line_leaves_the_old_one(self):
        self.lines.place('w00', TRUNK)
        self.lines.place('w00', 'new:alpha')
        members = {x['name']: x['members'] for x in self.lines.overview()['lines']}
        self.assertEqual(members, {'trunk': [], 'alpha': ['w00']})
        # Without a line the actor stays where it is.
        self.assertEqual(self.lines.place('w00')['line'], 'alpha')
        self.lines.leave('w00')
        self.assertIsNone(self.lines.directory('w00'))

    def test_invalid_names_and_new_on_an_existing_name_joins(self):
        with self.assertRaises(ValueError):
            self.lines.place('w00', 'new:Bad Name')
        first = self.lines.place('w00', 'new:alpha')
        # Several entries of one dispatch all asked for new:alpha; the first creates it, the rest join it.
        second = self.lines.place('w01', 'new:alpha')
        self.assertEqual(second['line'], 'alpha')
        self.assertEqual(second['directory'], first['directory'])
        self.assertEqual(second['members'], ['w00', 'w01'])
        with unittest.mock.patch.object(lines_module, 'JOIN_WAIT', 0):
            with self.assertRaisesRegex(ValueError, 'Unknown line'):
                self.lines.place('w02', 'missing')

    def test_check_request_validates_dispatch_fields(self):
        self.lines.check_request(None)
        self.lines.check_request('trunk')
        self.lines.check_request('new:merge_search', 'trunk')
        for line, source in (('new:Bad Name', None), ('new:9lives', None), (7, None), ('new:ok', 3)):
            with self.assertRaises(ValueError, msg=(line, source)):
                self.lines.check_request(line, source)

    def test_join_waits_for_a_line_created_by_the_same_dispatch(self):
        # w02 starts before w00 has created 'dev': it waits for the creator instead of failing.
        self.lines.place('main')
        result = {}
        joiner = threading.Thread(target=lambda: result.update(self.lines.place('w02', 'dev')))
        joiner.start()
        time.sleep(1.2)
        self.lines.place('w00', 'new:dev')
        joiner.join(timeout=30)
        self.assertEqual(result.get('line'), 'dev')
        self.assertEqual(sorted(result['members']), ['w00', 'w02'])

    def test_line_of_maps_paths_to_lines(self):
        alpha = Path(self.lines.place('w00', 'new:alpha')['directory'])
        self.assertEqual(self.lines.line_of(alpha / 'solver.py'), 'alpha')
        self.assertEqual(self.lines.line_of(self.root / 'lines' / TRUNK), TRUNK)
        self.assertIsNone(self.lines.line_of(self.root / 'main'))


class UntrackedDependencies(unittest.TestCase):
    """Lines get the git-ignored build dependencies of the project (e.g. Lean .lake/mathlib); a tool deleting
    them in one line must not affect the template or other lines."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        helpers.git_repo(self.root / 'main', {'Main.lean': 'theorem t : True := trivial\n', '.gitignore': '.lake/\ntarget/\n'})
        template = self.root / 'worker-template'
        (template / '.lake/packages/mathlib/Mathlib').mkdir(parents=True)
        (template / 'Main.lean').write_text('theorem t : True := trivial\n')
        (template / '.gitignore').write_text('.lake/\ntarget/\n')
        self.big = template / '.lake/packages/mathlib/Mathlib/Basic.olean'
        self.big.write_bytes(b'x' * 4096)
        self.big.chmod(0o444)
        (template / '.lake/packages/mathlib/lake-manifest.json').write_text('{}')
        (template / '.lake/packages/mathlib/link').symlink_to('Mathlib')
        (template / '.pi').mkdir()
        (template / '.pi/settings.json').write_text('{}')
        (self.root / 'control').mkdir()
        self.lines = Lines(self.root, lines_config())

    def tearDown(self):
        self.big.chmod(0o644)

    def test_trunk_and_branches_get_ignored_dependencies(self):
        self.lines.place('main')
        branch = Path(self.lines.place('w00', 'new:alpha')['directory'])
        for line in (self.root / 'lines/trunk', branch):
            olean = line / '.lake/packages/mathlib/Mathlib/Basic.olean'
            self.assertTrue(olean.exists(), line)
            self.assertEqual(os.stat(olean).st_ino, os.stat(self.big).st_ino)       # read-only: hard link
            manifest = line / '.lake/packages/mathlib/lake-manifest.json'
            self.assertNotEqual(os.stat(manifest).st_ino, os.stat(self.big.parent.parent / 'lake-manifest.json').st_ino)  # writable: copy
            self.assertTrue((line / '.lake/packages/mathlib/link').is_symlink())
            self.assertFalse((line / '.pi/settings.json').exists())                   # never seeded from the template
            self.assertEqual(status(line), '')                                        # ignored: not committed or merged

    def test_deleting_a_dependency_in_one_line_leaves_template_and_other_lines(self):
        self.lines.place('main')
        a = Path(self.lines.place('w00', 'new:alpha')['directory'])
        b = Path(self.lines.place('w01', 'new:beta')['directory'])
        shutil.rmtree(a / '.lake/packages/mathlib')
        self.assertTrue(self.big.exists())
        self.assertTrue((b / '.lake/packages/mathlib/Mathlib/Basic.olean').exists())
        self.assertTrue((self.root / 'lines/trunk/.lake/packages/mathlib/Mathlib/Basic.olean').exists())

    def test_merge_does_not_carry_ignored_dependencies(self):
        self.lines.place('main')
        a = Path(self.lines.place('w00', 'new:alpha')['directory'])
        (a / 'Main.lean').write_text('theorem t : True := by trivial\n')
        (a / '.lake/packages/mathlib/extra.olean').write_bytes(b'y')
        self.assertTrue(self.lines.merge('alpha', TRUNK)['merged'])
        self.assertFalse((self.root / 'lines/trunk/.lake/packages/mathlib/extra.olean').exists())
        self.assertIn('by trivial', (self.root / 'lines/trunk/Main.lean').read_text())

    def test_seed_untracked_skips_tracked_and_existing_files(self):
        target = self.root / 'scratch'
        target.mkdir()
        (target / 'Main.lean').write_text('local edit\n')
        result = seed_untracked(self.root / 'worker-template', target, tracked={'.gitignore'})
        self.assertEqual(result['source'], str(self.root / 'worker-template'))
        self.assertEqual((target / 'Main.lean').read_text(), 'local edit\n')    # never overwritten
        self.assertFalse((target / '.gitignore').exists())                       # tracked: git carries it
        self.assertFalse((target / '.pi').exists())
        self.assertTrue((target / '.lake/packages/mathlib/Mathlib/Basic.olean').exists())
        self.assertEqual(seed_untracked(self.root / 'missing', target), {'seeded': 0, 'source': None})
        # A second pass finds everything in place.
        self.assertEqual(seed_untracked(self.root / 'worker-template', target, tracked={'.gitignore'})['seeded'], 0)


class Merging(LinesCase):
    def setUp(self):
        super().setUp()
        self.lines.place('main')
        self.left = Path(self.lines.place('w00', 'new:left')['directory'])
        self.right = Path(self.lines.place('w01', 'new:right')['directory'])
        self.trunk = self.root / 'lines/trunk'

    def test_disjoint_changes_merge_cleanly(self):
        (self.left / 'solver.py').write_text('def solve():\n    return 10\n')
        (self.right / 'notes.md').write_text('right notes\n')
        self.assertTrue(self.lines.merge('left', TRUNK)['merged'])
        self.assertTrue(self.lines.merge('right', TRUNK)['merged'])
        self.assertIn('return 10', (self.trunk / 'solver.py').read_text())
        self.assertEqual((self.trunk / 'notes.md').read_text(), 'right notes\n')

    def test_conflict_reports_files_and_leaves_target_unchanged(self):
        (self.left / 'solver.py').write_text('def solve():\n    return 10\n')
        (self.right / 'solver.py').write_text('def solve():\n    return 20\n')
        self.assertTrue(self.lines.merge('left', TRUNK)['merged'])
        before = head(self.trunk)
        result = self.lines.merge('right', TRUNK)
        self.assertFalse(result['merged'])
        self.assertEqual(result['reason'], 'conflict')
        self.assertEqual(result['conflicts'], ['solver.py'])
        self.assertEqual(result['target_head'], before)
        self.assertEqual(head(self.trunk), before)
        self.assertIn('return 10', (self.trunk / 'solver.py').read_text())
        self.assertEqual(status(self.trunk), '')

    def test_failed_check_rolls_back(self):
        (self.left / 'solver.py').write_text('def solve(:\n')
        before = head(self.trunk)
        seen = []

        def check(tree):
            seen.append(tree)
            text = helpers.git(self.trunk, 'show', f'{tree}:solver.py')
            return {'ok': 'solve(:' not in text, 'detail': 'syntax'}
        result = self.lines.merge('left', TRUNK, check=check)
        self.assertFalse(result['merged'])
        self.assertEqual(result['reason'], 'check_failed')
        self.assertEqual(result['check']['detail'], 'syntax')
        self.assertEqual(len(seen[0]), 40)                       # the check receives the merged tree hash
        self.assertEqual(head(self.trunk), before)
        self.assertIn('return 1', (self.trunk / 'solver.py').read_text())

    def test_passing_check_keeps_the_merge(self):
        (self.left / 'solver.py').write_text('def solve():\n    return 11\n')
        result = self.lines.merge('left', TRUNK, check=lambda tree: {'ok': True})
        self.assertTrue(result['merged'])
        self.assertIn('return 11', (self.trunk / 'solver.py').read_text())
        self.assertEqual(self.lines.overview()['lines'][-1]['head'], result['head'][:12])

    def test_merge_into_a_branch_and_invalid_pairs(self):
        (self.trunk / 'notes.md').write_text('trunk notes\n')
        self.assertTrue(self.lines.merge(TRUNK, 'left')['merged'])
        self.assertEqual((self.left / 'notes.md').read_text(), 'trunk notes\n')
        with self.assertRaisesRegex(ValueError, 'two different lines'):
            self.lines.merge('left', 'left')
        with self.assertRaisesRegex(ValueError, 'Unknown line'):
            self.lines.merge('missing', TRUNK)

    def test_uncommitted_target_edits_are_kept_by_the_merge(self):
        # The coordinator edits trunk in place; a merge must not discard those edits.
        (self.trunk / 'notes.md').write_text('coordinator edit\n')
        (self.left / 'solver.py').write_text('def solve():\n    return 10\n')
        self.assertTrue(self.lines.merge('left', TRUNK)['merged'])
        self.assertEqual((self.trunk / 'notes.md').read_text(), 'coordinator edit\n')
        self.assertIn('return 10', (self.trunk / 'solver.py').read_text())

    def test_checkpoint_commits_and_reports_head(self):
        (self.left / 'solver.py').write_text('def solve():\n    return 5\n')
        first = self.lines.checkpoint('left', 'task t1 done')
        self.assertTrue(first['committed'])
        self.assertEqual(first['head'], head(self.left))
        self.assertFalse(self.lines.checkpoint('left', 'nothing new')['committed'])
        with self.assertRaisesRegex(ValueError, 'Unknown line'):
            self.lines.checkpoint('missing', 'x')

    def test_snapshot_pins_the_commit_in_trunk(self):
        (self.left / 'solver.py').write_text('def solve():\n    return 6\n')
        snap = self.lines.snapshot('left', 'submit')
        self.assertEqual(snap['commit'], head(self.left))
        self.assertEqual(helpers.git(self.trunk, 'rev-parse', 'refs/swarm/keep/' + snap['commit']), snap['commit'])
        self.assertEqual(helpers.git(self.trunk, 'rev-parse', snap['commit'] + '^{tree}'), snap['tree'])

    def test_close_requires_no_members(self):
        with self.assertRaisesRegex(ValueError, 'still has members'):
            self.lines.close('left')
        self.lines.leave('w00')
        self.assertEqual(self.lines.close('left')['state'], 'closed')
        with self.assertRaisesRegex(ValueError, 'closed'):
            self.lines.place('w02', 'left')
        with self.assertRaises(ValueError):
            self.lines.close(TRUNK)
        with self.assertRaisesRegex(ValueError, 'Unknown line'):
            self.lines.close('missing')

    def test_overview_lists_lines_and_members(self):
        view = self.lines.overview()
        names = {x['name']: x for x in view['lines']}
        self.assertEqual(set(names), {'trunk', 'left', 'right'})
        self.assertEqual(names['trunk']['members'], ['main'])
        self.assertEqual(names['left']['parent'], 'trunk')
        self.assertEqual(view['shared_limit'], 4)
        self.assertEqual(len(names['left']['head']), 12)
        self.assertEqual(json.loads(json.dumps(view)), view)


if __name__ == '__main__':
    unittest.main()
