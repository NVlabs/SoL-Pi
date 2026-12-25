# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path


PLUGIN = Path(__file__).resolve().parents[1]
SKIP = {'.git', '.studio', 'node_modules', 'venv', '.venv', 'env', '.env',
        '__pycache__', '.tox', '.nox', '.mypy_cache', '.pytest_cache'}


class StudioError(Exception):
    pass


class Cancelled(StudioError):
    pass


def data_dir():
    return Path(os.environ.get('SOL_STUDIO_DATA') or
                Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'sol-studio').expanduser().resolve()


def check_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled('Request cancelled')


def inside(root, path):
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        raise StudioError(f'Path escapes workspace or skill root: {path}')
    return target


def log_dir(root):
    parent = inside(root, '.studio')
    if parent != root / '.studio':
        raise StudioError('.studio must not be a symlink')
    parent.mkdir(exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix='sol-', dir=parent))
    (directory / '.gitignore').write_text('*\n', encoding='utf-8')
    return directory


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def run_group(command, cwd, log, timeout, cancel=None):
    if os.name != 'posix':
        raise StudioError('Builds and previews require a POSIX host for process-group cleanup')
    check_cancelled(cancel)
    descriptor = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as output:
        process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.monotonic() + timeout
        try:
            while True:
                check_cancelled(cancel)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise StudioError(f'Timed out after {timeout:g}s; killed the process group')
                try:
                    return process.wait(timeout=min(remaining, .1))
                except subprocess.TimeoutExpired:
                    pass
        finally:
            kill_group(process)


def tail(path, limit=6000):
    if not path.is_file() or path.resolve() != path:
        return '(no log output)'
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size - limit))
        return ('[log tail]\n' if size > limit else '') + stream.read().decode('utf-8', 'replace')


def chromium():
    import shutil

    candidates = [os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH'), 'google-chrome',
                  'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge',
                  'microsoft-edge-stable', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                  '/Applications/Chromium.app/Contents/MacOS/Chromium',
                  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge']
    return next((exe for name in candidates if name for exe in [shutil.which(name)] if exe), None)
