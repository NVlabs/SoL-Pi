# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""sol-pi-swarm: run a coordinator-led agent team on a project directory.

  sol-pi-swarm init [DIR]          write swarm.toml and TASK.md templates into a project
  sol-pi-swarm run [DIR]           prepare a run, check readiness, run the team, audit, export
  sol-pi-swarm status [RUN]        progress of a run (default: the latest run)
  sol-pi-swarm stop [RUN]          stop a running run; recorded versions are kept and exported
  sol-pi-swarm resume RUN          restart the supervisor of an interrupted run (after its deadline: audit and export)
  sol-pi-swarm dashboard [RUN]     serve the live dashboard for a run
  sol-pi-swarm doctor              check tools, keys and every configured model
  sol-pi-swarm list                list runs
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import doctor
from .config import layered, project_file_config, resolve, user_config_path
from .setup import default_runs_dir, mark_failed, prepare, record_baseline
from .util import lock_held, now, read_json, write_json

SWARM_TOML = '''# SoL-Pi Swarm task configuration. Every key is optional except where noted.
# Defaults (models, team size, runtime) come from ~/.config/sol-pi-swarm/config.toml.

[task]
statement = "TASK.md"          # the task description, relative to this directory
time_limit = "2h"              # e.g. 30m, 2h, 1h30m
# check = "pytest -q"          # optional: must pass before `accept` records a version, and after each merge
# check_timeout = "10m"
# guidance = "..."             # optional: how to size the team for this task

# Optional scorer. Without it the coordinator records versions with `accept`.
# [evaluation]
# command = "./score.sh"       # runs in a fresh copy of a candidate; last stdout line: a number or {"score": ...}
# direction = "maximize"       # or "minimize"
# timeout = "10m"
# parallel = 4

[team]
# max_workers = 20             # an upper bound (default 20); the coordinator decides how many workers to create
'''

TASK_MD = '''# Task

Describe what the team should achieve, how success is judged, and any rules
(files that must not change, interfaces to keep, tools that are not available).
'''


def find_run(value):
    if value:
        path = Path(value).expanduser()
        if (path / 'run.json').exists():
            return path.resolve()
        candidate = default_runs_dir() / value
        if (candidate / 'run.json').exists():
            return candidate.resolve()
        raise SystemExit(f'No run at {value}')
    runs = all_runs()
    if not runs:
        raise SystemExit('No runs yet')
    return runs[-1].resolve()


def all_runs():
    """Runs in the default directory, oldest first by creation (run.json is written once and never changes)."""
    return sorted((p for p in default_runs_dir().glob('*') if (p / 'run.json').exists()), key=lambda p: (p / 'run.json').stat().st_mtime)


def read_task(project, data, task_arg):
    if task_arg:
        path = Path(task_arg).expanduser()
        try:
            if path.is_file():
                return path.read_text()
        except OSError:          # e.g. a long statement given as text is not a valid file name
            pass
        return task_arg
    statement = (data.get('task') or {}).get('statement', 'TASK.md')
    path = project / statement
    if not path.is_file():
        raise SystemExit(f'No task statement: write {path} or pass --task "..."')
    return path.read_text()


def overrides_from(args):
    data = {}

    def put(section, key, value):
        if value is not None:
            data.setdefault(section, {})[key] = value
    put('task', 'time_limit', args.time)
    put('task', 'check', args.check)
    put('team', 'max_workers', args.max_workers)          # max_concurrent is capped at max_workers when resolved
    if args.single:
        put('team', 'mode', 'single')
    put('evaluation', 'command', args.score_cmd)
    put('evaluation', 'direction', args.direction)         # unset: the configured direction (default maximize)
    if args.no_sol_pi:
        data.setdefault('runtime', {}).setdefault('pi', {})['sol_pi'] = False
    put('isolation', 'mode', args.isolation)
    if args.dashboard_port is not None:
        put('dashboard', 'port', args.dashboard_port)
    return data


def print_checks(tools, probes):
    for name, ok, detail in tools:
        print(f"  {'ok  ' if ok else 'FAIL'} {name}: {detail}")
    for result in probes:
        detail = result['answer'] if result['passed'] else (result.get('error') or result['answer'] or f"exit {result['returncode']}")
        model = f" ({result['model']})" if result.get('model') else ''
        print(f"  {'ok  ' if result['passed'] else 'FAIL'} {result['target']}{model}: {detail}")


