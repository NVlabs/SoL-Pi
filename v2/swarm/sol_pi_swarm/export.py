"""Hand the result back: new branches in the user's repository, patches and a short RESULT.md.

The user's current branch and working tree are never touched. For a git project two branches
are created: swarm/<run-id> (the recorded versions, one commit each) and swarm/<run-id>-trunk
(trunk as it was when the run ended, which may hold unrecorded work). For other projects the last
recorded version is copied to RESULT/ in the run directory.
"""
import json
import subprocess
from pathlib import Path

from .lines import TRUNK, git
from .run import Run
from .util import read_json, write_json


def _free_branch(repo, name):
    candidate, n = name, 1
    while subprocess.run(['git', 'rev-parse', '--verify', '--quiet', 'refs/heads/' + candidate], cwd=repo, capture_output=True).returncode == 0:
        n += 1
        candidate = f'{name}-{n}'
    return candidate


def export(root, write_branches=True):
    run = Run(root)
    provenance = read_json(run.root / 'control' / 'provenance.json', {})
    project = provenance.get('project', {})
    source = Path(project.get('source', run.config['project']))
    history = run.versions()
    points = history.get('versions', [])
    best = points[-1] if points else None
    base = project.get('imported_commit')
    main, trunk = run.root / 'main', run.root / 'lines' / TRUNK
    summary = {'versions_recorded': max(0, len(points) - 1), 'best_version': best.get('version') if best else None,
               'best_score': best.get('score') if best else None, 'branches': {}, 'patches': {}}
    if base and best:
        patch = git(main, 'diff', '--binary', base, best['commit'], check=False).stdout
        (run.root / 'RESULT.patch').write_text(patch)
        summary['patches']['versions'] = str(run.root / 'RESULT.patch')
    trunk_head = git(trunk, 'rev-parse', 'HEAD', check=False).stdout.strip() if trunk.exists() else None
    if base and trunk_head:
        patch = git(trunk, 'diff', '--binary', base, trunk_head, check=False).stdout
        (run.root / 'TRUNK.patch').write_text(patch)
        summary['patches']['trunk'] = str(run.root / 'TRUNK.patch')
    if write_branches and project.get('git') and source.is_dir():
        if best and best.get('version', 0) > 0:
            name = _free_branch(source, project['branch'])
            # The last recorded version is the tip of main's run branch.
            git(main, 'update-ref', 'refs/swarm/final-version', best['commit'])
            result = subprocess.run(['git', 'fetch', '-q', str(main), f'refs/swarm/final-version:refs/heads/{name}'], cwd=source, capture_output=True, text=True)
            if result.returncode == 0:
                summary['branches']['versions'] = name
            else:
                summary['branch_error'] = result.stderr.strip()[:300]
        if trunk_head and trunk_head != base:
            git(trunk, 'update-ref', 'refs/swarm/final-trunk', trunk_head)
            name = _free_branch(source, project['branch'] + '-trunk')
            result = subprocess.run(['git', 'fetch', '-q', str(trunk), f'refs/swarm/final-trunk:refs/heads/{name}'], cwd=source, capture_output=True, text=True)
            if result.returncode == 0:
                summary['branches']['trunk'] = name
            else:
                summary['trunk_branch_error'] = result.stderr.strip()[:300]
    elif best:
        target = run.root / 'RESULT'
        target.mkdir(exist_ok=True)
        archive = subprocess.run(['git', 'archive', '--format=tar', best['commit']], cwd=main, capture_output=True, check=True)
        subprocess.run(['tar', '-x', '-C', str(target)], input=archive.stdout, check=True)
        summary['directory'] = str(target)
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
    lines += ['', f"Final audit: {audit.get('status', 'not run')}" + (f" (failed: {', '.join(audit['failed_checks'])})" if audit.get('failed_checks') else ''),
              f"Comparison cost: ${usage.get('total_cost_usd', 0):.2f}", '']
    (run.root / 'RESULT.md').write_text('\n'.join(lines))


def describe(root):
    return json.dumps(read_json(Path(root) / 'export.json', {}), indent=2)
