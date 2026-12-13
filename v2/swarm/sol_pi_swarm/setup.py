"""Prepare a run directory. No model calls happen here.

The user's project is never modified: it is imported into main/ (a git repository whose branch
swarm/<run-id> will receive the delivered versions), and trunk/ is cloned from there. Files git
ignores (dependencies, build outputs, data) are copied once into worker-template/ and seeded into
every work line, hard-linked when large.
"""
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from . import __version__, prompts
from .config import layered, resolve
from .lines import Lines, git
from .run import Run
from .runtime import get as get_runtime
from .util import now, write_json

SHARED_INPUT_BYTES = 8 * 1024 * 1024
LAUNCHER = '''#!/usr/bin/env python3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sol_pi_swarm.{module} import main
raise SystemExit(main())
'''


def default_runs_dir():
    return Path(os.environ.get('SOL_PI_SWARM_RUNS', Path.home() / '.local' / 'share' / 'sol-pi-swarm' / 'runs'))


def slug(name):
    return re.sub(r'[^a-z0-9-]+', '-', name.lower()).strip('-')[:40] or 'project'


def run_id(project):
    return f'{slug(Path(project).name)}-{datetime.now().strftime("%Y%m%d-%H%M%S")}'


def is_git(path):
    result = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=path, capture_output=True, text=True)
    return result.returncode == 0 and Path(result.stdout.strip()).resolve() == Path(path).resolve()


def _listed(source, *args):
    output = subprocess.run(['git', *args, '-z'], cwd=source, capture_output=True, check=True).stdout
    return [p for p in output.decode(errors='surrogateescape').split('\0') if p]


def _copy_entry(source, target, relative):
    origin, destination = source / relative, target / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if origin.is_symlink():
        if destination.exists() or destination.is_symlink():
            destination.unlink()
        destination.symlink_to(os.readlink(origin))
    elif origin.is_dir():
        shutil.copytree(origin, destination, symlinks=True, dirs_exist_ok=True)
    elif origin.exists():
        shutil.copy2(origin, destination)


def share_inputs(template):
    """Make large template files read-only so every work line can hard-link instead of copying them."""
    for path in Path(template).rglob('*'):
        if path.is_file() and not path.is_symlink() and path.stat().st_size >= SHARED_INPUT_BYTES:
            path.chmod(path.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def import_project(source, root, branch, copy_ignored=True):
    """main/ gets the project's history plus one commit for uncommitted changes; returns provenance."""
    source, main, template = Path(source).resolve(), root / 'main', root / 'worker-template'
    template.mkdir()
    if is_git(source):
        head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=source, capture_output=True, text=True).stdout.strip() or None
        if head:
            subprocess.run(['git', 'clone', '-q', '--no-hardlinks', '--no-checkout', str(source), str(main)], check=True, capture_output=True, timeout=1800)
            git(main, 'checkout', '-q', '-b', branch, head)
        else:
            main.mkdir()
            git(main, 'init', '-q', '-b', branch)
        # Overlay the working tree: tracked and untracked (not ignored) files, deletions included.
        for relative in _listed(source, 'ls-files', '--cached', '--others', '--exclude-standard'):
            _copy_entry(source, main, relative)
        for relative in _listed(source, 'ls-files', '--deleted'):
            (main / relative).unlink(missing_ok=True)
        git(main, 'add', '-A')
        dirty = git(main, 'diff', '--cached', '--quiet', check=False).returncode != 0
        if dirty or not head:
            git(main, 'commit', '-q', '--no-verify', '--allow-empty', '-m', 'swarm: project working tree at import')
        if copy_ignored:
            for relative in _listed(source, 'ls-files', '--others', '--ignored', '--exclude-standard', '--directory'):
                _copy_entry(source, template, relative.rstrip('/'))
        info = {'git': True, 'head': head, 'uncommitted_changes': dirty}
    else:
        shutil.copytree(source, main, symlinks=True, ignore=shutil.ignore_patterns('.git'))
        git(main, 'init', '-q', '-b', branch)
        git(main, 'add', '-A')
        git(main, 'commit', '-q', '--no-verify', '--allow-empty', '-m', f'swarm: import {source.name}')
        info = {'git': False, 'head': None, 'uncommitted_changes': False}
    share_inputs(template)
    info.update(source=str(source), branch=branch, imported_commit=git(main, 'rev-parse', 'HEAD').stdout.strip())
    return info


