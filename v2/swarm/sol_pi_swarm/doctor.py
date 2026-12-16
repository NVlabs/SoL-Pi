# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Readiness checks: tools on this machine, then one real call per model through the gateway.

The model probes use a short-lived 'probe' identity and never touch the research state; their
sessions and outputs are kept under preflight/ for diagnosis.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import isolation
from .gateway import Gateway
from .model_handoff import call_judge, parse_decision
from .runtime import TOKEN_ENV, records
from .runtime.codex import Codex
from .runtime.pi import Pi
from .util import is_secret_name, write_json

MARKER = 'SWARM_READY'
NODE_MINIMUM = (22, 19)   # Pi 1.3.0 declares node >= 22.19.0


def _version(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        return (result.stdout or result.stderr).strip().splitlines()[0] if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def used_models(config):
    """Keys of every model a run may call, the handoff models and the judge included."""
    keys = {config['coordinator']['model'], config['worker']['model'], config['reducer']['model'], *config['team']['task_models']}
    handoff = config['worker'].get('model_handoff')
    if handoff:
        if handoff['downgrade']:   # `to` and the judge serve only the downgrade; escalation reads the session alone
            keys |= {handoff['to'], handoff['judge']}
        if handoff.get('upgrade_to'):
            keys.add(handoff['upgrade_to'])
    return keys


def used_providers(config):
    return sorted({config['models'][k]['provider'] for k in used_models(config)})


def tool_checks(config):
    """[(name, ok, detail)] for everything the run needs on this machine."""
    checks = [('python >= 3.11', sys.version_info >= (3, 11), sys.version.split()[0])]
    checks.append(('git', shutil.which('git') is not None, _version(['git', '--version']) or 'not found'))
    node = _version(['node', '--version'])
    found = re.match(r'v?(\d+)\.(\d+)', node or '')
    have = (int(found.group(1)), int(found.group(2))) if found else (0, 0)
    checks.append(('node >= %d.%d' % NODE_MINIMUM, have >= NODE_MINIMUM, node or 'not found'))
    pi = config['runtimes']['pi']
    version = _version([pi['executable'], '--version'])
    checks.append(('pi', version is not None, f"{pi['executable']} {version or 'not runnable'} (tested with 1.3.0)"))
    if pi['sol_pi']:
        path = Path(pi['sol_pi_path'] or '')
        checks.append(('SoL-Pi', path.is_dir() and (path / 'package.json').is_file(),
                       str(path) if path.is_dir() else f'{path} not found; install it or set runtime.pi.sol_pi = false'))
    if config['coordinator']['runtime'] == 'codex':
        codex = _version([config['runtimes']['codex']['executable'], '--version'])
        checks.append(('codex', codex is not None, codex or 'not found'))
    if config['isolation']['mode'] == 'bubblewrap':
        checks.append(('bubblewrap', isolation.available(), 'bwrap on Linux' if isolation.available() else 'needs Linux with bwrap'))
    for name in used_providers(config):
        path = Path(config['providers'][name]['key_file'])
        if not path.is_file():
            checks.append((f'key for {name}', False, f'{path} does not exist'))
            continue
        lines = [x for x in path.read_text().splitlines() if x.strip()]
        loose = path.stat().st_mode & 0o077
        checks.append((f'key for {name}', len(lines) == 1, f'{path}' + (' (readable by others; chmod 600 recommended)' if loose else '')))
    return checks


def probe_targets(config):
    """(label, runtime name, model key, thinking) for every model the run will call."""
    targets = [('coordinator', config['coordinator']['runtime'], config['coordinator']['model'], config['coordinator']['thinking']),
               ('worker', 'pi', config['worker']['model'], config['worker']['thinking'])]
    if config['reducer']['model'] != config['worker']['model']:
        targets.append(('reducer', 'pi', config['reducer']['model'], 'low'))
    for key in config['team']['task_models']:
        if key not in (config['worker']['model'], config['reducer']['model']):
            targets.append((f'task model {key}', 'pi', key, config['models'][key].get('thinking') or config['worker']['thinking']))
    handoff = config['worker'].get('model_handoff')
    if handoff:
        probed = {(t[1], t[2]) for t in targets}   # a model the coordinator reaches through Codex still needs a Pi probe
        for label, key, thinking in (('handoff model', handoff['to'] if handoff['downgrade'] else None, handoff['thinking']),
                                     ('handoff upgrade model', handoff.get('upgrade_to'), handoff['upgrade_thinking'])):
            if key and ('pi', key) not in probed:
                targets.append((label, 'pi', key, thinking))
                probed.add(('pi', key))
    return targets


def probe_judge(gateway, config, timeout=180):
    """One handoff-judge call in the judge's own API (the supervisor sends it without Pi)."""
    handoff = config['worker']['model_handoff']
    model = config['models'][handoff['judge']]
    token = gateway.ledger.identity('probe', 'probe')   # the run is not active yet; probes may call every model
    answer, error = '', None
    try:
        answer = call_judge(gateway.url, token, model, handoff['judge_thinking'],
                            'Connectivity check only. Reply with {"handoff": false, "phase": "check", "reason": "check"}.', timeout)
    except Exception as exc:  # reported, never raised: a failed probe is a readiness result
        error = f'{type(exc).__name__}: {exc}'[:300]
    finally:
        gateway.ledger.revoke(token)
    passed = error is None and parse_decision(answer) is not None
    return {'target': 'handoff judge', 'model': model['id'], 'passed': passed, 'answer': answer.strip()[:80],
            'error': None if passed else (error or 'reply is not a judge decision'), 'returncode': 0 if error is None else None, 'log': None}


def probe_models(root, config, timeout=180):
    """One real call per target through a temporary gateway; returns result dicts."""
    root = Path(root)
    (root / 'control').mkdir(parents=True, exist_ok=True)
    folder = root / 'preflight'
    folder.mkdir(exist_ok=True)
    pi = Pi(config)
    if not (root / 'pi-agent' / 'settings.json').exists():
        pi.prepare_agent_dir(root)
    gateway = Gateway(root, config)
    gateway.start()
    write_json(root / 'control' / 'gateway.json', {'url': gateway.url, 'socket': str(gateway.socket_path)})
    pi.bind_gateway(root, gateway.url)
    results = []
    try:
        token = gateway.ledger.identity('probe', 'probe')
        env = {k: v for k, v in os.environ.items() if not is_secret_name(k)}
        env.update(PI_CODING_AGENT_DIR=str(root / 'pi-agent'), PI_TELEMETRY='0', SWARM_ROOT=str(root), **{TOKEN_ENV: token})
        env['NO_PROXY'] = env['no_proxy'] = 'localhost,127.0.0.1,::1'
        prompt = f'Connectivity check only. Do not use tools. Reply exactly {MARKER}.'
        for label, runtime, key, thinking in probe_targets(config):
            # One retry: a single slow or dropped provider response should not block a run.
            for attempt in (1, 2):
                result = probe_one(root, config, folder, pi, env, prompt, label, runtime, key, thinking, timeout)
                if result['passed']:
                    break
            result['attempts'] = attempt
            results.append(result)
        if config['worker'].get('model_handoff') and config['worker']['model_handoff']['downgrade']:
            for attempt in (1, 2):
                result = probe_judge(gateway, config, timeout)
                if result['passed']:
                    break
            result['attempts'] = attempt
            results.append(result)
        snapshot = gateway.ledger.snapshot()
        metered = snapshot['requests'].get('settled', 0) + snapshot['requests'].get('settled_unpriced', 0)
        results.append({'target': 'gateway metering', 'model': None, 'passed': metered >= sum(r['passed'] for r in results),
                        'answer': f"{metered} metered requests", 'error': None if metered else 'no usage recorded', 'returncode': 0, 'log': None})
    finally:
        gateway.close()
        (root / 'control' / 'gateway.json').unlink(missing_ok=True)
    write_json(folder / 'model-readiness.json', {'results': results, 'passed': all(r['passed'] for r in results)})
    return results


def answered_ready(answer):
    """True for the marker, also with the trailing period a model may copy from the prompt."""
    return answer.strip().rstrip('.') == MARKER


def probe_one(root, config, folder, pi, env, prompt, label, runtime, key, thinking, timeout):
    model_id = config['models'][key]['id']
    session = folder / f"probe-{label.replace(' ', '-')}.jsonl"
    log = session.with_suffix('.out')
    if runtime == 'codex':
        codex = Codex(config)
        codex.prepare(root)
        if not (root / 'control' / 'coordinator-policy.md').exists():
            (root / 'control' / 'coordinator-policy.md').write_text('Connectivity check.')
        args, stdin = codex.coordinator_command(root, None, prompt)
        run_env = codex.environment(root, env)
    else:
        args, stdin, run_env = pi.probe_command(root, session, key, thinking, prompt), None, env
    try:
        # Pi reads a non-terminal stdin to its end before it starts; give it an empty one, as the supervisor does,
        # so that a probe started from a pipe that stays open (CI, ssh) does not wait for its timeout.
        feed = {'input': stdin} if stdin is not None else {'stdin': subprocess.DEVNULL}
        done = subprocess.run(args, cwd=folder, env=run_env, capture_output=True, text=True, timeout=timeout, **feed)
        log.write_text(done.stdout)
        session.with_suffix('.stderr').write_text(done.stderr)
        returncode = done.returncode
    except subprocess.TimeoutExpired:
        log.write_text('')
        returncode = None
    if runtime == 'codex':
        rows = records(log)
        texts = [r['item'].get('text', '') for r in rows if r.get('type') == 'item.completed' and r.get('item', {}).get('type') == 'agent_message']
        answer, model = (texts[-1] if texts else ''), model_id
        error = next((str(r.get('message') or r.get('error')) for r in rows if r.get('type') in ('error', 'turn.failed')), None)
    else:
        last, answer = Pi.final_answer(log)
        model, error = last.get('model'), last.get('errorMessage')
    if returncode is None:
        error = f'no answer within {timeout} s'
    passed = returncode == 0 and answered_ready(answer) and model == model_id
    return {'target': label, 'model': model_id, 'passed': passed, 'answer': answer.strip()[:80],
            'error': error if not passed else None, 'returncode': returncode, 'log': str(log)}


def standalone(config, models=True):
    """`sol-pi-swarm doctor` without a run: tool checks, then model probes in a throwaway directory."""
    tools = tool_checks(config)
    results = []
    if models and all(ok for name, ok, _ in tools if name.startswith('key') or name == 'pi'):
        with tempfile.TemporaryDirectory(prefix='sol-pi-swarm-doctor-') as root:
            results = probe_models(root, config)
    return tools, results
