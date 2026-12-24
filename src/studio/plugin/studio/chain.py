# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import base64
import fnmatch
import hashlib
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path

from studio.common import SKIP, Cancelled, StudioError, check_cancelled, chromium, inside, log_dir, run_group, tail


IMAGE_LIMIT = 2 * 1024 * 1024
TEXT_LIMIT = 16000
IMAGES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'}


def text(message):
    return {'type': 'text', 'text': message}


def image(path, allowance):
    with path.open('rb') as stream:
        data = stream.read(allowance + 1)
    if len(data) > allowance:
        return text(f'{path.name}: image too large for the preview limit; open the file directly.'), 0
    mime = IMAGES[path.suffix.lower()]
    if not (data.startswith({'image/png': b'\x89PNG\r\n\x1a\n', 'image/jpeg': b'\xff\xd8\xff',
                             'image/webp': b'RIFF'}[mime]) and (mime != 'image/webp' or data[8:12] == b'WEBP')):
        raise StudioError(f'{path.name}: invalid {mime} signature')
    return {'type': 'image', 'mimeType': mime, 'data': base64.b64encode(data).decode('ascii')}, len(data)


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style') and not self.hidden:
            self.hidden = tag

    def handle_endtag(self, tag):
        if self.hidden == tag:
            self.hidden = None

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


def fingerprint(path, missing=False):
    try:
        info = path.stat()
    except FileNotFoundError:
        if missing:
            return None
        raise
    if not stat.S_ISREG(info.st_mode):
        raise StudioError(f'Expected a regular file: {path}')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, digest.hexdigest())


def glob_matches(pattern, parts, prefix=False):
    @lru_cache(None)
    def match(pattern_index, path_index):
        if pattern_index == len(pattern):
            return path_index == len(parts) and not prefix
        if prefix and path_index == len(parts):
            return True
        segment = pattern[pattern_index]
        if segment == '**':
            return match(pattern_index + 1, path_index) or (
                path_index < len(parts) and match(pattern_index, path_index + 1))
        return (path_index < len(parts) and fnmatch.fnmatchcase(parts[path_index], segment)
                and match(pattern_index + 1, path_index + 1))

    return match(0, 0)