def copy_harness(root):
    package = Path(__file__).resolve().parent
    target = root / 'harness'
    shutil.copytree(package, target / 'sol_pi_swarm', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name, module in (('swarm.py', 'worker_cli'), ('coordinator_cli.py', 'coordinator_cli')):
        (target / name).write_text(LAUNCHER.format(module=module))
        (target / name).chmod(0o755)


def stage_skills(root, config):
    receipts = []
    for path in config['task'].get('skills', []):
        source = Path(path)
        if not (source / 'SKILL.md').is_file():
            raise ValueError(f'Skill directory {source} has no SKILL.md')
        target = root / 'resources' / source.name
        if target.exists():
            raise ValueError(f'Two skills are named {source.name}')
        shutil.copytree(source, target, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        receipts.append({'name': source.name, 'source': str(source)})
    return receipts


def harness_commit():
    checkout = Path(__file__).resolve().parents[1]
    result = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=checkout, capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def prepare(project, statement_text, project_config=None, overrides=None, runs_dir=None, label=None, copy_ignored=True):
    """Create and fill a new run directory; returns its path."""
    project = Path(project).resolve()
    if not project.is_dir():
        raise ValueError(f'Project directory {project} does not exist')
    if not statement_text or not statement_text.strip():
        raise ValueError('The task statement is empty')
    rid = run_id(project)
    config = resolve(layered(project_config, overrides), project, 'TASK.md', rid, label)
    # Controllers run with this interpreter; it is stdlib-only and must be Python 3.11+.
    config['harness_python'] = os.path.realpath(sys.executable)
    root = Path(runs_dir or default_runs_dir()).expanduser().resolve() / rid
    if root.exists():
        raise RuntimeError(f'Run directory {root} already exists')
    if root.is_relative_to(project):
        raise ValueError('Put runs outside the project directory (set SOL_PI_SWARM_RUNS or --runs-dir)')
    root.mkdir(parents=True)
    for folder in ('control', 'logs', 'sessions', 'candidates', 'evidence', 'tmp', 'preflight'):
        (root / folder).mkdir()
    write_json(root / 'run.json', config)
    (root / 'run.json').chmod(0o444)
    (root / 'TASK.md').write_text(statement_text.strip() + '\n')
    copy_harness(root)
    project_info = import_project(project, root, 'swarm/' + rid, copy_ignored)
    Lines(root, config).ensure_trunk()
    skills = stage_skills(root, config)
    runtimes = {'pi': get_runtime('pi', config)}
    if config['coordinator']['runtime'] != 'pi':
        runtimes[config['coordinator']['runtime']] = get_runtime(config['coordinator']['runtime'], config)
    receipts = {name: runtime.prepare(root) for name, runtime in runtimes.items()}
    (root / 'control' / 'coordinator-policy.md').write_text(prompts.coordinator_policy(root, config))
    (root / 'control' / 'team-contract.md').write_text(prompts.team_contract(config))
    write_json(root / 'control' / 'provenance.json', {
        'created_at': now(), 'run_id': rid, 'project': project_info, 'skills': skills,
        'harness': {'version': __version__, 'commit': harness_commit()},
        'runtimes': {name: {'version': runtime.version(), **({'sol_pi_commit': runtime.sol_pi_commit()} if name == 'pi' else {})}
                     for name, runtime in runtimes.items()},
        'pi_project': receipts.get('pi'),
        'python': sys.version.split()[0], 'platform': platform.platform(),
        'models': {role: config['models'][config[role]['model']]['id'] for role in ('coordinator', 'worker', 'reducer')},
        'isolation': config['isolation']['mode']})
    return root


def record_baseline(root):
    """Version 0: the imported project, scored when the task has a scorer."""
    run = Run(root)
    result = None
    if run.scored:
        from .scoring import score_tree
        tree = git(root / 'main', 'rev-parse', 'HEAD^{tree}').stdout.strip()
        result = score_tree(run.root, run.config, tree, run.root / 'evidence' / 'baseline')
    return run.record_baseline(result)