def supervisor_alive(root):
    """The supervisor holds control/supervisor.lock for as long as it runs; a crashed one releases it."""
    return lock_held(root / 'control' / 'supervisor.lock')


def orphaned(root, state):
    """state.json says running, but no supervisor runs it (killed, crashed, or the machine restarted)."""
    return state.get('status') == 'running' and not supervisor_alive(root)


def status_line(root):
    state = read_json(root / 'state.json', {}) or {}
    if state.get('status') == 'failed':
        return f"[{time.strftime('%H:%M:%S')}] failed before starting: {state.get('failure', 'unknown reason')}"
    if orphaned(root, state):
        return (f"[{time.strftime('%H:%M:%S')}] stopped unexpectedly (no supervisor is running); "
                f"`sol-pi-swarm resume {root.name}` continues it, or audits and exports it after its deadline")
    versions = (read_json(root / 'versions.json', {}) or {}).get('versions', [])
    usage = read_json(root / 'control' / 'usage-status.json', {}) or {}
    health = read_json(root / 'health.json', {}) or {}
    elapsed = time.time() - state.get('start_epoch', time.time()) if state.get('status') == 'running' else state.get('actual_elapsed_seconds', 0)
    best = versions[-1] if versions else {}
    score = f", best score {best['score']}" if best.get('score') is not None else ''
    return (f"[{time.strftime('%H:%M:%S')}] {state.get('status', 'preparing')}: {elapsed / 60:.0f}/{state.get('duration_seconds', 0) / 60:.0f} min, "
            f"{health.get('count', 0)} agents running, {max(0, len(versions) - 1)} versions recorded{score}, ${usage.get('settled_usd', 0):.2f}")


def finish(root):
    """Audit, then export. A failing audit is reported but never prevents the export of recorded versions."""
    from .audit import audit
    from .export import export
    try:
        result = audit(root)
    except Exception as error:
        reason = f'audit raised {type(error).__name__}: {error}'[:300]
        write_json(root / 'FINAL_AUDIT.json', {'status': 'error', 'failed_checks': [reason]})
        result = {'run_status': (read_json(root / 'state.json', {}) or {}).get('status'), 'status': 'error', 'failed_checks': [reason],
                  'versions_recorded': max(0, len((read_json(root / 'versions.json', {}) or {}).get('versions', [])) - 1), 'cost_usd': None}
    summary = export(root, write_branches=not read_json(root / 'control' / 'no-export', False))
    print(f"\nRun finished: {result['run_status']}. Final audit {result['status']}" + (f" (failed: {', '.join(result['failed_checks'])})" if result['failed_checks'] else '') + '.')
    print(f"Versions recorded: {result['versions_recorded']}. Comparison cost: ${result.get('cost_usd') or 0:.2f}.")
    for kind, name in summary.get('branches', {}).items():
        print(f'Branch in your project ({kind}): {name}')
    for key in ('branch_error', 'trunk_branch_error', 'patch_error', 'trunk_patch_error'):
        if summary.get(key):
            print(f"Export problem ({key.replace('_', ' ')}): {summary[key]}", file=sys.stderr)
    if summary.get('directory'):
        print(f"Files of the last recorded version: {summary['directory']}")
    print(f'Details: {root}/RESULT.md')


def supervise(root, resume=False):
    from .supervisor import Supervisor
    supervisor = Supervisor(root)
    signal.signal(signal.SIGTERM, lambda *_: supervisor.stop.set())
    signal.signal(signal.SIGINT, lambda *_: supervisor.stop.set())
    try:
        supervisor.supervise(resume=resume)
    finally:
        # Also after an error inside the run: once the run is finalized, what it recorded is audited and exported.
        if supervisor.finalized:
            finish(root)


def start(root, detach, resume=False):
    if detach:
        log = root / 'supervisor.log'
        env = dict(os.environ)
        package_parent = str(Path(__file__).resolve().parents[1])
        env['PYTHONPATH'] = os.pathsep.join(x for x in (package_parent, env.get('PYTHONPATH')) if x)
        with log.open('ab') as out:
            subprocess.Popen([sys.executable, '-m', 'sol_pi_swarm.cli', '_supervise', str(root), *(['--resume'] if resume else [])],
                             stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True, cwd=root, env=env)
        print(f'Running in the background. Progress: sol-pi-swarm status {root}   Stop: sol-pi-swarm stop {root}')
        return
    stop_printer = threading.Event()

    def printer():
        while not stop_printer.wait(60):
            print(status_line(root), flush=True)
    threading.Thread(target=printer, daemon=True).start()
    print('Press Ctrl-C to stop early; recorded versions are kept.')
    try:
        supervise(root, resume)
    finally:
        stop_printer.set()


