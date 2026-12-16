# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Shared fixtures: git projects, run directories, stores, workers and fake scored candidates.

Nothing here calls a model or the network. A run directory follows the layout the supervisor
creates (run.json, state.json, control/, main/, lines/trunk, candidates/), so Store, Slots, Run,
the coordinator adapter and the supervisor's helpers all work on it unchanged.
"""
import atexit
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from sol_pi_swarm import config as swarm_config  # noqa: E402
from sol_pi_swarm.lines import IDENTITY, Lines  # noqa: E402
from sol_pi_swarm.scoring import candidate_id  # noqa: E402
from sol_pi_swarm.slots import Slots  # noqa: E402
from sol_pi_swarm.store import Store  # noqa: E402
from sol_pi_swarm.util import write_json  # noqa: E402

DEFAULT_FILES = {'solver.py': 'def solve():\n    return 1\n', 'notes.md': 'starter\n'}
NO_USER_CONFIG = '/nonexistent/sol-pi-swarm/config.toml'


def git(directory, *args, check=True):
    result = subprocess.run(['git', *IDENTITY, *args], cwd=directory, capture_output=True, text=True, timeout=120)
    if check and result.returncode:
        raise RuntimeError(f'git {args}: {result.stderr}')
    return result.stdout.strip()


def git_repo(path, files=None, branch='main'):
    """A committed git repository holding `files` (name -> text)."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    for name, text in (DEFAULT_FILES if files is None else files).items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    git(path, 'init', '-q', '-b', branch)
    git(path, 'add', '-A')
    git(path, 'commit', '-q', '--allow-empty', '-m', 'starter')
    return path


_TEMPLATES = {}


def seed_repo(root, files=None, branch='main', trunk=True):
    """Give ROOT a main/ repository (and lines/trunk) holding `files`.

    The repository is built once per (files, branch) and copied afterwards: copying is much faster than the
    git init/commit/clone sequence, and a copied trunk is an ordinary independent clone.
    """
    key = (branch, tuple(sorted((DEFAULT_FILES if files is None else files).items())))
    template = _TEMPLATES.get(key)
    if template is None:
        if not _TEMPLATES:
            base = Path(tempfile.mkdtemp(prefix='swarm-test-templates-'))
            atexit.register(shutil.rmtree, base, True)
            _TEMPLATES['base'] = base
        template = _TEMPLATES['base'] / str(len(_TEMPLATES))
        git_repo(template / 'main', files, branch=branch)
        (template / 'control').mkdir(parents=True)
        Lines(template, {'team': {'shared_line_limit': 4}}).ensure_trunk()
        _TEMPLATES[key] = template
    root = Path(root)
    (root / 'control').mkdir(parents=True, exist_ok=True)
    shutil.copytree(template / 'main', root / 'main', symlinks=True)
    if trunk:
        shutil.copytree(template / 'lines', root / 'lines', symlinks=True)
        shutil.copy2(template / 'control' / 'lines.json', root / 'control' / 'lines.json')
    return root


# The shipped defaults turn on worker model handoff. Most tests exercise one feature at a time, so here it is
# off unless the test's own configuration enables it; `shipped=True` resolves the defaults exactly as shipped.
TEST_BASE = {'worker': {'model_handoff': {'enabled': False}}}
# A third Responses model for tests of per-task model choice (not in the shipped defaults).
MID = {'provider': 'openai', 'id': 'gpt-test-mid', 'api': 'openai-responses', 'context_window': 272000, 'max_output_tokens': 128000,
         'input': ['text', 'image'], 'reasoning': True, 'thinking_levels': {'xhigh': 'xhigh', 'max': 'max', 'minimal': 'low', 'off': 'low'},
         'price': {'input': 1, 'output': 5, 'cache_read': 0.1, 'cache_write': 1.25}}


def resolve(project, project_cfg=None, overrides=None, run_id='test-run', shipped=False):
    """The run configuration as the CLI resolves it, without the developer's user config."""
    project_cfg = project_cfg if shipped else swarm_config.merge(TEST_BASE, project_cfg or {})
    data = swarm_config.layered(project_cfg, overrides, user_config=NO_USER_CONFIG)
    return swarm_config.resolve(data, project, 'TASK.md', run_id)


