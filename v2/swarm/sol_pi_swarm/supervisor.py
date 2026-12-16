# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""The supervisor: owns the clock, the model gateway, the scoring relay and every actor process.

One thread per actor runs turns back to back: the coordinator continuously, each worker only while
it holds a task. A worker turn ends when it reports, when its task is cancelled or reaches its
checkpoint, or when the coordinator stops the worker; the supervisor then commits the worker's line
and, if no report arrived, records an automatic checkpoint. Versions (promote / accept) are
recorded by a service thread here, never by the coordinator process itself.
"""
import os
import re
import signal
import sqlite3
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import isolation, model_state, prompts, scoring, task_models
from .inbox import Inbox
from .model_handoff import ModelHandoff
from .gateway import Gateway
from .health import StreamHealth, StreamWatch, retry_policy, stop_reason
from .lines import TRUNK, git
from .run import Run
from .runtime import TOKEN_ENV, get as get_runtime
from .sqlite_store import transient
from .util import is_secret_name, now, read_json, write_json
LIFECYCLE_REJECTION = re.compile(r'gateway_(invocation|run)_inactive')
LOCAL = 'localhost,127.0.0.1,::1'


def kill_owned(process, on_error=None):
    """Terminate a process group: SIGTERM, then SIGKILL for anything that ignored it."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except PermissionError:
        if on_error:
            on_error(process.pid)
        return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    process.wait()


