# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Small helpers shared by every module: JSON files, locks, time and text bounds."""
import contextlib
import fcntl
import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path


# Environment variables whose names contain one of these are never passed to agents, checks or probes.
SECRET_MARKERS = ('API_KEY', 'TOKEN', 'SECRET', 'PASSWORD', 'CREDENTIAL')


def is_secret_name(name):
    return any(marker in name.upper() for marker in SECRET_MARKERS)


def now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default


def write_json(path, value):
    """Atomic write: readers never see a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')
    os.replace(temporary, path)


def lock_held(path):
    """True when another open file holds file_lock(path), e.g. a live supervisor; never waits."""
    path = Path(path)
    if not path.exists():
        return False
    with path.open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
        return False


@contextlib.contextmanager
def file_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def packed(value):
    """Canonical JSON: stable key order, used for hashing and database rows."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def identity(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()[:24]


def bounded(value, name, limit, minimum=1):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= limit:
        raise ValueError(f'{name} must contain {minimum}..{limit} characters')
    return value.strip()


def socket_dir(root):
    """A short private directory for the run's Unix sockets (paths are limited to ~104 bytes)."""
    folder = Path('/tmp') / f'sol-pi-swarm-{os.getuid()}' / hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:12]
    folder.mkdir(parents=True, exist_ok=True)
    folder.parent.chmod(0o700)
    folder.chmod(0o700)
    return folder


def parse_duration(value):
    """'2h', '90m', '45s', '1h30m' or a number of seconds."""
    if isinstance(value, bool):
        raise ValueError('duration must be a number of seconds or text like 2h')
    if isinstance(value, (int, float)):
        seconds = int(value)
    else:
        text, seconds, number = str(value).strip().lower(), 0, ''
        units = {'h': 3600, 'm': 60, 's': 1}
        for char in text:
            if char.isdigit():
                number += char
            elif char in units and number:
                seconds += int(number) * units[char]
                number = ''
            else:
                raise ValueError(f'Cannot read duration {value!r}; use e.g. 2h, 90m or 45s')
        if number:
            seconds += int(number)
    if seconds <= 0:
        raise ValueError(f'Duration must be positive: {value!r}')
    return seconds
