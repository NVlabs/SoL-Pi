# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""sqlite_store: serialized writers across processes, rollback without replay, bounded lock retries."""
import multiprocessing
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (puts the repository on sys.path for spawned writers)
from sol_pi_swarm import sqlite_store
from sol_pi_swarm.sqlite_store import retry, transaction, transient


def increment(path, repo):
    if repo not in sys.path:
        sys.path.insert(0, repo)
    from sol_pi_swarm.sqlite_store import transaction as tx
    for _ in range(20):
        with tx(path) as c:
            c.execute('UPDATE counter SET n=n+1')


class StoreTests(unittest.TestCase):
    def test_multiprocess_writers_do_not_lose_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'state.sqlite'
            with transaction(path) as c:
                c.execute('CREATE TABLE counter(n)')
                c.execute('INSERT INTO counter VALUES(0)')
            ctx = multiprocessing.get_context('spawn')
            workers = [ctx.Process(target=increment, args=(path, str(helpers.REPO))) for _ in range(8)]
            for p in workers:
                p.start()
            for p in workers:
                p.join(60)
                if p.is_alive():
                    p.kill()
                    p.join()
                    self.fail('writer hung')
                self.assertEqual(p.exitcode, 0)
            with transaction(path) as c:
                self.assertEqual(c.execute('SELECT n FROM counter').fetchone()[0], 160)
                self.assertEqual(c.execute('PRAGMA journal_mode').fetchone()[0], 'delete')
                self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_rollback_does_not_repeat_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'state.sqlite'
            with transaction(path) as c:
                c.execute('CREATE TABLE t(n)')
            effects = []
            with self.assertRaises(sqlite3.OperationalError):
                with transaction(path) as c:
                    effects.append(1)
                    c.execute('INSERT INTO t VALUES(1)')
                    raise sqlite3.OperationalError('locking protocol')
            with transaction(path) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM t').fetchone()[0], 0)
            self.assertEqual(effects, [1])

    def test_rows_are_addressable_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'state.sqlite'
            with transaction(path) as c:
                c.execute('CREATE TABLE t(a, b)')
                c.execute('INSERT INTO t VALUES(1, 2)')
            with transaction(path) as c:
                row = c.execute('SELECT * FROM t').fetchone()
            self.assertEqual((row['a'], row['b']), (1, 2))

    def test_writer_lock_times_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'state.sqlite'
            import fcntl
            with open(str(path) + '.writer.lock', 'a') as holder:
                fcntl.flock(holder, fcntl.LOCK_EX)
                with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                    with transaction(path, timeout=0.2):
                        pass

    def test_transient_retry_and_fatal_error(self):
        with patch.object(sqlite_store.time, 'sleep'), patch.object(sqlite_store.time, 'monotonic', return_value=0):
            calls = iter([sqlite3.OperationalError('locking protocol'), 42])

            def op():
                x = next(calls)
                if isinstance(x, Exception):
                    raise x
                return x
            self.assertEqual(retry(op, 1), 42)
            with self.assertRaisesRegex(sqlite3.OperationalError, 'malformed'):
                retry(lambda: (_ for _ in ()).throw(sqlite3.OperationalError('database disk image is malformed')), 1)
            with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                retry(lambda: (_ for _ in ()).throw(sqlite3.OperationalError('database is locked')), 0)
        self.assertTrue(transient(sqlite3.OperationalError('database is locked')))
        self.assertFalse(transient(sqlite3.OperationalError('no such table: x')))
        self.assertFalse(transient(ValueError('database is locked')))


class StoreSafety(unittest.TestCase):
    def test_symlinked_database_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = helpers.make_run(Path(tmp), repo=False)
            target = Path(tmp) / 'elsewhere.sqlite'
            target.touch()
            (root / 'control/research.sqlite').symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'symlink'):
                helpers.make_store(root)

    def test_candidate_records_must_match_their_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = helpers.make_run(Path(tmp), {'evaluation': {'command': 'true'}}, repo=False)
            store = helpers.make_store(root)
            cid = helpers.fake_candidate(root, 'w00', 1)
            self.assertEqual(store.artifact(cid)['id'], cid)
            with self.assertRaisesRegex(ValueError, '64-character'):
                store.artifact(cid[:12])
            with self.assertRaisesRegex(ValueError, 'no run-local evaluation'):
                store.artifact('0' * 64)
            record = root / 'candidates' / cid / 'candidate.json'
            text = record.read_text().replace(cid, '1' * 64, 1)
            record.write_text(text)
            with self.assertRaisesRegex(ValueError, 'does not match'):
                store.artifact(cid)
            link = root / 'candidates' / ('2' * 64)
            link.symlink_to(record.parent)
            with self.assertRaisesRegex(ValueError, 'symlink'):
                store.artifact('2' * 64)


if __name__ == '__main__':
    unittest.main()
