"""sol-pi-swarm: run a coordinator-led agent team on a project directory.

  sol-pi-swarm init [DIR]          write swarm.toml and TASK.md templates into a project
  sol-pi-swarm run [DIR]           prepare a run, check readiness, run the team, audit, export
  sol-pi-swarm status [RUN]        progress of a run (default: the latest run)
  sol-pi-swarm stop [RUN]          stop a running run; recorded versions are kept and exported
  sol-pi-swarm resume RUN          restart the supervisor of a run before its deadline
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
from .config import layered, load_toml, resolve, user_config_path
from .setup import default_runs_dir, prepare, record_baseline
from .util import read_json

SWARM_TOML = '''# SoL-Pi Swarm task configuration. Every key is optional except where noted.
# Defaults (models, team size, runtime) come from ~/.config/sol-pi-swarm/config.toml.

[task]
statement = "TASK.md"          # the task description, relative to this directory
time_limit = "2h"              # e.g. 30m, 2h, 1h30m
# check = "pytest -q"          # optional: must pass before a version is recorded and after each merge
# check_timeout = "10m"
# guidance = "..."             # optional: how to size the team for this task

# Optional scorer. Without it the coordinator records versions with `accept`.
# [evaluation]
# command = "./score.sh"       # runs in a fresh copy of a candidate; last stdout line: a number or {"score": ...}
# direction = "maximize"       # or "minimize"
# timeout = "10m"
# parallel = 4

[team]
max_workers = 8                # an upper bound; the coordinator decides how many workers to create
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
    runs = sorted((p for p in default_runs_dir().glob('*') if (p / 'run.json').exists()), key=lambda p: p.stat().st_mtime)
    if not runs:
        raise SystemExit('No runs yet')
    return runs[-1].resolve()


def read_task(project, data, task_arg):
    if task_arg:
        path = Path(task_arg).expanduser()
        if path.is_file():
            return path.read_text()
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
    put('team', 'max_workers', args.max_workers)
    if args.max_workers is not None:
        put('team', 'max_concurrent', args.max_workers)
    if args.single:
        put('team', 'mode', 'single')
    if args.score_cmd:
        put('evaluation', 'command', args.score_cmd)
        put('evaluation', 'direction', args.direction or 'maximize')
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


def status_line(root):
    state = read_json(root / 'state.json', {}) or {}
    versions = (read_json(root / 'versions.json', {}) or {}).get('versions', [])
    usage = read_json(root / 'control' / 'usage-status.json', {}) or {}
    health = read_json(root / 'health.json', {}) or {}
    elapsed = time.time() - state.get('start_epoch', time.time()) if state.get('status') == 'running' else state.get('actual_elapsed_seconds', 0)
    best = versions[-1] if versions else {}
    score = f", best score {best['score']}" if best.get('score') is not None else ''
    return (f"[{time.strftime('%H:%M:%S')}] {state.get('status', 'preparing')}: {elapsed / 60:.0f}/{state.get('duration_seconds', 0) / 60:.0f} min, "
            f"{health.get('count', 0)} agents running, {max(0, len(versions) - 1)} versions recorded{score}, ${usage.get('settled_usd', 0):.2f}")


def finish(root):
    from .audit import audit
    from .export import export
    result = audit(root)
    summary = export(root, write_branches=not read_json(root / 'control' / 'no-export', False))
    print(f"\nRun finished: {result['run_status']}. Final audit {result['status']}" + (f" (failed: {', '.join(result['failed_checks'])})" if result['failed_checks'] else '') + '.')
    print(f"Versions recorded: {result['versions_recorded']}. Comparison cost: ${result.get('cost_usd') or 0:.2f}.")
    for kind, name in summary.get('branches', {}).items():
        print(f'Branch in your project ({kind}): {name}')
    print(f'Details: {root}/RESULT.md')


def supervise(root, resume=False):
    from .supervisor import Supervisor
    supervisor = Supervisor(root)
    signal.signal(signal.SIGTERM, lambda *_: supervisor.stop.set())
    signal.signal(signal.SIGINT, lambda *_: supervisor.stop.set())
    supervisor.supervise(resume=resume)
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
        print(f'Running in the background. Progress: sol-pi-swarm status {root.name}   Stop: sol-pi-swarm stop {root.name}')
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
    data = load_toml(project / 'swarm.toml') if (project / 'swarm.toml').is_file() else {}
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
    start(root, args.detach, resume=True)


def cmd_status(args):
    root = find_run(args.run)
    print(f'Run {root.name}  ({root})')
    print(status_line(root))
    dashboard = read_json(root / 'control' / 'dashboard.json', {}) or {}
    if dashboard.get('url'):
        print(f"Dashboard: {dashboard['url']}")
    events = (root / 'events.jsonl').read_text().splitlines()[-args.events:] if (root / 'events.jsonl').exists() else []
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
    data = load_toml(project / 'swarm.toml') if (project / 'swarm.toml').is_file() else {}
    config = resolve(layered(data), project, 'TASK.md', 'doctor')
    print(f'User config: {user_config_path()}' + ('' if user_config_path().is_file() else ' (not found; using built-in defaults)'))
    tools, probes = doctor.standalone(config, models=not args.no_models)
    print_checks(tools, probes)
    ok = all(ok for _, ok, _ in tools) and all(r['passed'] for r in probes)
    print('Ready.' if ok else 'Not ready.')
    if not ok:
        raise SystemExit(1)


def cmd_list(args):
    for root in sorted((p for p in default_runs_dir().glob('*') if (p / 'run.json').exists()), key=lambda p: p.stat().st_mtime):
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
    p.add_argument('--check', help='command that must pass before a version is recorded')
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