class Chain:
    def __init__(self, root, build, watch, preview, timeout_s=45, *, require_build=True):
        self.root = root
        self.build = self.relative(build)
        self.watch = list(dict.fromkeys(self.relative(item, pattern=True) for item in watch))
        self.preview = list(dict.fromkeys(self.relative(item) for item in
                                         ([preview] if isinstance(preview, str) else preview)))
        self.timeout = timeout_s
        self.inputs = None
        self.outputs = None
        self.last_error = None
        self.building = False
        self.unwatched = {}
        self.logs = None
        self.build_log = None
        if require_build and not inside(root, self.build).is_file():
            raise StudioError(f'Build script must exist: {self.build}')
        if self.build in self.preview:
            raise StudioError('Build script cannot also be a preview')
        for name in self.preview:
            if Path(name).suffix.lower() not in (*IMAGES, '.txt', '.json', '.html', '.htm', '.md', '.csv', '.log'):
                raise StudioError(f'Unsupported preview suffix: {name}')

    def relative(self, path, pattern=False):
        raw = Path(path)
        if '..' in raw.parts:
            raise StudioError(f'Path escapes workspace or uses parent traversal: {path}')
        if raw.is_absolute():
            if not raw.is_relative_to(self.root):
                alias = next((parent for parent in reversed(raw.parents) if parent.resolve() == self.root), None)
                if alias:
                    raw = self.root / raw.relative_to(alias)
                else:
                    prefix = next((index for index, part in enumerate(raw.parts)
                                   if pattern and any(char in part for char in '*?[')), len(raw.parts))
                    raw = inside(self.root, Path(*raw.parts[:prefix])).joinpath(*raw.parts[prefix:])
            raw = raw.relative_to(self.root)
        if any(part in SKIP for part in raw.parts) or len(raw.parts) > 64:
            raise StudioError(f'Excluded or overly deep workspace path: {path}')
        if not pattern or not any(char in str(raw) for char in '*?['):
            inside(self.root, raw)
        return raw.as_posix()

    def snapshot(self, skipped, cancel):
        exact, patterns = [], []
        for name in self.watch:
            if any(char in name for char in '*?['):
                patterns.append(Path(name).parts)
            else:
                path = inside(self.root, name)
                if path.is_dir():
                    patterns.append((*Path(name).parts, '**'))
                else:
                    exact.append(name)
        names = {self.build, *exact}
        outputs = {inside(self.root, name) for name in self.preview}
        if inside(self.root, self.build) in outputs:
            raise StudioError('Build script and preview resolve to the same path')
        if patterns:
            entries = 0

            def fail(error):
                raise error

            for directory, dirs, files in os.walk(self.root, onerror=fail):
                check_cancelled(cancel)
                entries += len(dirs) + len(files)
                if entries > 40000:
                    raise StudioError('Watch scan exceeds 40,000 entries; watch specific files instead')
                parent = Path(directory).relative_to(self.root)
                descendants = []
                for dirname in sorted(set(dirs) - SKIP):
                    path = parent / dirname
                    if any(glob_matches(pattern, path.parts, prefix=True) for pattern in patterns):
                        if (self.root / path).is_symlink():
                            skipped.add(path.as_posix())
                            continue
                        descendants.append(dirname)
                dirs[:] = descendants
                for basename in files:
                    path = parent / basename
                    if any(glob_matches(pattern, path.parts) for pattern in patterns):
                        names.add(path.as_posix())
        if len(names) > 4000:
            raise StudioError('Watch matches more than 4,000 paths; narrow the watch list')
        snapshot = {}
        for name in sorted(names):
            check_cancelled(cancel)
            path = inside(self.root, name)
            if path not in outputs or name == self.build:
                value = fingerprint(path, missing=True)
                snapshot[name] = None if value is None else value[-1]
        return snapshot

    def unwatched_state(self, inputs, cancel):
        state, entries = {}, 0
        known = {inside(self.root, name) for name in (*inputs, *self.preview)}
        for directory, dirs, files in os.walk(self.root):
            check_cancelled(cancel)
            entries += len(dirs) + len(files)
            if entries > 40000:
                return state, True
            dirs[:] = sorted(set(dirs) - SKIP)
            for name in sorted(files):
                path = Path(directory) / name
                if path in known or name in SKIP:
                    continue
                try:
                    info = path.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    state[path.relative_to(self.root).as_posix()] = (
                        info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        return state, False

    def unwatched_changes(self, current):
        before, before_limited = self.unwatched
        after, after_limited = current
        paths = sorted(name for name in before.keys() | after.keys()
                       if before.get(name) != after.get(name)
                       and (name in before or not before_limited) and (name in after or not after_limited))
        if paths:
            try:
                ignored = subprocess.run(['git', 'check-ignore', '-z', '--stdin'], cwd=self.root,
                                         input=b''.join(os.fsencode(name) + b'\0' for name in paths),
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2)
                if ignored.returncode in (0, 1):
                    excluded = set(os.fsdecode(ignored.stdout).split('\0'))
                    paths = [name for name in paths if name not in excluded]
                elif any((parent / '.git').exists() for parent in (self.root, *self.root.parents)):
                    return 'Could not check Git ignores for unwatched changes.'
            except (OSError, subprocess.TimeoutExpired):
                if any((parent / '.git').exists() for parent in (self.root, *self.root.parents)):
                    return 'Could not check Git ignores for unwatched changes.'
        notice = ''
        if paths:
            more = f' (+{len(paths) - 12} more)' if len(paths) > 12 else ''
            notice = ('Unwatched files changed since the last build: ' + ', '.join(paths[:12]) + more +
                      '. Add relevant files to watch or use look(force=true).')
        if before_limited or after_limited:
            notice += '\nUnwatched-file scan reached its 40,000-entry limit.'
        return notice.strip()

    def preview_state(self):
        return {name: fingerprint(inside(self.root, name), missing=True) for name in self.preview}

    def build_previews(self, command, log, originals, cancel):
        probes = {}
        paths = {name: inside(self.root, name) for name in self.preview}
        baseline = dict.fromkeys(paths.values())
        observed = {}
        try:
            for path, info in originals.items():
                if not stat.S_ISREG(info.st_mode):
                    raise StudioError(f'Expected a regular file: {path}')
                backdated = max(0, min(info.st_mtime_ns, time.time_ns()) - 3_000_000_000)
                try:
                    os.utime(path, ns=(info.st_atime_ns, backdated), follow_symlinks=False)
                except PermissionError:
                    continue
                probes[path] = (info, path.lstat())
            for path in originals:
                baseline[path] = fingerprint(path)
            self.building = True
            try:
                exit_code = run_group(command, self.root, log, self.timeout, cancel)
            finally:
                self.building = False
            if exit_code:
                raise StudioError(f'Build exited with status {exit_code}')
            after = self.preview_state()
            observed.update((path, after[name]) for name, path in paths.items()
                            if inside(self.root, name) == path)
        finally:
            restore = []
            for path, (info, marker) in probes.items():
                try:
                    current = path.lstat() if inside(self.root, path) == path else None
                except (FileNotFoundError, StudioError):
                    continue
                marked = (marker.st_dev, marker.st_ino, marker.st_mtime_ns, marker.st_ctime_ns)
                expected = baseline[path][:4] if baseline[path] is not None else marked
                if (current is not None and
                        (current.st_dev, current.st_ino, current.st_mtime_ns, current.st_ctime_ns) == expected and
                        (path not in observed or observed[path] == baseline[path])):
                    restore.append((path, info))
            for path, info in restore:
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=False)
        unrefreshed = [name for name, path in paths.items()
                       if after[name] is None or (path in observed and after[name] == baseline[path])]
        if unrefreshed:
            raise StudioError('Build did not produce or refresh: ' + ', '.join(unrefreshed))
        return after

    def build_command(self):
        script = inside(self.root, self.build)
        if not script.is_file():
            raise StudioError(f'Missing build script: {self.build}')
        if script.suffix == '.py':
            return [sys.executable, str(script)]
        if script.suffix == '.sh':
            return ['/bin/sh', str(script)]
        if os.access(script, os.X_OK):
            return [str(script)]
        raise StudioError(f'Use a .py, POSIX .sh, or executable build script: {self.build}')

    def arguments(self):
        return {'workspace': str(self.root), 'build': self.build, 'watch': self.watch,
                'preview': self.preview, 'timeout_s': self.timeout}

    def status(self):
        return {'active': True, **self.arguments(),
                'state': 'building' if self.building else ('STALE' if self.last_error else 'ready'),
                'last_error': self.last_error, 'log': str(self.build_log) if self.build_log else None}

    def look(self, view=None, force=False, cancel=None):
        if view is not None:
            view = self.relative(view)
            if view not in self.preview:
                target = inside(self.root, view)
                view = next((name for name in self.preview if inside(self.root, name) == target), None)
                if view is None:
                    raise StudioError(f'Unknown view; choose one of {self.preview}')
        if os.name != 'posix':
            raise StudioError('Builds require a POSIX host')
        import fcntl

        parent = inside(self.root, '.studio')
        if parent != self.root / '.studio' or (self.logs and self.logs.resolve() != self.logs):
            raise StudioError('STALE: the .studio log path changed')
        if self.logs is None or not self.logs.is_dir():
            self.logs = log_dir(self.root)
        lock_dir = parent / 'sol-lock'
        lock_dir.mkdir(exist_ok=True)
        if lock_dir.resolve() != lock_dir:
            raise StudioError('STALE: the .studio lock path changed')
        try:
            with (lock_dir / '.gitignore').open('x', encoding='utf-8') as ignore:
                ignore.write('*\n')
        except FileExistsError:
            pass
        lock = os.open(lock_dir / 'build.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(lock).st_mode):
                raise StudioError('STALE: build.lock must be a regular file')
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StudioError('STALE: another SoL-Studio session is building in this workspace') from None
            return self.locked_look(view, force, cancel)
        finally:
            os.close(lock)

    def locked_look(self, view, force, cancel):
        attempt_log = None
        rebuilt = False
        skipped = set()
        try:
            inputs = self.snapshot(skipped, cancel)
            original = {path: path.stat() for path in {inside(self.root, name) for name in self.preview}
                        if path.exists()}
            before = self.preview_state()
            if force or self.last_error or inputs != self.inputs or before != self.outputs:
                log = self.logs / 'build.log'
                log.unlink(missing_ok=True)
                attempt_log = self.build_log = log
                rebuilt = True
                after = self.build_previews(self.build_command(), log, original, cancel)
                updated = self.snapshot(skipped, cancel)
                if inputs != updated:
                    changed = sorted(name for name in inputs.keys() | updated.keys()
                                     if (name in inputs) != (name in updated) or inputs.get(name) != updated.get(name))
                    more = f' (+{len(changed) - 12} more)' if len(changed) > 12 else ''
                    raise StudioError('Watched paths changed during the build: ' + ', '.join(changed[:12]) + more +
                                      '. If the build writes these files, narrow watch to inputs or move generated files '
                                      'outside watched paths; retrying alone will not fix this. Otherwise wait for edits to finish.')
                self.inputs, self.outputs = inputs, after
            blocks = self.render(view, cancel)
            if self.outputs != self.preview_state() or self.inputs != self.snapshot(skipped, cancel):
                raise StudioError('Inputs or previews changed while looking; retry')
            unwatched = self.unwatched_state(self.inputs, cancel)
            if rebuilt:
                self.unwatched = unwatched
            notice = self.unwatched_changes(unwatched) if not rebuilt else ''
        except (OSError, RuntimeError, StudioError) as error:
            self.last_error = str(error)
            self.build_log = attempt_log if attempt_log and attempt_log.is_file() else None
            details = f'\nLog: {self.build_log}\n{tail(self.build_log)}' if self.build_log else ''
            raise StudioError(f'STALE (rebuilt: {"yes, attempted" if rebuilt else "no"}): {error}{details}') from None
        self.last_error = None
        summary = f'Rebuilt: {"yes" if rebuilt else "no"}. Build: {self.build}. Log: {self.build_log}'
        if skipped:
            summary += '\nWatch globs skipped symlink directories: ' + ', '.join(sorted(skipped)[:12])
            if len(skipped) > 12:
                summary += f' (+{len(skipped) - 12} more)'
        if notice:
            summary += '\n' + notice
        return [text(summary), *blocks]

    def render(self, view, cancel):
        blocks = []
        allowance = IMAGE_LIMIT
        for name in [view] if view is not None else self.preview:
            check_cancelled(cancel)
            path = inside(self.root, name)
            suffix = path.suffix.lower()
            if suffix in IMAGES:
                blocks.append(text(name))
                block, used = image(path, allowance)
                blocks.append(block)
                allowance -= used
                continue
            with path.open('rb') as stream:
                data = stream.read(TEXT_LIMIT + 1)
            content = data[:TEXT_LIMIT].decode('utf-8', 'replace')
            truncated = '\n[preview truncated]' if len(data) > TEXT_LIMIT else ''
            if suffix in ('.html', '.htm'):
                browser = chromium()
                if browser:
                    try:
                        with tempfile.TemporaryDirectory(dir=self.logs) as tmp:
                            shot = Path(tmp) / 'screenshot.png'
                            result = run_group([browser, '--headless', '--disable-gpu', '--no-first-run',
                                                '--disable-background-networking', '--window-size=960,600',
                                                f'--user-data-dir={tmp}/profile', f'--screenshot={shot}',
                                                path.as_uri()], self.root, self.logs / 'browser.log', 12, cancel)
                            if result != 0 or not shot.is_file():
                                raise StudioError(f'Chrome exited with {result} or produced no screenshot')
                            block, used = image(shot, allowance)
                            blocks.extend([text(name), block])
                            allowance -= used
                            continue
                    except Cancelled:
                        raise
                    except (StudioError, OSError) as error:
                        notice = f'Screenshot failed ({error}); returning page text.'
                else:
                    notice = 'No installed Chrome, Chromium, or Edge found; returning page text.'
                parser = PageText()
                try:
                    parser.feed(content)
                    content = '\n'.join(parser.parts) or '(no static page text)'
                except (AssertionError, ValueError):
                    content = '(page text could not be parsed)'
                content = f'{notice}\n{content}'
            blocks.append(text(f'{name}\n{content}{truncated}'))
        return blocks
