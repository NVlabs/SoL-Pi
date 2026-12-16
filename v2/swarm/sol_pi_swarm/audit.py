# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Final audit after the supervisor stops: is the recorded result consistent, and did the run
use the configured models, efforts and limits? Writes FINAL_AUDIT.json and usage.json.
"""
import hashlib
import json
import sqlite3
import subprocess
from collections import defaultdict
from contextlib import closing

from . import scoring
from .config import MODEL_JUDGE, models_for
from .gateway import SCALE
from .lines import git
from .run import Run
from .runtime import records
from .runtime.pi import Pi
from .util import read_json, write_json


def usage_report(run):
    """Token usage and comparison cost by role and model, from the gateway ledger."""
    path = run.root / 'control' / 'usage.sqlite'
    totals = defaultdict(lambda: {'requests': 0, 'input_tokens': 0, 'cached_tokens': 0, 'cache_write_tokens': 0, 'output_tokens': 0,
                                  'reasoning_tokens': 0, 'cost_usd': 0.0, 'unpriced_requests': 0, 'usage_missing': 0})
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path)) as c:
        rows = c.execute('SELECT actor,model,charged,status,usage FROM requests').fetchall()
    for actor, model, charged, status, usage in rows:
        role = 'coordinator' if actor == 'main' else 'model_judge' if actor == MODEL_JUDGE else 'preflight' if actor == 'probe' else 'workers'
        key = f"{role}/{model}"
        item = totals[key]
        item['requests'] += 1
        if not usage:
            item['usage_missing'] += 1
            continue
        usage = json.loads(usage)
        details = usage.get('input_tokens_details') or {}
        item['input_tokens'] += usage.get('input_tokens', 0)
        item['cached_tokens'] += details.get('cached_tokens', 0) or 0
        item['cache_write_tokens'] += details.get('cache_write_tokens', 0) or 0
        item['output_tokens'] += usage.get('output_tokens', 0)
        item['reasoning_tokens'] += (usage.get('output_tokens_details') or {}).get('reasoning_tokens', 0) or 0
        if charged is None:
            item['unpriced_requests'] += 1
        else:
            item['cost_usd'] += charged / SCALE
    total = sum(v['cost_usd'] for v in totals.values())
    return {'by_role_and_model': dict(totals), 'total_cost_usd': round(total, 4),
            'basis': 'Token usage recorded by the gateway, priced with the configured comparison rates; not an invoice.'}


def version_checks(run):
    history = run.versions()
    points = history.get('versions', [])
    repo = run.root / 'main'
    checks = {'version_zero_present': bool(points) and points[0].get('version') == 0}
    checks['ordered_times'] = all(a['elapsed_seconds'] <= b['elapsed_seconds'] for a, b in zip(points, points[1:]))
    checks['parent_chain'] = all(b.get('parent') == a['commit'] for a, b in zip(points, points[1:]))
    trees = []
    for point in points:
        result = git(repo, 'rev-parse', point['commit'] + '^{tree}', check=False)
        trees.append(result.returncode == 0 and result.stdout.strip() == point['tree'])
    checks['version_commits_match_trees'] = all(trees)
    checks['best_is_last_version'] = bool(points) and run.best().get('version') == points[-1]['version']
    # No recorded version changes the files the check and the scorer depend on (task.protected and the commands' scripts).
    checks['protected_files_unchanged'] = all(not scoring.protected_changes(run.root, run.config, point['tree'], repo)[2]
                                              for point in points[1:])
    if run.scored:
        checks['strict_improvements'] = all(scoring.improves(b, a, run.direction) for a, b in zip(points, points[1:]))
        records = []
        for point in points[1:]:
            entry = read_json(run.root / 'candidates' / point['candidate'] / 'candidate.json', {}) or {}
            records.append(entry.get('tree') == point['tree'] and entry.get('evaluation', {}).get('score') == point.get('score'))
        checks['versions_match_candidate_records'] = all(records)
    return checks, points


def team_checks(run):
    slots = run.slots()
    history = slots.team.audit()
    checks = {k: v for k, v in history.items() if not k.startswith('peak_')}
    with slots.store.db() as db:
        checks['bounded_worker_slots'] = not db.execute("SELECT worker,state,count(*) FROM tasks WHERE state IN ('leased','pending') GROUP BY worker,state HAVING count(*)>1").fetchall()
        checks['no_active_task_after_shutdown'] = db.execute("SELECT count(*) FROM tasks WHERE state='leased'").fetchone()[0] == 0
        owners = {r['id']: (r['worker'], r['generation']) for r in db.execute('SELECT id,worker,generation FROM tasks')}
        started = {r[0] for r in db.execute('SELECT DISTINCT worker FROM tasks WHERE attempts>0')}
    with closing(sqlite3.connect(run.root / 'control' / 'usage.sqlite')) as c:
        calls = c.execute('SELECT actor,generation,task,model FROM requests').fetchall()
    main_models, worker_models = models_for(run.config, 'main'), models_for(run.config, 'worker')
    judge_models = models_for(run.config, MODEL_JUDGE)

    def judged(task, generation):
        # worker.model_handoff judgments are recorded as task "<worker>:<task>" with that worker invocation's generation.
        worker, _, task_id = (task or '').partition(':')
        return owners.get(task_id) == (worker, generation)
    checks['model_call_attribution'] = all((actor == 'main' and task is None and model in main_models) or
                                           (actor == MODEL_JUDGE and model in judge_models and judged(task, generation)) or
                                           (owners.get(task) == (actor, generation) and model in worker_models)
                                           for actor, generation, task, model in calls if actor != 'probe')
    return checks, {**history, 'workers_with_tasks': len(started)}


def session_checks(run):
    config, checks = run.config, {}
    coordinator = config['models'][config['coordinator']['model']]
    if config['coordinator']['runtime'] == 'pi':
        proof = Pi.session_audit(run.root / 'sessions' / 'main.jsonl')
        checks['one_coordinator_session'] = len(set(proof['session_ids'])) == 1
        checks['coordinator_model'] = set(proof['models']) <= {coordinator['id']} and bool(proof['models'])
        checks['coordinator_effort'] = set(proof['efforts']) <= {config['coordinator']['thinking']}
        if not run.single:
            policy = (run.root / 'control' / 'coordinator-policy.md').read_text()
            digest = hashlib.sha256(policy.encode()).hexdigest()
            checks['coordinator_policy_loaded'] = bool(proof['requests']) and any(r.get('policy_sha256') == digest for r in proof['requests'])
            from .coordinator_tools import LONG_WAIT_MAX
            checks['bounded_coordinator_shell'] = all(r.get('blocked') or 0 < r.get('timeout_seconds', 0) <= LONG_WAIT_MAX + 60 for r in proof['shell_receipts'])
            messages = coordinator['api'] == 'anthropic-messages'
            checks['coordinator_requests_use_configured_effort'] = bool(proof['requests']) and all(
                (r.get('thinking') == 'adaptive' or not messages) and r.get('effort') == config['coordinator']['thinking'] for r in proof['requests'])
    else:
        checks.update(codex_coordinator_checks(run, coordinator))
    allowed_models = models_for(config, 'worker')
    allowed_efforts = {config['worker']['thinking']} | {config['models'][k].get('thinking') or config['worker']['thinking'] for k in config['team']['task_models']}
    handoff = config['worker'].get('model_handoff')
    if handoff:
        # A handoff or an escalation sets its own thinking level in the worker's session.
        allowed_efforts |= {handoff['thinking'], *([handoff['upgrade_thinking']] if handoff.get('upgrade_to') else [])}
    models, efforts, custom, sessions = set(), set(), set(), 0
    for path in (run.root / 'sessions').glob('w*.jsonl'):
        sessions += 1
        proof = Pi.session_audit(path)
        models |= set(proof['models'])
        efforts |= set(proof['efforts'])
        for line in path.read_text(errors='replace').splitlines():
            if '"customType"' in line:
                try:
                    custom.add(json.loads(line).get('customType', ''))
                except ValueError:
                    pass
    checks['worker_models'] = models <= allowed_models
    checks['worker_efforts'] = efforts <= allowed_efforts
    if config['runtimes']['pi']['sol_pi'] and models:
        checks['sol_pi_active_in_workers'] = any('sol-pi' in x for x in custom)
    if not config['runtimes']['pi']['sol_pi']:
        checks['sol_pi_absent'] = not any('sol-pi' in x for x in custom)
    return checks, {'worker_sessions': sessions, 'worker_models_seen': sorted(models)}


def codex_coordinator_checks(run, coordinator):
    """One resumed Codex thread, the configured model and effort, and the policy as developer instructions."""
    threads = set()
    for path in (run.root / 'logs').glob('main-turn*.jsonl'):
        threads |= {r['thread_id'] for r in records(path) if r.get('type') == 'thread.started'}
    policy = (run.root / 'control' / 'coordinator-policy.md').read_text()
    contexts, policy_seen = set(), False
    for path in (run.root / 'codex-home' / 'sessions').rglob('*.jsonl'):
        if not any(thread in path.name for thread in threads):
            continue
        for row in records(path):
            payload = row.get('payload', {})
            if row.get('type') == 'turn_context':
                contexts.add((payload.get('model'), payload.get('effort')))
            if row.get('type') == 'response_item' and payload.get('role') == 'developer':
                text = '\n'.join(item.get('text', '') for item in payload.get('content', []) if isinstance(item, dict))
                policy_seen |= policy in text
    return {'one_coordinator_session': len(threads) == 1,
            'coordinator_model': bool(contexts) and {m for m, _ in contexts} == {coordinator['id']},
            'coordinator_effort': bool(contexts) and {e for _, e in contexts} == {run.config['coordinator']['thinking']},
            'coordinator_policy_loaded': policy_seen}


def isolation_checks(run):
    if run.config['isolation']['mode'] == 'none':
        return {}
    starts, isolated = 0, 0
    for line in (run.root / 'events.jsonl').read_text().splitlines():
        event = json.loads(line)
        starts += event['type'] == 'actor_start'
        isolated += event['type'] == 'actor_isolation'
    return {'every_actor_isolated': starts == isolated}


def processes_stopped(run):
    health = read_json(run.root / 'health.json', {}) or {}
    remaining = [pid for pid in health.get('live', {}).values()
                 if subprocess.run(['ps', '-p', str(pid)], capture_output=True).returncode == 0]
    return {'recorded_processes_stopped': not remaining}


def audit(root):
    run = Run(root)
    state = run.state()
    checks, report = {}, {}
    version, points = version_checks(run)
    checks.update(version)
    if not run.single:
        team, history = team_checks(run)
        checks.update(team)
        report['team'] = history
    sessions, seen = session_checks(run)
    checks.update(sessions)
    report.update(seen)
    checks.update(isolation_checks(run))
    checks.update(processes_stopped(run))
    usage = usage_report(run)
    write_json(run.root / 'usage.json', usage)
    failed = sorted(k for k, v in checks.items() if not v)
    best = run.best()
    result = {'status': 'passed' if not failed else 'failed', 'failed_checks': failed, 'checks': checks,
              'run_status': state.get('status'), 'interruption_reason': state.get('interruption_reason'),
              'elapsed_seconds': state.get('actual_elapsed_seconds'), 'versions_recorded': len(points) - 1,
              'best': {k: best.get(k) for k in ('version', 'commit', 'line', 'worker', 'score', 'summary', 'note')},
              'cost_usd': usage.get('total_cost_usd'), **report}
    write_json(run.root / 'FINAL_AUDIT.json', result)
    return result

