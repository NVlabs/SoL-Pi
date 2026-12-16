# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Rollback-journal transactions with serialized writers and bounded lock retries."""
from contextlib import contextmanager
import fcntl
from pathlib import Path
import sqlite3
import time


def transient(error):
    code=getattr(error,'sqlite_errorcode',0) & 255
    return isinstance(error,sqlite3.OperationalError) and (code in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED,sqlite3.SQLITE_PROTOCOL) or str(error).lower() in ('database is locked','database table is locked','locking protocol'))


def retry(operation, deadline):
    delay=.02
    while True:
        try:return operation()
        except sqlite3.OperationalError as error:
            if not transient(error) or time.monotonic()>=deadline:raise
            time.sleep(min(delay,max(0,deadline-time.monotonic())))
            delay=min(.5,delay*2)


@contextmanager
def transaction(path, timeout=30):
    path=Path(path);deadline=time.monotonic()+timeout
    # The lock is shared by independent processes, including actor namespaces.
    with path.with_suffix(path.suffix+'.writer.lock').open('a') as lock:
        while True:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);break
            except BlockingIOError:
                if time.monotonic()>=deadline:raise sqlite3.OperationalError('database is locked')
                time.sleep(.02)
        connection=None
        try:
            connection=sqlite3.connect(path,timeout=min(timeout,1),isolation_level=None)
            connection.row_factory=sqlite3.Row
            mode=retry(lambda:connection.execute('PRAGMA journal_mode').fetchone()[0],deadline)
            if mode!='delete':
                mode=retry(lambda:connection.execute('PRAGMA journal_mode=DELETE').fetchone()[0],deadline)
                if mode!='delete':raise RuntimeError('Rollback journal mode was not enabled')
            connection.execute('PRAGMA synchronous=FULL')
            retry(lambda:connection.execute('BEGIN IMMEDIATE'),deadline)
            # Never replay the caller's transaction body or external side effects.
            yield connection
            retry(connection.commit,time.monotonic()+timeout)
        except BaseException:
            if connection is not None:connection.rollback()
            raise
        finally:
            if connection is not None:connection.close()
            fcntl.flock(lock,fcntl.LOCK_UN)
