# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Shared and branched work lines with explicit merge (team protocol v6).

A work line is one git working directory under lines/. The run starts with a single line, `trunk`,
cloned from main/ (the project import). The coordinator decides per task:
  - shared: several actors work in the same line directory (edits are immediately visible);
  - branch: a new line is cut from another line's current commit (git worktree), so mutually
    exclusive approaches can be tried side by side.
merge integrates one line into another with git; a conflict or a failed check rolls the target
back. All lines share trunk's object store, so any line commit can be read from lines/trunk.
"""
import contextlib
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

TRUNK = 'trunk'
NAME = re.compile(r'^[a-z][a-z0-9_-]{0,39}$')
# Harness commits must not depend on the user's global git setup (signing, hooks).
IDENTITY = ['-c', 'user.name=SoL-Pi Swarm', '-c', 'user.email=sol-pi-swarm@localhost', '-c', 'commit.gpgsign=false',
            '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false']
# Never seeded into a line from the project template: git metadata and runtime project settings.
SKIP_SEED = {'.git', '.pi'}
SEEDING = 'seeding'
# How long a join waits for a line that another entry of the same dispatch is creating.
JOIN_WAIT = 60


def git(directory, *args, check=True):
    result = subprocess.run(['git', *IDENTITY, *args], cwd=directory, capture_output=True, text=True, timeout=300)
    if check and result.returncode:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {(result.stderr or result.stdout).strip()[:400]}")
    return result


def link_or_copy(source, target):
    """Read-only regular files are immutable shared inputs; hard-link them instead of copying."""
    info = os.lstat(source)
    if stat.S_ISREG(info.st_mode) and not info.st_mode & 0o222:
        try:
            os.link(source, target)
            return target
        except OSError:
            pass
    return shutil.copy2(source, target)


def seed_untracked(template, target, tracked=None):
    """Give a directory the files git does not carry: ignored build dependencies (node_modules,
    target/, virtualenvs, downloaded data) and other untracked inputs from the project template.

    Read-only files are hard-linked, others copied. Every line holds its own links, so a tool that
    deletes a dependency directory in one line only removes that line's links. Files the target
    already has are left alone.
    """
    template, target = Path(template), Path(target)
    if not template.is_dir():
        return {'seeded': 0, 'source': None}
    if tracked is None:
        listed = subprocess.run(['git', 'ls-files', '-z', '--cached'], cwd=target, capture_output=True, timeout=300)
        tracked = set(listed.stdout.decode(errors='surrogateescape').split('\0')) if not listed.returncode else set()
    seeded = 0
    for folder, dirs, files in os.walk(template):
        base = Path(folder)
        rel_dir = base.relative_to(template)
        if rel_dir.parts and rel_dir.parts[0] in SKIP_SEED:
            dirs[:] = []
            continue
        if not rel_dir.parts:
            dirs[:] = [d for d in dirs if d not in SKIP_SEED]
        out_dir = target / rel_dir
        for name in dirs:
            source = base / name
            if source.is_symlink():
                link = out_dir / name
                if not link.exists() and not link.is_symlink() and (rel_dir / name).as_posix() not in tracked:
                    out_dir.mkdir(parents=True, exist_ok=True)
                    link.symlink_to(os.readlink(source))
                    seeded += 1
        dirs[:] = [d for d in dirs if not (base / d).is_symlink()]
        for name in files:
            rel = (rel_dir / name).as_posix()
            if (not rel_dir.parts and name in SKIP_SEED) or rel in tracked:
                continue
            destination = out_dir / name
            if destination.exists() or destination.is_symlink():
                continue
            out_dir.mkdir(parents=True, exist_ok=True)
            source = base / name
            if source.is_symlink():
                destination.symlink_to(os.readlink(source))
            else:
                link_or_copy(source, destination)
            seeded += 1
    return {'seeded': seeded, 'source': str(template)}


class Lines:
    """Line registry in control/lines.json; every mutation holds control/lines.lock."""

    def __init__(self, root, config):
        self.root = Path(root).resolve()
        self.config = config
        self.base = self.root / 'lines'
        self.registry = self.root / 'control' / 'lines.json'

    @property
    def shared_limit(self):
        return self.config['team']['shared_line_limit']

    @contextlib.contextmanager
    def locked(self):
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        with (self.root / 'control' / 'lines.lock').open('a') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield self._load()
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _load(self):
        if self.registry.exists():
            return json.loads(self.registry.read_text())
        return {'lines': {}, 'members': {}}

    def _save(self, data):
        temporary = self.registry.with_name(self.registry.name + '.tmp')
        temporary.write_text(json.dumps(data, indent=2) + '\n')
        temporary.replace(self.registry)

    def path(self, name):
        return self.base / name

    # ---- setup -------------------------------------------------------------------------------

    def ensure_trunk(self):
        """Create trunk from main/'s current commit once; idempotent. Dependencies are seeded outside the lock."""
        with self.locked() as data:
            if TRUNK in data['lines'] and data['lines'][TRUNK].get('state') != SEEDING:
                return data['lines'][TRUNK]
            self.base.mkdir(exist_ok=True)
            target = self.path(TRUNK)
            fresh = TRUNK not in data['lines']
            if fresh:
                if not target.exists():
                    subprocess.run(['git', 'clone', '-q', '--no-hardlinks', str(self.root / 'main'), str(target)],
                                   check=True, capture_output=True, text=True, timeout=600)
                    git(target, 'checkout', '-q', '-B', TRUNK)
                    # main/ carries the project repository's own ignore rules; branches share trunk's.
                    rules = self.root / 'main' / '.git' / 'info' / 'exclude'
                    if rules.is_file():
                        (target / '.git' / 'info').mkdir(parents=True, exist_ok=True)
                        (target / '.git' / 'info' / 'exclude').write_text(rules.read_text())
                data['lines'][TRUNK] = {'name': TRUNK, 'parent': None, 'created': time.time(), 'head': self._head(target), 'state': SEEDING}
                self._save(data)
        if fresh:
            seed_untracked(self.root / 'worker-template', target)
            return self._open(TRUNK)
        return self._wait_open(TRUNK)

    def _open(self, name):
        with self.locked() as data:
            data['lines'][name]['state'] = 'open'
            self._save(data)
            return data['lines'][name]

    def _wait_for(self, name, appear):
        """Wait up to `appear` seconds for a line to be registered, then until its seeding is done."""
        deadline = time.time() + appear
        while name not in self._load()['lines'] and time.time() < deadline:
            time.sleep(1)
        if name in self._load()['lines']:
            self._wait_open(name)

    def _wait_open(self, name, timeout=900):
        deadline = time.time() + timeout
        while time.time() < deadline:
            entry = self._load()['lines'].get(name)
            if entry and entry.get('state') != SEEDING:
                return entry
            time.sleep(1)
        raise TimeoutError(f'Line {name} is still being prepared')

    def _head(self, directory):
        return git(directory, 'rev-parse', 'HEAD').stdout.strip()

    # ---- membership --------------------------------------------------------------------------

    def check_request(self, line, source=None):
        """Validate a dispatch's line fields before the task is stored (the worker places itself later)."""
        if line is None:
            return
        if not isinstance(line, str):
            raise ValueError('line must be text')
        if line.startswith('new:') and not NAME.match(line[4:]):
            raise ValueError('Line names start with a lowercase letter and use lowercase letters, digits, - or _ (max 40)')
        if source is not None and not isinstance(source, str):
            raise ValueError('source_line must be text')

    def members(self, data, name):
        return sorted(actor for actor, line in data['members'].items() if line == name)

    def place(self, actor, line=None, source=TRUNK):
        """Put an actor on a line and return its directory.

        line None or an existing name joins that line (shared); 'new:<name>' cuts a branch from source.
        Joining a full shared line is refused with the members listed, so the coordinator can branch instead.
        """
        self.ensure_trunk()
        if line and not line.startswith('new:'):
            self._wait_for(line, JOIN_WAIT)
        with self.locked() as data:
            if line is None:
                line = data['members'].get(actor, TRUNK)
            if line.startswith('new:') and line[4:] in data['lines']:
                # Several entries of one dispatch asked for the same new line: the first creates it, the rest join.
                line = line[4:]
            if line.startswith('new:'):
                name = line[4:]
                if not NAME.match(name):
                    raise ValueError('Line names start with a lowercase letter and use lowercase letters, digits, - or _ (max 40)')
                if source not in data['lines']:
                    raise ValueError(f'Unknown source line {source}')
                origin = self.path(source)
                self._commit_pending(origin, f'snapshot before branching {name}')
                git(origin, 'worktree', 'add', '-q', '-b', name, str(self.path(name)), 'HEAD')
                data['lines'][name] = {'name': name, 'parent': source, 'created': time.time(),
                                       'head': self._head(self.path(name)), 'state': SEEDING, 'seeding_for': actor}
                self._save(data)
                seed = name
            else:
                seed = None
        if seed:
            # Copying dependencies can take tens of seconds; other actors keep placing and merging meanwhile.
            seed_untracked(self.root / 'worker-template', self.path(seed))
            self._open(seed)
            line = seed
        if not seed:
            self._wait_for(line, JOIN_WAIT)
        with self.locked() as data:
            if line not in data['lines']:
                raise ValueError(f'Unknown line {line}; use an existing name or new:<name>')
            if data['lines'][line].get('state') == SEEDING:
                raise ValueError(f'Line {line} is still being prepared; join it once its creator has started')
            if data['lines'][line].get('state') != 'open':
                raise ValueError(f'Line {line} is closed')
            current = [m for m in self.members(data, line) if m != actor]
            if len(current) >= self.shared_limit:
                raise ValueError(f'Line {line} already has {len(current)} actors ({", ".join(current)}); '
                                 f'the shared limit is {self.shared_limit}. Cut a branch with line "new:<name>" instead.')
            data['members'][actor] = line
            self._save(data)
            return {'line': line, 'directory': str(self.path(line)), 'members': self.members(data, line)}

    def directory(self, actor):
        line = self._load()['members'].get(actor)
        return self.path(line) if line else None

    def line_of(self, path):
        """The line whose directory contains `path`, or None."""
        path = Path(path).resolve()
        for name in self._load()['lines']:
            directory = self.path(name).resolve()
            if path == directory or directory in path.parents:
                return name
        return None

    def leave(self, actor):
        with self.locked() as data:
            if data['members'].pop(actor, None) is not None:
                self._save(data)

    # ---- commits, merge, snapshots -----------------------------------------------------------

    def _commit_pending(self, directory, message):
        git(directory, 'add', '-A')
        if git(directory, 'diff', '--cached', '--quiet', check=False).returncode:
            git(directory, 'commit', '-q', '--no-verify', '-m', message[:200])
            return True
        return False

    def checkpoint(self, line, message):
        """Commit whatever is in the line now (end of a task, before merge or submit)."""
        with self.locked() as data:
            if line not in data['lines']:
                raise ValueError(f'Unknown line {line}')
            changed = self._commit_pending(self.path(line), message)
            data['lines'][line]['head'] = self._head(self.path(line))
            self._save(data)
            return {'line': line, 'head': data['lines'][line]['head'], 'committed': changed}

    def clear_stale_locks(self, line):
        """Remove the index lock a killed git process left in a line; only safe once no agent runs in it."""
        git_dir = Path(git(self.path(line), 'rev-parse', '--absolute-git-dir').stdout.strip())
        removed = []
        for lock in (git_dir / 'index.lock',):
            if lock.exists():
                lock.unlink()
                removed.append(str(lock))
        return removed

    def snapshot(self, line, message):
        """Checkpoint a line and pin its commit so it stays readable from trunk's object store."""
        point = self.checkpoint(line, message)
        commit = point['head']
        tree = git(self.path(line), 'rev-parse', commit + '^{tree}').stdout.strip()
        git(self.path(TRUNK), 'update-ref', 'refs/swarm/keep/' + commit, commit)
        return {'line': line, 'commit': commit, 'tree': tree}

    def snapshot_changes(self, commit, limit=200):
        """What a snapshot changed since its line forked from trunk: recent commits and changed files."""
        base = self.path(TRUNK)
        if git(base, 'cat-file', '-e', commit + '^{commit}', check=False).returncode:
            raise ValueError(f'Unknown snapshot commit {commit}')
        log = git(base, 'log', '--oneline', '-8', commit, check=False).stdout.splitlines()
        files = git(base, 'diff', '--name-only', f'{TRUNK}...{commit}', check=False).stdout.split()
        stat = git(base, 'diff', '--stat=160', f'{TRUNK}...{commit}', check=False).stdout.splitlines()
        return {'commit': commit, 'log': log, 'changed_files': files[:limit], 'changed_count': len(files), 'stat': stat[-40:]}

    def file_at(self, commit, path, limit=200_000):
        """A file's content at a snapshot commit (read-only)."""
        result = git(self.path(TRUNK), 'show', f'{commit}:{path}', check=False)
        if result.returncode:
            raise ValueError(f'{path} is not in snapshot {commit[:12]}')
        text = result.stdout
        return {'commit': commit, 'path': path, 'content': text[:limit], 'truncated': len(text) > limit}

    def adopt(self, actor, commit, files=None, label='a snapshot'):
        """Bring a snapshot into the actor's own line: merge its commit, or take only `files` from it. The line is committed and
        backed up first (refs/swarm/backup/...); a conflict or failure leaves it exactly as it was."""
        with self.locked() as data:
            line = data['members'].get(actor)
            if not line:
                raise ValueError('No work line yet; run work first')
            directory = self.path(line)
            if git(directory, 'cat-file', '-e', commit + '^{commit}', check=False).returncode:
                raise ValueError(f'Unknown snapshot commit {commit}')
            self._commit_pending(directory, f'checkpoint {line} before adopting {label}')
            before = self._head(directory)
            backup = f'refs/swarm/backup/{actor}/{before[:12]}'
            git(self.path(TRUNK), 'update-ref', backup, before)
            if files:
                result = git(directory, 'checkout', commit, '--', *files, check=False)
                if result.returncode:
                    git(directory, 'reset', '-q', '--hard', before)
                    raise ValueError(f'adopt failed: {(result.stderr or result.stdout).strip()[:300]}')
                self._commit_pending(directory, f'adopt {", ".join(files)[:120]} from {label}')
            else:
                result = git(directory, 'merge', '--no-ff', '--no-edit', '-m', f'adopt {label}', commit, check=False)
                if result.returncode:
                    conflicts = git(directory, 'diff', '--name-only', '--diff-filter=U', check=False).stdout.split()
                    git(directory, 'merge', '--abort', check=False)
                    git(directory, 'reset', '-q', '--hard', before)
                    return {'adopted': False, 'reason': 'conflict', 'conflicts': conflicts[:50], 'line': line, 'head': before,
                            'next': 'Take only the files you need with --files, or report and ask the coordinator to merge.'}
            head = self._head(directory)
            data['lines'][line]['head'] = head
            self._save(data)
            return {'adopted': True, 'line': line, 'previous_head': before, 'head': head, 'backup': backup}

    def merge(self, source, target=TRUNK, check=None):
        """Merge source into target. On conflict or a failed check, target is restored exactly."""
        if source == target:
            raise ValueError('Merge needs two different lines')
        with self.locked() as data:
            for name in (source, target):
                if name not in data['lines']:
                    raise ValueError(f'Unknown line {name}')
            self._commit_pending(self.path(source), f'checkpoint {source} before merge into {target}')
            destination = self.path(target)
            self._commit_pending(destination, f'checkpoint {target} before merging {source}')
            before = self._head(destination)
            result = git(destination, 'merge', '--no-ff', '--no-edit', '-m', f'merge {source} into {target}', source, check=False)
            if result.returncode:
                conflicts = git(destination, 'diff', '--name-only', '--diff-filter=U', check=False).stdout.split()
                git(destination, 'merge', '--abort', check=False)
                git(destination, 'reset', '-q', '--hard', before)
                return {'merged': False, 'reason': 'conflict', 'conflicts': conflicts[:50], 'target_head': before,
                        'next': 'Resolve in the source line (merge the target into it first), then merge again.'}
            if check:
                tree = git(destination, 'rev-parse', 'HEAD^{tree}').stdout.strip()
                outcome = check(tree)
                if not outcome.get('ok'):
                    git(destination, 'reset', '-q', '--hard', before)
                    return {'merged': False, 'reason': 'check_failed', 'check': outcome, 'target_head': before}
            head = self._head(destination)
            data['lines'][target]['head'] = head
            data['lines'][source]['head'] = self._head(self.path(source))
            self._save(data)
            return {'merged': True, 'source': source, 'target': target, 'previous_head': before, 'head': head,
                    'members_notified': self.members(data, target)}

    def close(self, name):
        if name == TRUNK:
            raise ValueError('trunk cannot be closed')
        with self.locked() as data:
            if name not in data['lines']:
                raise ValueError(f'Unknown line {name}')
            if self.members(data, name):
                raise ValueError(f'Line {name} still has members: {", ".join(self.members(data, name))}')
            data['lines'][name]['state'] = 'closed'
            self._save(data)
            return {'line': name, 'state': 'closed'}

    def overview(self):
        data = self._load()
        return {'shared_limit': self.shared_limit,
                'lines': [{'name': n, 'parent': e.get('parent'), 'state': e.get('state'), 'head': (e.get('head') or '')[:12],
                           'members': self.members(data, n)} for n, e in sorted(data['lines'].items())]}