def cmd_init(args):
    project = Path(args.dir or '.').resolve()
    for name, text in (('swarm.toml', SWARM_TOML), ('TASK.md', TASK_MD)):
        path = project / name
        if path.exists():
            print(f'{path} exists; left unchanged')
        else:
            path.write_text(text)
            print(f'Wrote {path}')


def cmd_run(args):
    project = Path(args.dir or '.').resolve()
    data = project_file_config(project)
    statement = read_task(project, data, args.task)
    print(f'Preparing a run for {project} ...')
    root = prepare(project, statement, data, overrides_from(args), args.runs_dir, args.label, copy_ignored=not args.no_ignored)
    if args.no_export:
        (root / 'control' / 'no-export').write_text('true')
    config = json.loads((root / 'run.json').read_text())
    print(f'Run directory: {root}')
    tools = doctor.tool_checks(config)
    probes = [] if args.skip_doctor else (doctor.probe_models(root, config) if all(ok for _, ok, _ in tools) else [])
    print('Readiness:')
    print_checks(tools, probes)
    if not all(ok for _, ok, _ in tools) or not all(r['passed'] for r in probes):
        mark_failed(root, 'readiness check failed (details under preflight/)')
        raise SystemExit('Readiness failed; fix the items marked FAIL (details under preflight/ in the run directory).')
    if config.get('evaluation'):
        print('Scoring the project as imported (version 0) ...')
    point = record_baseline(root)
    if point.get('score') is not None or config.get('evaluation'):
        print(f"Version 0: {'score ' + str(point.get('score')) if point.get('correct') else 'invalid: ' + str((read_json(root / 'control' / 'baseline.json', {}) or {}).get('evaluation', {}).get('reason'))}")
    port = config['dashboard']['port']
    if port:
        print(f'Dashboard: http://127.0.0.1:{port}/ (another free port if this one is busy; see sol-pi-swarm status)')
    start(root, args.detach)


def cmd_resume(args):
    root = find_run(args.run)
    state = read_json(root / 'state.json', {}) or {}
    if state.get('status') != 'running':
        raise SystemExit(f"Run is {state.get('status', 'not started')}; only an interrupted run can be resumed")
    if supervisor_alive(root):
        raise SystemExit('The run is still running; `sol-pi-swarm status` shows its progress')
    if time.time() >= state.get('deadline_epoch', 0):
        # Too late to continue: record the interruption, commit the work lines, audit and export what was recorded.
        from .supervisor import Supervisor
        supervisor = Supervisor(root)
        with supervisor.run.lock('supervisor'):     # one recovery at a time
            state = read_json(root / 'state.json', {}) or {}
            if state.get('status') != 'running':
                raise SystemExit(f"Run is {state.get('status', 'not started')}")
            state.update(status='interrupted', interruption_reason='supervisor_exited_unexpectedly', recovered_at=now())
            write_json(root / 'state.json', state)
            print('The deadline has passed; auditing and exporting what the run recorded.')
            supervisor.finalize()
        finish(root)
        return
    start(root, args.detach, resume=True)


def cmd_status(args):
    root = find_run(args.run)
    print(f'Run {root.name}  ({root})')
    print(status_line(root))
    dashboard = read_json(root / 'control' / 'dashboard.json', {}) or {}
    if dashboard.get('url'):
        print(f"Dashboard: {dashboard['url']}")
    events = (root / 'events.jsonl').read_text().splitlines()[-args.events:] if args.events > 0 and (root / 'events.jsonl').exists() else []
    for line in events:
        event = json.loads(line)
        details = ', '.join(f'{k}={v}' for k, v in event.items() if k not in ('time', 'type') and v is not None)[:160]
        print(f"  {event['time'][11:19]} {event['type']} {details}")
    if (root / 'RESULT.md').exists():
        print(f'Result: {root}/RESULT.md')