def write_state(root, duration=None, status='running', start=None, **extra):
    config = json.loads((Path(root) / 'run.json').read_text())
    duration = config['duration_seconds'] if duration is None else duration
    start = time.time() if start is None else start
    state = {'status': status, 'start_epoch': start, 'deadline_epoch': start + duration, 'duration_seconds': duration, **extra}
    write_json(Path(root) / 'state.json', state)
    return state


def make_run(base, project_cfg=None, overrides=None, files=None, repo=True, trunk=True, duration=None, run_id='test-run', shipped=False):
    """Create BASE/run with run.json, state.json and (optionally) a main/ repository and lines/trunk."""
    base = Path(base)
    project = base / 'project'
    project.mkdir(parents=True, exist_ok=True)
    config = resolve(project, project_cfg, overrides, run_id, shipped=shipped)
    root = base / 'run'
    for folder in ('control', 'logs', 'sessions', 'candidates', 'evidence', 'tmp'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    write_json(root / 'run.json', config)
    (root / 'TASK.md').write_text('Make solve() return the right answer.\n')
    if repo:
        seed_repo(root, files, branch='swarm/' + run_id, trunk=trunk)
    write_state(root, duration)
    return root


def load_config(root):
    return json.loads((Path(root) / 'run.json').read_text())


def make_store(root, clock=None):
    return Store(root, load_config(root), **({'clock': clock} if clock else {}))


def make_slots(root, clock=None):
    return Slots(make_store(root, clock))


def fake_tree(label):
    return hashlib.sha1(str(label).encode()).hexdigest()


def fake_candidate(root, worker='w00', score=1.0, correct=True, label='a', direction='maximize', line='trunk'):
    """A run-local scored candidate record that Store.artifact accepts (ID derived from its tree)."""
    tree = fake_tree(f'{worker}:{label}:{score}:{correct}')
    cid = candidate_id(tree)
    folder = Path(root) / 'candidates' / cid
    write_json(folder / 'candidate.json', {
        'id': cid, 'worker': worker, 'line': line, 'commit': tree, 'tree': tree, 'note': label,
        'evaluation': {'correct': correct, 'score': score if correct else None, 'source_sha256': cid,
                       'direction': direction, 'result_path': str(folder / 'output.log'),
                       'feedback': 'F' * 5000, 'summary': f'score {score}'}})
    return cid


def fake_baseline(root, score=0.0, direction='maximize'):
    """control/baseline.json: the scored starting point, readable by every actor."""
    tree = fake_tree('baseline')
    cid = candidate_id(tree)
    write_json(Path(root) / 'control' / 'baseline.json', {
        'id': cid, 'worker': 'baseline', 'line': 'trunk', 'commit': tree, 'tree': tree,
        'evaluation': {'correct': True, 'score': score, 'source_sha256': cid, 'direction': direction}})
    write_json(Path(root) / 'control' / 'best.json', {'version': 0, 'candidate': cid, 'score': score, 'correct': True, 'worker': 'baseline'})
    return cid


class RunCase(unittest.TestCase):
    """A temporary run directory per test, with helpers for team operations."""
    PROJECT = None          # project configuration (dict), e.g. {'team': {'max_workers': 3}}
    REPO = False            # create main/ and lines/trunk (git) for this test case
    FILES = None
    clock_start = None      # a fixed fake clock for the store, or None for real time

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = make_run(self.base, self.PROJECT, files=self.FILES, repo=self.REPO, trunk=self.REPO)
        self.config = load_config(self.root)
        self.clock = [self.clock_start] if self.clock_start is not None else None
        self.slots = make_slots(self.root, (lambda: self.clock[0]) if self.clock else None)
        self.store = self.slots.store
        self.team = self.slots.team
        self.n = 0

    def op(self, action, **args):
        self.n += 1
        return self.team.operate('main', action, f'req-{self.n}', **args)

    def worker(self, group=None):
        return self.op('create_worker', group=group)['worker']

    def workers(self, count, group=None):
        return [self.worker(group) for _ in range(count)]

    def assign(self, worker, goal='Inspect a bounded property and report evidence', seconds=360, **fields):
        return self.slots.assign('main', worker, goal, seconds=seconds, **fields)

    def deadline(self):
        now = self.clock[0] if self.clock else time.time()
        return now + 3600

    def start(self, worker, generation):
        return self.slots.start(worker, generation, self.deadline())
