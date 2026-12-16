# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Fixed-schema coordinator operations, called through coordinator_cli.py from the coordinator's shell.

No MCP server, broker or extra agents. Every response carries the feedback packet (new reports
and pending decisions), so the coordinator sees worker results on whatever it calls.
"""
import copy
import os
import time
from pathlib import Path

from . import task_models
from .slots import dispatch_fields

# Long wait: an idle observe blocks until something actionable arrives instead of returning empty
# every 30 s. Each empty return re-reads the coordinator's whole context; on EdgeBench about 80% of
# observes were empty.
LONG_WAIT_MAX = 600
HEARTBEAT_SECONDS = 60
# The coordinator's own background jobs: observe can also wake when one of them ends. Without this the coordinator
# chained observe with `cat its.log` and, held to the 60 s bound of a compound shell command, polled every minute.
WATCH_MAX = 8
WATCH_SETTLE_SECONDS = 30     # a watched file wakes observe once it has changed and then stayed unchanged this long
WATCH_TAIL_CHARS = 3000
S = {'type': 'string'}


def obj(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


TEAM = {'name': 'team', 'description': 'Dynamically create groups/workers or change lifecycle. request_id makes retries idempotent. Observe shows authoritative state.',
        'inputSchema': obj({'action': {'type': 'string', 'enum': ['create_group', 'close_group', 'create_worker', 'move', 'handoff', 'stop', 'release', 'resume']},
                            'request_id': S, 'worker': S, 'group': {'type': ['integer', 'null']}, 'name': S, 'reason': S}, ('action', 'request_id'))}
OBSERVE = {'name': 'observe', 'description': ('Receive new reports and pending decisions without shell parsing. Call first and whenever idle. All tool '
                                             'responses carry feedback. watch: your own background jobs (process IDs) or their result files; the wait '
                                             f'also ends when a watched process exits or a watched file has changed and then stayed unchanged for '
                                             f'{WATCH_SETTLE_SECONDS} s.'),
           'inputSchema': obj({'wait_seconds': {'type': 'integer', 'minimum': 0, 'maximum': LONG_WAIT_MAX},
                               'watch': {'type': 'array', 'maxItems': WATCH_MAX, 'items': {'type': ['integer', 'string']}}})}
DISPATCH = {'name': 'dispatch', 'description': 'Assign up to 40 bounded tasks. Each entry succeeds/fails independently. One pending slot per worker. Use task IDs such as t23.',
            'inputSchema': obj({'tasks': {'type': 'array', 'maxItems': 40, 'minItems': 1,
                                          'items': obj({'worker': S, 'goal': S, 'seconds': {'type': 'integer', 'minimum': 1}, 'line': S, 'source_line': S}, ('worker', 'goal'))}}, ('tasks',))}
RESOLVE = {'name': 'resolve', 'description': 'Make semantic decisions on task reports. accept is NOT version recording. Routine negative reports need no approval. Use defer only with a concrete revisit condition. followup needs dispatch.',
           'inputSchema': obj({'decisions': {'type': 'array', 'maxItems': 40, 'minItems': 1,
                                             'items': obj({'task': S, 'decision': {'type': 'string', 'enum': ['accept', 'followup', 'defer', 'reject']}, 'note': S}, ('task', 'decision', 'note'))}}, ('decisions',))}
CANCEL = {'name': 'cancel', 'description': 'Cancel exactly one active/pending task; no effect on other workers.', 'inputSchema': obj({'task': S, 'reason': S}, ('task', 'reason'))}
INSPECT = {'name': 'inspect', 'description': 'Retrieve any task in full, or search all retained reports. after is a numeric receipt cursor, not a task ID.',
           'inputSchema': obj({'task': S, 'query': S, 'after': {'type': 'integer', 'minimum': 0}})}
PUBLISH = {'name': 'publish', 'description': 'Publish a compact shared direction/negative evidence summary for workers.', 'inputSchema': obj({'summary': S}, ('summary',))}
PROMOTE = {'name': 'promote', 'description': 'Record a scored candidate that beats the current best as the next delivered version.', 'inputSchema': obj({'candidate': S, 'note': S}, ('candidate', 'note'))}
SOURCE = {'name': 'source', 'description': 'Return a scored candidate record for inspection.', 'inputSchema': obj({'candidate': S}, ('candidate',))}
ACCEPT = {'name': 'accept', 'description': "Record a work line's current commit as the next delivered version (after the task's check, if any).",
          'inputSchema': obj({'line': S, 'note': S}, ('line', 'note'))}
MERGE = {'name': 'merge', 'description': 'Merge one work line into another with git (default target trunk). A conflict or failed check leaves the target unchanged.',
         'inputSchema': obj({'source': S, 'target': S}, ('source',))}
LINES = {'name': 'lines', 'description': 'List work lines with parent, head and members.', 'inputSchema': obj({})}
CLOSE_LINE = {'name': 'close_line', 'description': 'Close a work line that has no members.', 'inputSchema': obj({'line': S}, ('line',))}


class Watch:
    """The coordinator's own background work that may end an observe wait: process IDs and files."""

    def __init__(self, items):
        if not isinstance(items, list) or len(items) > WATCH_MAX:
            raise ValueError(f'watch must be a list of at most {WATCH_MAX} process IDs or file paths')
        self.pids, self.files = [], {}
        for item in items:
            if type(item) is int and item > 1:
                self.pids.append(item)
            elif isinstance(item, str) and item.strip():
                path = Path(item).expanduser()
                self.files[str(path)] = {'path': path, 'seen': self.signature(path), 'changed_at': None}
            else:
                raise ValueError('watch entries are process IDs (integers > 1) or file paths')
        self.reason = None

    def __bool__(self):
        return bool(self.pids or self.files)

    @staticmethod
    def signature(path):
        try:
            stat = path.stat()
            return stat.st_size, stat.st_mtime_ns
        except OSError:
            return None

    @staticmethod
    def running(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        try:   # an exited child that nobody reaped yet is finished work
            return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] != 'Z'
        except (OSError, IndexError):
            return True

    def fired(self):
        now = time.monotonic()
        for pid in self.pids:
            if not self.running(pid):
                self.reason = f'process {pid} exited'
                return True
        for name, f in self.files.items():
            current = self.signature(f['path'])
            if current != f['seen']:
                f['seen'], f['changed_at'] = current, now
            elif f['changed_at'] is not None and now - f['changed_at'] >= WATCH_SETTLE_SECONDS:
                self.reason = f'{name} changed and settled'
                return True
        return False

    def report(self):
        out = [{'pid': pid, 'running': self.running(pid)} for pid in self.pids]
        for name, f in self.files.items():
            entry = {'path': name, 'exists': f['path'].exists(), 'changed': f['changed_at'] is not None}
            if entry['exists'] and f['path'].is_file():
                with f['path'].open('rb') as handle:
                    size = handle.seek(0, os.SEEK_END)
                    handle.seek(max(0, size - WATCH_TAIL_CHARS))
                    entry.update(bytes=size, tail=handle.read().decode('utf-8', 'replace'), tail_is_whole_file=size <= WATCH_TAIL_CHARS)
            out.append(entry)
        return out