def cmd_stop(args):
    root = find_run(args.run)
    state = read_json(root / 'state.json', {}) or {}
    if state.get('status') != 'running':
        raise SystemExit(f"Run is {state.get('status', 'not started')}")
    if not supervisor_alive(root):
        # Never signal the recorded pid: after a crash or a restart it can belong to another process.
        raise SystemExit(f'No supervisor is running this run (it stopped unexpectedly). `sol-pi-swarm resume {root.name}` '
                         'continues it, or audits and exports it after its deadline.')
    os.kill(state['pid'], signal.SIGTERM)
    print('Stop requested; the supervisor stops all agents, then audits and exports.')


def cmd_dashboard(args):
    from .dashboard import serve
    root = find_run(args.run)
    server = serve(root, args.port)
    print(f'Dashboard for {root.name}: http://127.0.0.1:{server.server_port}/  (Ctrl-C to quit)')
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def cmd_doctor(args):
    project = Path(args.dir or '.').resolve()
    data = project_file_config(project)
    config = resolve(layered(data), project, 'TASK.md', 'doctor')
    print(f'User config: {user_config_path()}' + ('' if user_config_path().is_file() else ' (not found; using built-in defaults)'))
    tools, probes = doctor.standalone(config, models=not args.no_models)
    print_checks(tools, probes)
    ok = all(ok for _, ok, _ in tools) and all(r['passed'] for r in probes)
    print('Ready.' if ok else 'Not ready.')
    if not ok:
        raise SystemExit(1)


def cmd_list(args):
    for root in all_runs():
        print(f'{root.name:60} {status_line(root)}')


def main(argv=None):
    # Status lines must reach a log file as they happen, not when a buffer fills.
    sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(prog='sol-pi-swarm', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('init', help='write swarm.toml and TASK.md templates')
    p.add_argument('dir', nargs='?')
    p = sub.add_parser('run', help='run the team on a project directory')
    p.add_argument('dir', nargs='?', help='project directory (default: current directory)')
    p.add_argument('--task', help='task statement: a file path or the text itself (default: TASK.md)')
    p.add_argument('--time', help='time limit, e.g. 45m or 2h')
    p.add_argument('--check', help='command that must pass before `accept` records a version, and after each merge')
    p.add_argument('--score-cmd', help='scoring command (enables submit/promote)')
    p.add_argument('--direction', choices=['maximize', 'minimize'])
    p.add_argument('--max-workers', type=int)
    p.add_argument('--single', action='store_true', help='one agent, no workers (needs features.single_mode)')
    p.add_argument('--no-sol-pi', action='store_true', help='run workers on plain Pi for this run')
    p.add_argument('--isolation', choices=['none', 'bubblewrap'])
    p.add_argument('--dashboard-port', type=int)
    p.add_argument('--runs-dir', help=f'where run directories go (default {default_runs_dir()})')
    p.add_argument('--label')
    p.add_argument('--no-ignored', action='store_true', help='do not copy files git ignores (dependencies) into work lines')
    p.add_argument('--no-export', action='store_true', help='do not create branches in the project repository')
    p.add_argument('--skip-doctor', action='store_true', help='skip the model readiness calls')
    p.add_argument('--detach', action='store_true', help='run in the background')
    for name in ('status', 'stop', 'dashboard'):
        p = sub.add_parser(name)
        p.add_argument('run', nargs='?', help='run directory or run ID (default: latest)')
        if name == 'status':
            p.add_argument('--events', type=int, default=12)
        if name == 'dashboard':
            p.add_argument('--port', type=int, default=8890)
    p = sub.add_parser('resume')
    p.add_argument('run')
    p.add_argument('--detach', action='store_true')
    p = sub.add_parser('doctor', help='check tools, keys and models')
    p.add_argument('dir', nargs='?', help='project directory whose swarm.toml to include')
    p.add_argument('--no-models', action='store_true', help='skip the model calls')
    sub.add_parser('list')
    p = sub.add_parser('_supervise')
    p.add_argument('run')
    p.add_argument('--resume', action='store_true')
    args = parser.parse_args(argv)
    if args.command == '_supervise':
        return supervise(Path(args.run), args.resume)
    handler = {'init': cmd_init, 'run': cmd_run, 'resume': cmd_resume, 'status': cmd_status, 'stop': cmd_stop,
               'dashboard': cmd_dashboard, 'doctor': cmd_doctor, 'list': cmd_list}[args.command]
    try:
        return handler(args)
    except (ValueError, RuntimeError) as error:
        raise SystemExit(f'sol-pi-swarm: {error}')


if __name__ == '__main__':
    raise SystemExit(main())