class Supervisor:
    def __init__(self, root):
        self.run = Run(root)
        self.root = self.run.root
        self.config = self.run.config
        self.stop = self.run.stop
        self.coordinator_runtime = get_runtime(self.config['coordinator']['runtime'], self.config)
        self.worker_runtime = get_runtime('pi', self.config)
        self.runtimes = {'pi': self.worker_runtime, self.coordinator_runtime.name: self.coordinator_runtime}
        self.health = StreamHealth(self.runtimes)
        self.processes = {}
        self.mutex = threading.Lock()
        self.gateway = None
        self.relay = None
        self.model_handoff = None
        self.gateway_info = {}
        self.finalized = False

    # ---- helpers -------------------------------------------------------------------------------

    def alive(self):
        s = self.run.state()
        return s.get('status') == 'running' and time.time() < s.get('deadline_epoch', 0) and not self.stop.is_set()

    def settle(self, operation, attempts=10):
        """Hand-off bookkeeping retried through transient database locks."""
        for attempt in range(attempts):
            try:
                return operation()
            except sqlite3.OperationalError as error:
                if 'locked' not in str(error).lower() or attempt + 1 == attempts:
                    self.run.event('handoff_failed', error=str(error)[:300])
                    return None
                time.sleep(min(30, 2 * (attempt + 1)))

    def base_env(self):
        env = {k: v for k, v in os.environ.items() if not is_secret_name(k)}
        env.update(SWARM_ROOT=str(self.root), PYTHONDONTWRITEBYTECODE='1')
        # Actors reach the gateway on loopback; never through a proxy.
        for key in ('NO_PROXY', 'no_proxy'):
            env[key] = ','.join(x for x in (env.get(key), LOCAL) if x)
        for runtime in self.runtimes.values():
            env = runtime.environment(self.root, env)
        return env

    def status(self, wid, **data):
        write_json(self.root / 'control' / 'workers' / f'{wid}.json', {'worker': wid, 'time': now(), **data})

    def line_directory(self, wid, assignment=None):
        """The work line an actor runs in for this invocation; workers branch on their first task by default."""
        lines = self.run.lines()
        if wid == 'main':
            placed = lines.place('main', TRUNK)
        else:
            line = (assignment or {}).get('line')
            if not line and lines.directory(wid) is None:
                line = 'new:' + wid
            placed = lines.place(wid, line, (assignment or {}).get('source_line') or TRUNK)
        directory = Path(placed['directory'])
        # Files Pi may create under .pi/ in a line stay out of the line's commits.
        exclude = Path(git(directory, 'rev-parse', '--git-path', 'info/exclude').stdout.strip())
        if not exclude.is_absolute():
            exclude = directory / exclude
        exclude.parent.mkdir(parents=True, exist_ok=True)
        text = exclude.read_text() if exclude.exists() else ''
        if '.pi/' not in text.splitlines():
            exclude.write_text(text + ('' if not text or text.endswith('\n') else '\n') + '.pi/\n')
        return directory, placed

    # ---- actors --------------------------------------------------------------------------------

    def command(self, wid, turn, assignment, resume_id):
        """(argv, stdin text or None, runtime) for one turn."""
        root, config = self.root, self.config
        if wid == 'main':
            session = root / 'sessions' / 'main.jsonl'
            if self.run.single:
                args, stdin = self.worker_runtime.single_command(root, session, prompts.single_prompt(root, config, turn))
                return args, stdin, self.worker_runtime
            args, stdin = self.coordinator_runtime.coordinator_command(root, session, prompts.coordinator_prompt(root, config, turn), resume_id)
            return args, stdin, self.coordinator_runtime
        key, thinking, tools, suffix = task_models.launch(config, assignment)
        session = self.worker_session(wid, assignment)
        # A model's first invocation for this worker starts a fresh native session: give it the full first-turn contract.
        effective_turn = 1 if not session.exists() else turn
        model_id = config['models'][key]['id']
        prompt = prompts.worker_prompt(root, config, wid, effective_turn, model=model_id, thinking=thinking)
        if suffix:
            self.run.event('task_model_launch', worker=wid, task=assignment['id'], model=key, tools=tools, context=bool(assignment.get('context')))
        return self.worker_runtime.worker_command(root, session, prompt, key, thinking, tools), None, self.worker_runtime

    def worker_session(self, wid, assignment):
        suffix = task_models.launch(self.config, assignment)[3]
        return self.root / 'sessions' / f'{wid}{suffix}.jsonl'

    def actor_loop(self, wid):
        coordinator = wid == 'main'
        slots = None if self.run.single else self.run.slots()
        existing = sorted((self.root / 'logs').glob(f'{wid}-turn*.jsonl'))
        turn = max((int(p.stem.split('-turn')[-1]) for p in existing), default=0)
        resume_id = None
        if coordinator:
            for path in reversed(existing):
                resume_id = self.coordinator_runtime.session_id(path)
                if resume_id:
                    break
        region_failures = 0
        while self.alive():
            assignment, task_stop, reported_at, token, process, started = None, None, None, None, None, time.time()
            handoff = inbox = None
            generation = uuid.uuid4().hex
            try:
                if not coordinator and slots.team.state(wid) != 'ready':
                    return
                turn += 1
                env = self.base_env()
                env.update(SWARM_ROLE='coordinator' if coordinator else 'worker', SWARM_WORKER=wid, SWARM_ACTOR_GENERATION=generation)
                if coordinator:
                    from .coordinator_tools import LONG_WAIT_MAX
                    env['SWARM_COORDINATOR_OBSERVE_LIMIT'] = str(LONG_WAIT_MAX + 60)
                else:
                    assignment = slots.start(wid, generation, self.run.state()['deadline_epoch'])
                    if not assignment:
                        turn -= 1
                        self.status(wid, status='idle_waiting_for_assignment')
                        self.stop.wait(3)
                        continue
                    env['SWARM_TASK_ID'] = assignment['id']
                try:
                    directory, placed = self.line_directory(wid, assignment)
                except Exception as error:
                    # A bad line request must not kill this worker: hand the task back with the reason.
                    if not assignment:
                        raise
                    reason = f'Could not place {wid} on work line {assignment.get("line")!r}: {type(error).__name__}: {error}'[:1500]
                    self.run.event('line_placement_failed', worker=wid, task=assignment['id'], error=reason)
                    self.settle(lambda: slots.checkpoint(wid, assignment['id'], generation, reason + '. No work was started; reassign with a valid line.'))
                    self.settle(lambda: slots.team.acknowledge_exit(wid, generation))
                    turn -= 1
                    self.stop.wait(3)
                    continue
                env['SWARM_LINE'] = placed['line']
                self.run.event('line_placed', worker=wid, line=placed['line'], members=placed['members'], task=assignment['id'] if assignment else None)
            except sqlite3.OperationalError as error:
                if not transient(error):
                    raise
                self.status(wid, status='waiting_for_database', error=str(error))
                self.stop.wait(2)
                continue
            except Exception as error:
                # Never let one bad turn end an actor thread; the next turn starts fresh.
                self.run.event('actor_error', worker=wid, error=f'{type(error).__name__}: {error}'[:500])
                if assignment:
                    self.settle(lambda: slots.checkpoint(wid, assignment['id'], generation, 'Invocation could not start; reassign if still useful.'))
                    self.settle(lambda: slots.team.acknowledge_exit(wid, generation))
                turn -= 1
                self.stop.wait(10)
                continue
            try:
                token = self.gateway.ledger.identity(wid, generation, assignment['id'] if assignment else None)
                env[TOKEN_ENV] = token
                args, stdin, runtime = self.command(wid, turn, assignment, resume_id)
                if runtime is self.worker_runtime and (wid != 'main' or self.run.single):
                    env = runtime.sol_pi_environment(self.root, env)
                if assignment and model_state.visible(self.config):
                    model_state.record_start(self.root, assignment['id'], wid, task_models.launch(self.config, assignment)[0])
                if self.model_handoff and assignment:
                    handoff = self.model_handoff.begin(wid, generation, assignment, self.worker_session(wid, assignment))
                    env['SWARM_MODEL_HANDOFF_FILE'] = str(handoff.order_path)
                if assignment and self.config['team'].get('push_updates', True) and not self.run.single:
                    try:
                        inbox = Inbox(self.run, wid, generation, self.root / 'control' / 'inbox' / f'{wid}.json')
                        env['SWARM_INBOX_FILE'] = str(inbox.path)
                    except Exception as error:
                        self.run.event('team_updates_error', worker=wid, error=f'{type(error).__name__}: {error}'[:300])
                args, env = isolation.wrap(args, self.root, self.config, env, directory, self.gateway_info)
                if self.config['isolation']['mode'] != 'none':
                    self.run.event('actor_isolation', worker=wid, generation=generation, boundary=isolation.BOUNDARY)
                log = self.root / 'logs' / f'{wid}-turn{turn:04d}.jsonl'
                with log.open('wb') as out, log.with_suffix('.stderr').open('wb') as errors:
                    process = subprocess.Popen(args, cwd=directory, env=env, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                               stdout=out, stderr=errors, start_new_session=True)
                    self.health.register(wid, generation, log, runtime.name)
                    with self.mutex:
                        self.processes[wid] = process
                    if stdin:
                        process.stdin.write(stdin.encode())
                        process.stdin.close()
                    self.status(wid, pid=process.pid, turn=turn, status='running', log=str(log), task=assignment['id'] if assignment else None)
                    self.run.event('actor_start', worker=wid, turn=turn, pid=process.pid, task=assignment['id'] if assignment else None)
                    watch = StreamWatch(log, runtime) if coordinator else None
                    while process.poll() is None and self.alive():
                        if watch:
                            watch.poll()
                            # A hung provider stream ends only this turn; the session resumes on the next.
                            if watch.model_stalled():
                                task_stop = 'coordinator_stream_stalled'
                                self.run.event('coordinator_stream_stalled', turn=turn, silent_seconds=round(time.time() - watch.changed))
                                break
                        if assignment:
                            try:
                                lifecycle = slots.team.state(wid)
                                task_state = slots.state(assignment['id'])
                            except sqlite3.OperationalError as error:
                                if 'locked' not in str(error).lower():
                                    raise
                                self.stop.wait(2)
                                continue
                            if lifecycle in ('stopping', 'releasing'):
                                task_stop = 'lifecycle_stop'
                                break
                            if task_state != 'leased':
                                reported_at = reported_at or time.time()
                                if task_state == 'cancelled' or time.time() - reported_at >= 10:
                                    task_stop = 'cancelled' if task_state == 'cancelled' else 'reported'
                                    break
                            elif time.time() >= assignment['deadline_at']:
                                task_stop = 'checkpoint_deadline'
                                break
                        if handoff:
                            self.guard_handoff(handoff.poll, wid)
                        if inbox:
                            self.guard_inbox(inbox.poll, wid)
                        self.stop.wait(2)
                    if process.poll() is None:
                        kill_owned(process, lambda pid: self.run.event('process_cleanup_permission_error', pid=pid))
                    returncode = process.wait()
                if handoff:
                    self.guard_handoff(lambda: handoff.finish(task_stop), wid)
                if inbox:
                    self.guard_inbox(inbox.close, wid)
                if coordinator and not resume_id:
                    resume_id = runtime.session_id(log)
                model_error = runtime.terminal_error(log) if self.run.state().get('status') == 'running' else None
                if model_error and LIFECYCLE_REJECTION.search(model_error) and (task_stop or not coordinator):
                    # After a report or a stop the gateway refuses the turn's next call: a normal end, not a failure.
                    self.run.event('turn_closed_by_lifecycle', worker=wid, turn=turn)
                    model_error = None
                retry = retry_policy(model_error, region_failures, runtime.had_success(log))
                region_failures = retry['region_failures']
                if model_error:
                    returncode = 125
                    self.run.event('model_error', worker=wid, error=model_error[:1000])
                    if retry['fatal']:
                        self.run.event('actor_auth_backoff', worker=wid, error=model_error[:500])
                with self.mutex:
                    self.processes.pop(wid, None)
                self.status(wid, turn=turn, status='backoff' if model_error else 'between_turns', returncode=returncode, log=str(log),
                            region_failures=region_failures, last_error=model_error)
                self.run.event('actor_end', worker=wid, turn=turn, returncode=returncode)
                self.settle(lambda: self.run.lines().checkpoint(env['SWARM_LINE'], f"{wid}: end of {assignment['id'] if assignment else f'turn {turn}'}"))
                if assignment:
                    reason = task_stop or model_error or 'returned_without_report'
                    slots.checkpoint(wid, assignment['id'], generation,
                                     f'Invocation ended ({reason}); files in the work line are committed and kept. Inspect {log.name} and the worker notes before deciding whether to continue.')
                    self.run.event('task_invocation_end', worker=wid, task=assignment['id'], reason=task_stop or ('model_error' if model_error else 'returned'), returncode=returncode)
                if model_error:
                    self.run.event('actor_backoff', worker=wid, seconds=retry['delay'], region_failures=region_failures)
                    self.stop.wait(retry['delay'])
                elif returncode:
                    self.stop.wait(10)
                elif time.time() - started < 10:
                    self.stop.wait(5)
            except Exception as error:
                if process is not None:
                    kill_owned(process)
                    with self.mutex:
                        self.processes.pop(wid, None)
                if assignment:
                    self.settle(lambda: slots.checkpoint(wid, assignment['id'], generation, 'Invocation exception; inspect the native log and preserved work before rescheduling.'))
                self.run.event('actor_error', worker=wid, error=f'{type(error).__name__}: {error}'[:500])
                self.stop.wait(10)
            finally:
                if token:
                    self.gateway.ledger.revoke(token)
                if assignment:
                    self.settle(lambda: slots.team.acknowledge_exit(wid, generation))

    def guard_handoff(self, operation, wid):
        """worker.model_handoff bookkeeping must never end a worker's turn."""
        try:
            operation()
        except Exception as error:
            self.run.event('model_handoff_error', worker=wid, error=f'{type(error).__name__}: {error}'[:300])

    def guard_inbox(self, operation, wid):
        """team.push_updates bookkeeping must never end a worker's turn."""
        try:
            operation()
        except Exception as error:
            self.run.event('team_updates_error', worker=wid, error=f'{type(error).__name__}: {error}'[:300])

    # ---- services ------------------------------------------------------------------------------

    def version_service(self):
        """Perform the coordinator's promote / accept requests outside the coordinator process."""
        folder = self.root / 'control' / 'version-requests'
        folder.mkdir(exist_ok=True)
        while self.alive():
            for request in sorted(folder.glob('*.json'), key=lambda p: p.stat().st_mtime):
                if '.reply.' in request.name:
                    continue
                reply = request.with_name(request.stem + '.reply.json')
                if reply.exists():
                    continue
                data = read_json(request, {})
                try:
                    if data.get('actor') != 'main' or data.get('id') != request.stem:
                        result = {'accepted': False, 'reason': 'invalid coordinator request identity'}
                    elif data.get('action') == 'promote' and self.run.scored:
                        result = self.run.promote_direct(data['candidate'], data['note'])
                    elif data.get('action') == 'accept' and not self.run.scored:
                        result = self.run.accept_direct(data['line'], data['note'])
                    else:
                        result = {'accepted': False, 'reason': 'unknown or unavailable action'}
                except Exception as error:
                    result = {'accepted': False, 'reason': f'{type(error).__name__}: {error}'[:1000]}
                write_json(reply, result)
            self.stop.wait(.5)

    def health_tick(self):
        self.health.poll()
        with self.mutex:
            live = set(self.processes)
        actors = {w: a for w, a in self.health.public().items() if w in live or w == 'main'}
        reason = stop_reason(actors, time.time(), max(1, len(actors)))
        if reason:
            if reason == 'coordinator_model_failed_persistently':
                reason = self.gateway.ledger.unresolved_rejection('main') or reason
            with self.run.lock('versions'):
                s = self.run.state()
                if s.get('status') == 'running':
                    s.update(status='interrupted', actual_elapsed_seconds=self.run.elapsed(), interruption_reason=reason)
                    write_json(self.root / 'state.json', s)
                    self.run.event('health_interrupted', reason=reason)
                    self.stop.set()

    # ---- run -----------------------------------------------------------------------------------

    def initialize(self):
        if (self.root / 'state.json').exists():
            raise RuntimeError('This run already started; use resume')
        start = time.time()
        duration = self.config['duration_seconds']
        write_json(self.root / 'state.json', {'status': 'running', 'start_epoch': start, 'deadline_epoch': start + duration, 'started_at': now(),
                                               'duration_seconds': duration, 'pid': os.getpid(), 'label': self.config['label'], 'run_id': self.config['id']})
        self.run.event('run_start', run=self.config['id'], duration_seconds=duration, mode=self.config['team']['mode'],
                       scored=self.run.scored, isolation=self.config['isolation']['mode'])

    def start_services(self):
        self.gateway = Gateway(self.root, self.config)
        self.gateway.start()
        self.gateway_info = {'url': self.gateway.url, 'socket': str(self.gateway.socket_path)}
        write_json(self.root / 'control' / 'gateway.json', self.gateway_info)
        self.worker_runtime.bind_gateway(self.root, self.gateway.url)
        if self.config['worker'].get('model_handoff') and not self.run.single:
            self.model_handoff = ModelHandoff(self.run, self.config, self.gateway)
        if self.run.scored:
            self.relay = scoring.ScoreRelay(self.run)
            self.relay.start()
        if self.config['dashboard']['port']:
            from .dashboard import serve
            try:
                server = serve(self.root, self.config['dashboard']['port'])
                write_json(self.root / 'control' / 'dashboard.json', {'url': f'http://127.0.0.1:{server.server_port}/'})
            except OSError as error:
                self.run.event('dashboard_unavailable', error=str(error)[:200])

    def supervise(self, resume=False):
        with self.run.lock('supervisor'):
            if resume:
                s = self.run.state()
                if s.get('status') != 'running' or time.time() >= s.get('deadline_epoch', 0):
                    raise RuntimeError('Only a running run before its deadline can be resumed')
                s['pid'] = os.getpid()
                write_json(self.root / 'state.json', s)
                self.run.event('run_resume', deadline_epoch=s['deadline_epoch'])
                if not self.run.single:
                    slots = self.run.slots()
                    slots.team.recover(slots)
            else:
                self.initialize()
            self.start_services()
            threads = [threading.Thread(target=self.actor_loop, args=('main',), daemon=True),
                       threading.Thread(target=self.version_service, daemon=True)]
            for thread in threads:
                thread.start()
            workers = {}
            database_failure_since = None
            try:
                while self.alive():
                    try:
                        self.health_tick()
                        write_json(self.root / 'control' / 'usage-status.json', self.gateway.ledger.snapshot())
                        if not self.run.single:
                            slots = self.run.slots()
                            for member in slots.team.snapshot()['workers']:
                                wid = member['id']
                                if member['state'] == 'ready' and (wid not in workers or not workers[wid].is_alive()):
                                    thread = threading.Thread(target=self.actor_loop, args=(wid,), daemon=True)
                                    workers[wid] = thread
                                    threads.append(thread)
                                    thread.start()
                        with self.mutex:
                            live = {k: v.pid for k, v in self.processes.items() if v.poll() is None}
                        write_json(self.root / 'health.json', {'time': now(), 'elapsed_seconds': self.run.elapsed(), 'live': live, 'count': len(live)})
                        self.stop.wait(5)
                        database_failure_since = None
                    except sqlite3.OperationalError as error:
                        if not transient(error):
                            raise
                        database_failure_since = database_failure_since or time.monotonic()
                        if time.monotonic() - database_failure_since >= 300:
                            s = self.run.state()
                            s.update(status='interrupted', interruption_reason='persistent_shared_database_lock_failure')
                            write_json(self.root / 'state.json', s)
                            break
                        self.stop.wait(2)
            finally:
                self.stop.set()
                with self.mutex:
                    live = list(self.processes.values())
                for process in live:
                    kill_owned(process)
                for thread in threads:
                    thread.join(timeout=5)
                if self.relay:
                    self.relay.close()
                if self.model_handoff:
                    self.model_handoff.close()
                self.gateway.close()
                write_json(self.root / 'control' / 'usage-status.json', self.gateway.ledger.snapshot())
                (self.root / 'control' / 'gateway.json').unlink(missing_ok=True)
                (self.root / 'control' / 'dashboard.json').unlink(missing_ok=True)   # its port may serve another run next
                write_json(self.root / 'health.json', {'time': now(), 'elapsed_seconds': self.run.elapsed(), 'live': {}, 'count': 0})
                self.finalize()

    def final_checkpoint(self, lines, name):
        """Commit one line at run end. Every agent process has been stopped, so an index lock left by a git command
        killed at the deadline is stale: remove it and try once more. A line that still cannot be committed is
        recorded and skipped, so the audit and the export of the other lines still run."""
        commit = lambda: self.settle(lambda: lines.checkpoint(name, 'final checkpoint at run end'))
        try:
            return commit()
        except Exception as error:
            first = str(error)[:300]
        try:
            removed = lines.clear_stale_locks(name)
            result = commit()
            self.run.event('final_checkpoint_recovered', line=name, error=first, removed=removed)
            return result
        except Exception as error:
            self.run.event('final_checkpoint_failed', line=name, error=str(error)[:300], first_error=first)
            return None

    def finalize(self):
        with self.run.lock('versions'):
            s = self.run.state()
            elapsed = min(s.get('duration_seconds', 0), time.time() - s.get('start_epoch', time.time()))
            if s.get('status') == 'running':
                s['status'] = 'complete' if time.time() >= s.get('deadline_epoch', 0) else 'interrupted'
                s.setdefault('interruption_reason', None if s['status'] == 'complete' else 'stopped_by_operator')
            s.update(finished_at=now(), actual_elapsed_seconds=elapsed, research_stopped_at=now())
            write_json(self.root / 'state.json', s)
            history = self.run.versions()
            history['status'] = s['status']
            write_json(self.root / 'versions.json', history)
        # Commit whatever the lines hold so the final trunk can be exported.
        lines = self.run.lines()
        for entry in lines.overview()['lines']:
            if entry['state'] == 'open':
                self.final_checkpoint(lines, entry['name'])
        write_json(self.root / 'health_runtime.json', {'actors': self.health.public(), 'checked_at': time.time(), 'completed_seconds': elapsed})
        if not self.run.single:
            write_json(self.root / 'research_metrics.json', self.run.store().metrics())
        self.run.event('run_end', status=s['status'], best=self.run.best().get('version'))
        self.finalized = True
