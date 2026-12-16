# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Health from the actual model streams. No homepage probe and no global restart loop.

StreamHealth follows every actor's turn log and counts consecutive model failures and successes.
stop_reason() ends the run only for sustained failure: the coordinator failing persistently, a
majority of actors failing without any recent success, or every stream silent for 15 minutes.
StreamWatch tracks one coordinator turn so a hung provider stream ends only that turn.
"""
import json
import re
import time

# Rate limits (429) and temporary upstream unavailability (503, 529 overloaded) get a long grace.
TRANSIENT = re.compile(r'\b(429|503|529)\b|overloaded')
COORDINATOR_STALL_SECONDS = 600
COMPACTION_STALL_SECONDS = 720


def transient_model_error(error):
    return bool(TRANSIENT.search((error or '').lower()))


def stop_reason(actors, now, expected_count):
    actors = {name: dict(value) for name, value in list(actors.items())}
    failed = [name for name, a in actors.items()
              if a.get('failures', 0) >= 3 and a.get('first_failure') is not None
              and now - a['first_failure'] >= (1800 if transient_model_error(a.get('last_error', '')) else 120)]
    main = actors.get('main', {})
    if main and now - main['last_activity'] > 900:
        return 'coordinator_stream_inactive_900_seconds'
    if 'main' in failed:
        return 'coordinator_model_failed_persistently'
    recent = any(a.get('last_success') is not None and now - a['last_success'] < 120 for a in actors.values())
    if len(failed) > expected_count // 2 and not recent:
        return 'majority_model_failure_without_recent_success'
    if len(actors) == expected_count and all(now - a['last_activity'] > 900 for a in actors.values()):
        return 'all_actor_streams_inactive_900_seconds'
    return None


def retry_policy(error, prior_region_failures, successful_response):
    """How long an actor waits after a turn that ended with a model error."""
    if not error:
        return {'region_failures': 0, 'delay': 0, 'fatal': False}
    lower = error.lower()
    if transient_model_error(lower):
        return {'region_failures': 0 if successful_response else prior_region_failures, 'delay': 30, 'fatal': False}
    if 'not authorized in this region' in lower:
        count = 1 if successful_response else prior_region_failures + 1
        return {'region_failures': count, 'delay': 30 if count == 1 else 60, 'fatal': False}
    fatal = any(term in lower for term in ('unauthorized', 'authentication', 'invalid api key', 'usage limit', 'quota exceeded'))
    # A fatal-looking error backs off instead of ending the run; stop_reason decides about the run.
    return {'region_failures': 0 if successful_response else prior_region_failures, 'delay': 30 if fatal else 10, 'fatal': fatal}


class StreamHealth:
    def __init__(self, runtimes, clock=time.time):
        self.runtimes = runtimes
        self.clock = clock
        self.files = {}
        self.actors = {}

    def register(self, worker, generation, path, runtime):
        previous = self.actors.get(worker, {})
        self.actors[worker] = {'generation': generation, 'last_activity': self.clock(),
                               'last_success': previous.get('last_success'), 'failures': previous.get('failures', 0),
                               'first_failure': previous.get('first_failure'), 'last_error': previous.get('last_error', ''),
                               'path': str(path), 'runtime': runtime}

    def poll(self):
        for worker, a in list(self.actors.items()):
            runtime = self.runtimes[a['runtime']]
            try:
                path = a['path']
                offset, partial = self.files.get(path, (0, b''))
                with open(path, 'rb') as stream:
                    stream.seek(offset)
                    data = stream.read(2 * 1024 * 1024)
                    offset = stream.tell()
                if data:
                    a['last_activity'] = self.clock()
                lines = (partial + data).split(b'\n')
                self.files[path] = (offset, lines.pop())
                for line in lines:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    kind = runtime.classify(row)
                    if kind == 'failure':
                        a['failures'] += 1
                        a['last_error'] = runtime.error_text(row)
                        if a['first_failure'] is None:
                            a['first_failure'] = self.clock()
                    elif kind == 'success':
                        a.update(failures=0, first_failure=None, last_success=self.clock(), last_error='')
            except FileNotFoundError:
                continue

    def public(self):
        return {name: {k: v for k, v in a.items() if k != 'runtime'} for name, a in self.actors.items()}


class StreamWatch:
    """Incrementally track one turn log: last growth time and whether a tool or compaction is running."""

    def __init__(self, path, runtime, clock=time.time):
        self.path, self.runtime, self.clock = path, runtime, clock
        self.offset, self.partial, self.changed = 0, b'', clock()
        self.open_tools, self.compacting = 0, False

    def poll(self):
        try:
            with open(self.path, 'rb') as stream:
                stream.seek(self.offset)
                data = stream.read(4 * 1024 * 1024)
                self.offset = stream.tell()
        except FileNotFoundError:
            return
        if not data:
            return
        self.changed = self.clock()
        lines = (self.partial + data).split(b'\n')
        self.partial = lines.pop()
        for line in lines:
            marker = self.runtime.marker(line)
            if marker == 'tool_start':
                self.open_tools += 1
            elif marker == 'tool_end':
                self.open_tools = max(0, self.open_tools - 1)
            elif marker == 'compaction_start':
                self.compacting = True
            elif marker == 'compaction_end':
                self.compacting = False

    def model_stalled(self, limit=COORDINATOR_STALL_SECONDS, compaction_limit=COMPACTION_STALL_SECONDS):
        """True only while waiting on the model, never during a tool call.

        Compaction is one non-streaming summary request, so it gets a longer allowance."""
        allowed = compaction_limit if self.compacting else limit
        return self.open_tools == 0 and self.clock() - self.changed > allowed