def tools_for(config):
    scored = config.get('evaluation') is not None
    versions = [PROMOTE, SOURCE] if scored else [ACCEPT]
    if config['team']['mode'] == 'single':
        return [OBSERVE, PUBLISH, *versions]
    return [TEAM, OBSERVE, DISPATCH, RESOLVE, CANCEL, INSPECT, PUBLISH, *versions, MERGE, LINES, CLOSE_LINE]


def schema_for(config, name):
    tool = next((t for t in tools_for(config) if t['name'] == name), None)
    if tool is None:
        raise ValueError(f'Operation {name} is not available in this run')
    schema = copy.deepcopy(tool['inputSchema'])
    if name == 'dispatch':
        item = schema['properties']['tasks']['items']['properties']
        if config.get('evaluation'):
            item['baseline'] = S
        if task_models.enabled(config):
            item.update(context=S, tools={'type': 'array', 'items': {'type': 'string', 'enum': list(task_models.TOOL_UNIVERSE)}},
                        model={'type': 'string', 'enum': list(task_models.model_pool(config))})
    return schema


class Adapter:
    def __init__(self, run):
        self.run = run
        self.config = run.config
        self.single = run.single
        self.slots = None if self.single else run.slots()
        self.previous = []

    def call(self, name, args):
        # A later request to this serialized adapter confirms the prior response reached the client,
        # not that the model semantically reviewed it. On process death the unconfirmed batch is replayed.
        if self.slots:
            self.slots.feedback.confirm(self.previous)
        self.previous = []
        try:
            if not isinstance(args, dict):
                raise ValueError('arguments must be an object')
            schema = schema_for(self.config, name)
            if set(args) - set(schema['properties']):
                raise ValueError('Unknown argument; follow the tool schema')
            if set(schema['required']) - set(args):
                raise ValueError('Missing required argument')
            result, ok = self.execute(name, args), True
        except Exception as error:
            result, ok = {'error': str(error)[:400], 'type': type(error).__name__}, False
        packet = self.slots.feedback.packet() if self.slots else {'notifications': [], 'decisions': [], 'counts': {}}
        self.previous = [r['receipt'] for r in packet['notifications']]
        return {'ok': ok, 'result': result, 'feedback': packet}

    def idle_workers(self):
        """Ready workers with no active or queued task (capacity the coordinator decides on)."""
        with self.slots.store.db() as c:
            busy = {r[0] for r in c.execute("SELECT worker FROM tasks WHERE state IN ('pending','leased')")}
            ready = {r[0] for r in c.execute("SELECT id FROM team_workers WHERE state='ready'")}
        return ready - busy

    def execute(self, name, a):
        run = self.run
        if name not in ('observe', 'inspect', 'lines', 'source') and not run.running():
            raise RuntimeError('Research deadline reached or run not running')
        if name in ('merge', 'lines', 'close_line'):
            lines = run.lines()
            if name == 'lines':
                return lines.overview()
            if name == 'close_line':
                return lines.close(a['line'])
            return lines.merge(a['source'], a.get('target', 'trunk'), check=run.merge_check())
        if name == 'team':
            return self.slots.team.operate('main', **a)
        if name == 'observe':
            watch = Watch(a.get('watch', []))
            if self.single:
                return {**run.board('main'), **({'watched': watch.report()} if watch else {})}
            seconds = a.get('wait_seconds', 0)
            if type(seconds) != int or not 0 <= seconds <= LONG_WAIT_MAX:
                raise ValueError(f'wait_seconds must be 0..{LONG_WAIT_MAX}')
            deadline = time.monotonic() + seconds
            beat = time.monotonic() + HEARTBEAT_SECONDS
            # Workers already idle are a standing coordinator choice; only newly idle ones end the wait.
            parked = self.idle_workers()
            woke = 'timeout'
            while time.monotonic() < deadline:
                if not run.running():
                    woke = 'run_ended'
                    break
                packet = self.slots.feedback.packet()
                if packet['notifications'] or packet['decisions']:
                    woke = 'feedback'
                    break
                if self.idle_workers() - parked:
                    woke = 'idle_worker'
                    break
                if watch and watch.fired():
                    woke = watch.reason
                    break
                if time.monotonic() >= beat:
                    # Visible progress for the supervisor's stream watch and health checks.
                    print('observe: waiting for actionable feedback', flush=True)
                    beat = time.monotonic() + HEARTBEAT_SECONDS
                time.sleep(.5)
            out = run.observe_view()
            if seconds:
                out['woke_by'] = woke
            if watch:
                out['watched'] = watch.report()
            return out
        if name in ('dispatch', 'resolve'):
            entries = a['tasks' if name == 'dispatch' else 'decisions']
            if not isinstance(entries, list) or not 1 <= len(entries) <= 40:
                raise ValueError('Supply 1..40 entries')
            results = []
            allowed = dispatch_fields(self.config)
            for item in entries:
                try:
                    if name == 'dispatch':
                        if not isinstance(item, dict) or set(item) - allowed:
                            raise ValueError('Unknown dispatch field')
                        extra = task_models.validate_entry(self.config, item) if task_models.enabled(self.config) else {}
                        run.lines().check_request(item.get('line'), item.get('source_line'))
                        extra.update({k: item[k] for k in ('line', 'source_line') if item.get(k)})
                        baseline = item.get('baseline') or (run.best().get('candidate') if run.scored else None)
                        value = self.slots.assign('main', item['worker'], item['goal'], baseline, item.get('seconds'), **extra)
                    else:
                        if not isinstance(item, dict) or set(item) - {'task', 'decision', 'note'}:
                            raise ValueError('Unknown decision field')
                        value = self.slots.review('main', item['task'], item['decision'], item['note'])
                    results.append({'ok': True, 'value': value})
                except Exception as error:
                    results.append({'ok': False, 'entry': item, 'error': str(error)[:300]})
            return {'entries': results, 'failed': sum(not x['ok'] for x in results)}
        if name == 'cancel':
            return self.slots.cancel('main', a['task'], a['reason'])
        if name == 'inspect':
            return self.slots.get('main', a['task']) if a.get('task') else self.slots.feedback.history(a.get('query', ''), a.get('after', 0))
        if name == 'publish':
            from .util import bounded, now, write_json
            write_json(run.root / 'control' / 'global-summary.json', {'summary': bounded(a['summary'], 'shared summary', 8000), 'updated': now()})
            return {'published': True}
        if name == 'promote':
            return run.queue_action('promote', candidate=a['candidate'], note=a['note'])
        if name == 'accept':
            return run.queue_action('accept', line=a['line'], note=a['note'])
        if name == 'source':
            return run.store().source('main', a['candidate'])
        raise ValueError('Unknown tool')
