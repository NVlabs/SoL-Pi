# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Hand the result back: new branches in the user's repository, patches and a short RESULT.md.

The user's current branch and working tree are never touched. For a git project two branches
are created: swarm/<run-id> (the recorded versions, one commit each) and swarm/<run-id>-trunk
(trunk as it was when the run ended, which may hold unrecorded work). For other projects the last
recorded version is copied to RESULT/ in the run directory.
"""
import json
import shutil
import subprocess
from pathlib import Path

from .lines import TRUNK, git
from .run import Run
from .util import read_json, write_json

# Fetching into the user's repository: no FETCH_HEAD rewrite, no tags, no auto gc, no hooks.
FETCH = ['git', '-c', 'gc.auto=0', '-c', 'core.hooksPath=/dev/null', 'fetch', '-q', '--no-tags', '--no-write-fetch-head']


def _free_branch(repo, name, commit):
    """`name`, or `name-2`, `name-3`, ... : the first branch that is free or already points at `commit`
    (so a second export of the same run reuses its branch instead of adding another)."""
    candidate, n = name, 1
    while True:
        found = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', 'refs/heads/' + candidate], cwd=repo, capture_output=True, text=True)
        if found.returncode != 0 or found.stdout.strip() == commit:
            return candidate
        n += 1
        candidate = f'{name}-{n}'


def _is_repository_root(path):
    found = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=path, capture_output=True, text=True)
    return found.returncode == 0 and Path(found.stdout.strip()).resolve() == Path(path).resolve()


def _write_patch(repo, base, commit, path):
    """The diff as git prints it, byte for byte (a file in another encoding must not stop the export)."""
    diff = subprocess.run(['git', 'diff', '--binary', base, commit], cwd=repo, capture_output=True)
    if diff.returncode:
        return diff.stderr.decode(errors='replace').strip()[:300] or f'git diff exited {diff.returncode}'
    path.write_bytes(diff.stdout)
    return None


def _write_directory(run, main, commit):
    """RESULT/: the files of `commit`, replacing any earlier export."""
    from .scoring import materialize
    target, partial = run.root / 'RESULT', run.root / 'RESULT.partial'
    shutil.rmtree(partial, ignore_errors=True)
    materialize(main, commit, partial)
    shutil.rmtree(target, ignore_errors=True)
    partial.rename(target)
    return str(target)


def export(root, write_branches=True):
    run = Run(root)
    provenance = read_json(run.root / 'control' / 'provenance.json', {})
    project = provenance.get('project', {})
    # Where the branches go comes from run.json (read-only to agents), never from files agents can write.
    source = Path(run.config['project'])
    branch = 'swarm/' + run.config['id']
    history = run.versions()
    points = history.get('versions', [])
    best = points[-1] if points else None
    base = project.get('imported_commit')
    main, trunk = run.root / 'main', run.root / 'lines' / TRUNK
    summary = {'versions_recorded': max(0, len(points) - 1), 'best_version': best.get('version') if best else None,
               'best_score': best.get('score') if best else None, 'branches': {}, 'patches': {}}
    if base and best:
        error = _write_patch(main, base, best['commit'], run.root / 'RESULT.patch')
        if error:
            summary['patch_error'] = error
        else:
            summary['patches']['versions'] = str(run.root / 'RESULT.patch')
    trunk_head = git(trunk, 'rev-parse', 'HEAD', check=False).stdout.strip() if trunk.exists() else None
    if base and trunk_head:
        error = _write_patch(trunk, base, trunk_head, run.root / 'TRUNK.patch')
        if error:
            summary['trunk_patch_error'] = error
        else:
            summary['patches']['trunk'] = str(run.root / 'TRUNK.patch')
    # Checked again now: the project may have been moved, or lost its .git, during the run.
    to_repository = write_branches and project.get('git') and source.is_dir() and _is_repository_root(source)
    if write_branches and project.get('git') and not to_repository:
        summary['branch_error'] = f'{source} is no longer the root of a git repository; no branches were created'
    if to_repository:
        if best and best.get('version', 0) > 0:
            name = _free_branch(source, branch, best['commit'])
            # The last recorded version is the tip of main's run branch.
            git(main, 'update-ref', 'refs/swarm/final-version', best['commit'])
            result = subprocess.run([*FETCH, str(main), f'refs/swarm/final-version:refs/heads/{name}'], cwd=source, capture_output=True, text=True)
            if result.returncode == 0:
                summary['branches']['versions'] = name
            else:
                summary['branch_error'] = f'refs/heads/{name}: ' + result.stderr.strip()[:300]
        if trunk_head and trunk_head != base:
            git(trunk, 'update-ref', 'refs/swarm/final-trunk', trunk_head)
            name = _free_branch(source, branch + '-trunk', trunk_head)
            result = subprocess.run([*FETCH, str(trunk), f'refs/swarm/final-trunk:refs/heads/{name}'], cwd=source, capture_output=True, text=True)
            if result.returncode == 0:
                summary['branches']['trunk'] = name
            else:
                summary['trunk_branch_error'] = f'refs/heads/{name}: ' + result.stderr.strip()[:300]
    # Without a branch for the recorded versions (no repository, --no-export, or a failed fetch), the files of
    # the last recorded version go to RESULT/ in the run directory.
    if best and best.get('version', 0) > 0 and 'versions' not in summary['branches']:
        summary['directory'] = _write_directory(run, main, best['commit'])
    write_json(run.root / 'export.json', summary)
    write_result_markdown(run, summary)
    return summary


def write_result_markdown(run, summary):
    history = run.versions()
    audit = read_json(run.root / 'FINAL_AUDIT.json', {}) or {}
    usage = read_json(run.root / 'usage.json', {}) or {}
    lines = [f"# Run {run.config['id']}", '', f"Status: {run.state().get('status')}", f"Project: {run.config['project']}", '']
    lines += ['## Versions', '', '| version | time (min) | by | score | note |', '|---:|---:|---|---:|---|']
    for point in history.get('versions', []):
        note = (point.get('note') or '').replace('\n', ' ').replace('|', '/')[:120]
        lines.append(f"| {point['version']} | {point['elapsed_seconds'] / 60:.1f} | {point.get('worker')} | {point.get('score', '')} | {note} |")
    lines += ['']
    for kind, name in summary.get('branches', {}).items():
        lines.append(f'- Branch with the {"recorded versions" if kind == "versions" else "final trunk"}: `{name}` (in your repository)')
    for kind, path in summary.get('patches', {}).items():
        lines.append(f'- Patch ({kind}): `{path}`')
    if summary.get('directory'):
        lines.append(f"- Files of the last version: `{summary['directory']}`")
    for key, label in (('branch_error', 'Branch with the recorded versions not created'), ('trunk_branch_error', 'Trunk branch not created'),
                       ('patch_error', 'Patch of the recorded versions not written'), ('trunk_patch_error', 'Trunk patch not written')):
        if summary.get(key):
            lines.append(f'- **{label}:** {summary[key]}')
    lines += ['', f"Final audit: {audit.get('status', 'not run')}" + (f" (failed: {', '.join(audit['failed_checks'])})" if audit.get('failed_checks') else ''),
              f"Comparison cost: ${usage.get('total_cost_usd', 0):.2f}", '']
    (run.root / 'RESULT.md').write_text('\n'.join(lines))


def describe(root):
    return json.dumps(read_json(Path(root) / 'export.json', {}), indent=2)
