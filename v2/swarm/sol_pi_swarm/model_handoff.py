# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Optional mid-task model handoff for workers (worker.model_handoff).

Every task starts on the worker model. From the task's min_calls-th model call on, a judge model reads the
task and the worker's recent trajectory every few calls and decides whether the rest of the task is low
enough in reasoning density for a cheaper model. The decision rests on the trajectory alone, so it works
the same with or without a scorer; scored results of the task, when there are any, are shown as context. On approval the supervisor writes an order file; the worker's
Pi extension (pi_extensions/worker-handoff.mjs) switches the model in place at the next turn end, so
the cheaper model continues the same native session in the same work line. A handoff is one-way within
a task; the next task starts on the worker model again.
"""
import collections
import json
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import model_state, task_models
from .config import MODEL_JUDGE
from .runtime.pi import provider_name
from .util import now, write_json

STEP_LIMIT = 80          # most recent trajectory steps shown to the judge
TRANSCRIPT_LIMIT = 40000  # characters of rendered trajectory
PROMPT_LIMIT = 6000      # characters of the task prompt
JUDGE_TIMEOUT = 300
JUDGE_MAX_TOKENS = 16000  # Messages judge: room for adaptive thinking plus the short JSON reply
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')

JUDGE_INSTRUCTIONS = """You decide when a coding agent may hand the rest of its current task to a cheaper model.

So far the agent has worked on a strong, expensive model. If you approve, a much cheaper and weaker model continues
in the same session: it sees the whole conversation, the same files and the same tools, and finishes the task.
Approving saves most of the remaining cost; approving too early loses quality, because the cheaper model is worse at
hard reasoning.

Approve only when the remaining work is low in reasoning density, for example:
- the approach is chosen and has been shown to work (it builds, the tests or the scorer accept it);
- what is left is carrying out a clear plan: running or repeating experiments, small parameter changes, applying an
  established fix to more cases, cleaning up, or writing the report;
- failures, if any, have clear causes and obvious fixes.

Keep the strong model when:
- the approach is still being designed or compared, or recent attempts failed for unclear reasons;
- the agent is debugging a non-obvious problem, a regression or wrong results;
- the next step needs a new algorithm, a non-trivial refactor, or careful reasoning about correctness or performance;
- the agent has not yet found a working direction for an open-ended improvement.

Reply with one JSON object and nothing else:
{"handoff": true or false, "phase": "<a short phrase naming the current phase>", "reason": "<one or two sentences>"}"""


def _clip(text, limit, tail=0):
    text = str(text or '')
    if len(text) <= limit:
        return text
    if tail:
        return text[:limit - tail] + f' [... {len(text) - limit} chars ...] ' + text[-tail:]
    return text[:limit] + f' [... {len(text) - limit} chars]'


def _text(content):
    if isinstance(content, str):
        return content
    return '\n'.join(block.get('text', '') for block in content or [] if isinstance(block, dict) and block.get('type') == 'text')


def _epoch(stamp):
    try:
        return datetime.fromisoformat(str(stamp).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def session_entries(path, since=None):
    """Native Pi session entries (one JSON object per line), optionally only those written at or after `since`."""
    entries = []
    try:
        lines = Path(path).read_text(errors='replace').splitlines()
    except OSError:
        return entries
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if since is not None:
            stamp = _epoch(entry.get('timestamp'))
            if stamp is None or stamp < since:
                continue
        entries.append(entry)
    return entries


def render_trajectory(entries):
    """(task prompt, rendered recent steps) from this invocation's session entries."""
    prompt, steps = None, []
    for entry in entries:
        message = entry.get('message') if entry.get('type') == 'message' else None
        if not isinstance(message, dict):
            continue
        role = message.get('role')
        if role == 'user':
            text = _text(message.get('content'))
            if prompt is None:
                prompt = text
            else:
                steps.append('USER: ' + _clip(text, 1500))
        elif role == 'assistant':
            for block in message.get('content') or []:
                if not isinstance(block, dict):
                    continue
                if block.get('type') == 'text' and block.get('text', '').strip():
                    steps.append('AGENT: ' + _clip(block['text'], 800))
                elif block.get('type') == 'toolCall':
                    steps.append(f"TOOL CALL {block.get('name')}: " + _clip(json.dumps(block.get('arguments'), ensure_ascii=False), 600))
        elif role == 'toolResult':
            flag = ' (error)' if message.get('isError') else ''
            steps.append(f"RESULT {message.get('toolName')}{flag}: " + _clip(_text(message.get('content')), 800, tail=300))
    omitted = max(0, len(steps) - STEP_LIMIT)
    steps = steps[omitted:]
    rendered = '\n'.join(steps)
    while len(rendered) > TRANSCRIPT_LIMIT and len(steps) > 1:
        steps.pop(0)
        omitted += 1
        rendered = '\n'.join(steps)
    if omitted:
        rendered = f'[... {omitted} earlier steps omitted ...]\n' + rendered
    return _clip(prompt, PROMPT_LIMIT, tail=1500), rendered


def parse_decision(text):
    """{'handoff': bool, 'phase': str, 'reason': str} from the judge's reply; None when it is not usable."""
    match = re.search(r'\{.*\}', text or '', re.S)
    if not match:
        return None
    try:
        value = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(value, dict) or not isinstance(value.get('handoff'), bool):
        return None
    return {'handoff': value['handoff'], 'phase': str(value.get('phase', ''))[:200], 'reason': str(value.get('reason', ''))[:1000]}


def response_text(payload):
    parts = []
    for item in payload.get('output') or []:
        if item.get('type') == 'message':
            parts += [c.get('text', '') for c in item.get('content') or [] if c.get('type') in ('output_text', 'text')]
    return '\n'.join(parts)


def message_text(payload):
    """Text blocks of a Messages API reply (thinking blocks are skipped)."""
    return '\n'.join(b.get('text', '') for b in payload.get('content') or [] if isinstance(b, dict) and b.get('type') == 'text')


def judge_effort(model, level):
    """The effort a judge request sends: the model's thinking_levels mapping of `level`, as Pi maps it."""
    mapped = (model.get('thinking_levels') or {}).get(level, level)
    if mapped in EFFORTS:
        return mapped
    return 'low' if level in ('off', 'minimal') else 'high'


def judge_request(model, thinking, prompt):
    """(gateway operation, body) of one judge call in the model's own API."""
    if model['api'] == 'anthropic-messages':
        # Adaptive thinking with an effort level: current Claude models reject thinking budgets.
        return 'messages', {'model': model['id'], 'max_tokens': min(JUDGE_MAX_TOKENS, model['max_output_tokens']),
                            'system': JUDGE_INSTRUCTIONS, 'messages': [{'role': 'user', 'content': prompt}],
                            'thinking': {'type': 'adaptive'}, 'output_config': {'effort': judge_effort(model, thinking)}}
    return 'responses', {'model': model['id'], 'store': False, 'max_output_tokens': 4000,
                         'reasoning': {'effort': judge_effort(model, thinking)},
                         'input': [{'role': 'developer', 'content': JUDGE_INSTRUCTIONS}, {'role': 'user', 'content': prompt}]}


# Escalation to a stronger model (worker.model_handoff.upgrade_to): trajectory signals in the spirit of TACIT-Switch's
# risk diagnostics (repeated or invalid actions, repeated failures, stalled progress), read from the session alone.
# Fixed thresholds; any one signal escalates, once per task.
FAIL_REPEATS = 4                      # one command failed this often, never succeeding in between
ERROR_WINDOW, ERROR_COUNT = 10, 6     # tool errors among the most recent tool results
REPEAT_WINDOW, REPEAT_COUNT = 15, 3   # one identical tool call this often among the latest calls, with no file change
STALL_MINUTES, STALL_CALLS = 10, 20   # no file change or commit for this long, while making at least this many model calls
ESCALATION_CHECK_SECONDS = 10


def _command(name, args):
    """The shell command a tool call runs, whitespace-normalized (bash, or a write/edit's then_run), else None."""
    if name == 'bash':
        command = args.get('command')
    elif name in ('write', 'edit') and isinstance(args.get('then_run'), dict):
        command = args['then_run'].get('command')
    else:
        return None
    return ' '.join(str(command).split()) if command else None


def escalation_signal(entries, now=None):
    """(signal, detail) when the trajectory in `entries` shows the worker is stuck, else None."""
    now = time.time() if now is None else now
    calls, results, model_calls = {}, [], []
    for entry in entries:
        message = entry.get('message') if entry.get('type') == 'message' else None
        if not isinstance(message, dict):
            continue
        if message.get('role') == 'assistant':
            model_calls.append(_epoch(entry.get('timestamp')) or now)
            for block in message.get('content') or []:
                if isinstance(block, dict) and block.get('type') == 'toolCall':
                    args = block.get('arguments') if isinstance(block.get('arguments'), dict) else {}
                    calls[block.get('id')] = (block.get('name'), args)
        elif message.get('role') == 'toolResult':
            name, args = calls.get(message.get('toolCallId'), (message.get('toolName'), {}))
            text = _text(message.get('content'))
            failed = bool(message.get('isError')) or '[then_run:failed]' in text
            changed = name in ('write', 'edit') and not (message.get('isError') and '[then_run:failed]' not in text)
            committed = name == 'bash' and not failed and 'git commit' in str(args.get('command', ''))
            results.append({'name': name, 'key': json.dumps([name, args], sort_keys=True), 'command': _command(name, args),
                            'failed': failed, 'error': bool(message.get('isError')), 'progress': changed or committed,
                            'at': _epoch(entry.get('timestamp')) or now})
    streak = collections.Counter()
    for r in results:   # FAIL_REPEATS: a command that keeps failing with no success of it in between
        if r['command']:
            streak[r['command']] = streak[r['command']] + 1 if r['failed'] else 0
            if streak[r['command']] >= FAIL_REPEATS:
                return 'repeated_failure', f"failed {streak[r['command']]} times: {_clip(r['command'], 160)}"
    recent = results[-ERROR_WINDOW:]
    if len(recent) == ERROR_WINDOW and sum(r['error'] for r in recent) >= ERROR_COUNT:
        return 'invalid_actions', f"{sum(r['error'] for r in recent)} of the last {ERROR_WINDOW} tool calls failed"
    window = results[-REPEAT_WINDOW:]
    if window and not any(r['progress'] for r in window):
        key, count = collections.Counter(r['key'] for r in window).most_common(1)[0]
        if count >= REPEAT_COUNT:
            return 'repeated_action', f"{count} identical calls among the last {len(window)}: {_clip(key, 160)}"
    last_progress = max([r['at'] for r in results if r['progress']], default=None)
    since = last_progress if last_progress is not None else (model_calls[0] if model_calls else now)
    calls_since = sum(1 for t in model_calls if t > since)
    if now - since >= STALL_MINUTES * 60 and calls_since >= STALL_CALLS:
        return 'no_progress', f"no file change or commit for {(now - since) / 60:.0f} min over {calls_since} model calls"
    return None


def call_judge(gateway_url, token, model, thinking, prompt, timeout=JUDGE_TIMEOUT):
    """One judge request through the gateway in the judge model's API; returns the reply text."""
    operation, body = judge_request(model, thinking, prompt)
    request = urllib.request.Request(f'{gateway_url}/{operation}', data=json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        payload = json.load(response)
    return message_text(payload) if operation == 'messages' else response_text(payload)


class ModelHandoff:
    """Supervisor-side controller; one Invocation per worker turn."""

    def __init__(self, run, config, gateway, judge=None):
        self.run, self.config, self.gateway = run, config, gateway
        self.settings = config['worker']['model_handoff']
        self.source = config['models'][config['worker']['model']]
        self.target = config['models'][self.settings['to']]
        self.judge_model = config['models'][self.settings['judge']]
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='model-judge')
        self.judge = judge or self.ask_judge
        self.orders = Path(run.root) / 'control' / 'model-handoff'
        self.orders.mkdir(parents=True, exist_ok=True)

    def begin(self, wid, generation, assignment, session, started=None):
        return Invocation(self, wid, generation, assignment, Path(session), started or time.time())

    def ask_judge(self, invocation, task_prompt, trajectory, signals):
        """One judge call through the run's gateway (accounted as actor model-judge)."""
        ledger = self.gateway.ledger
        token = ledger.identity(MODEL_JUDGE, invocation.generation, f"{invocation.wid}:{invocation.task}")
        try:
            prompt = (f'TASK GIVEN TO THE AGENT:\n{task_prompt}\n\nPROGRESS SIGNALS:\n{signals}\n\n'
                      f'RECENT TRAJECTORY (oldest first):\n{trajectory}\n\nDecide now.')
            return call_judge(self.gateway.url, token, self.judge_model, self.settings['judge_thinking'], prompt)
        finally:
            ledger.revoke(token)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)


class Invocation:
    def __init__(self, controller, wid, generation, assignment, session, started):
        self.c = controller
        self.wid, self.generation, self.session, self.started = wid, generation, session, started
        self.task = assignment['id']
        self.allowance = assignment.get('seconds')
        self.order_path = controller.orders / f'{wid}.json'
        self.order_path.unlink(missing_ok=True)
        # The task's own starting model (the coordinator may choose one per task); a task that already starts on the
        # handoff target has nothing to hand off.
        start = task_models.launch(controller.config, assignment)[0]
        self.source_id = controller.config['models'][start]['id']
        self.active = controller.settings.get('downgrade', True) and start != controller.settings['to']
        # Escalation (upgrade_to): watch the trajectory while the task runs on a model other than the upgrade target,
        # from the task's start or from the downgrade on; at most one escalation per task.
        self.current = start
        up = controller.settings.get('upgrade_to')
        self.up_key = up
        self.watch_from = started if up and start != up else None
        self.checked_at = 0
        self.up_decided_at = None
        self.up_applied_at = None
        self.up_signal = None
        self.judged_at_calls = None
        self.judgments = 0
        self.future = None
        self.pending_calls = None
        self.decided_at = None
        self.applied_at = None
        self.lock = threading.Lock()

    # ---- signals ---------------------------------------------------------------------------------

    def calls(self):
        """Settled-or-pending model requests of this invocation, by model id."""
        with self.c.gateway.ledger.db() as c:
            rows = c.execute('SELECT model,count(*) FROM requests WHERE actor=? AND generation=? GROUP BY model',
                             (self.wid, self.generation)).fetchall()
        return {r[0]: r[1] for r in rows}

    def candidates(self):
        """This invocation's scored submissions. A slow scorer can finish after the next task started, so a
        candidate belongs to the invocation that submitted it (its generation), not to the time it was recorded."""
        found = []
        for entry in self.c.run.candidates():
            if entry.get('worker') != self.wid:
                continue
            if entry.get('generation'):
                mine = entry['generation'] == self.generation
            else:  # records written before candidates carried the generation
                stamp = _epoch(entry.get('submitted_at'))
                mine = stamp is not None and stamp >= self.started
            if mine:
                found.append(entry)
        return sorted(found, key=lambda e: e.get('submitted_at', ''))

    def signals(self, source_calls):
        minutes = (time.time() - self.started) / 60
        lines = [f'- minutes in this task: {minutes:.0f}' + (f' of {self.allowance / 60:.0f} allowed' if self.allowance else ''),
                 f'- model calls so far in this task: {source_calls}']
        scored = self.candidates()
        if self.c.config.get('evaluation'):
            for entry in scored[-8:]:
                ev = entry.get('evaluation', {})
                at = (_epoch(entry.get('submitted_at')) or self.started) - self.started
                state = f"valid, score {ev.get('score')}" if ev.get('correct') else 'invalid: ' + _clip(ev.get('reason'), 160)
                lines.append(f'- submission at minute {at / 60:.0f}: {state}')
            best = self.c.run.best() or {}
            score = best.get('score', (best.get('evaluation') or {}).get('score'))
            if score is not None:
                lines.append(f"- best recorded score in the whole run: {score} ({self.c.config['evaluation']['direction']})")
        return '\n'.join(lines)

    # ---- lifecycle -------------------------------------------------------------------------------

    def poll(self):
        """Called every few seconds while the worker's process runs; never blocks on the judge."""
        if self.up_decided_at is not None:
            if self.up_applied_at is None:
                self.check_upgrade_applied()
            return
        if self.decided_at is not None and self.applied_at is None:
            self.check_applied()
        if self.watch_from is not None:
            self.check_escalation()
            return
        if self.decided_at is not None:
            return
        if self.future is not None:
            if not self.future.done():
                return
            self.settle_judgment()
            if self.decided_at is not None:
                return
        if not self.active:
            return
        source_calls = self.calls().get(self.source_id, 0)
        if source_calls < self.c.settings['min_calls']:
            return
        if self.judged_at_calls is not None and source_calls - self.judged_at_calls < self.c.settings['every_calls']:
            return
        self.judged_at_calls = source_calls
        prompt, trajectory = render_trajectory(session_entries(self.session, self.started - 1))
        signals = self.signals(source_calls)
        self.pending_calls = source_calls
        self.future = self.c.pool.submit(self.c.judge, self, prompt or '(task prompt not found)', trajectory or '(no steps yet)', signals)

    def settle_judgment(self):
        future, self.future = self.future, None
        calls = self.pending_calls
        self.judgments += 1
        try:
            decision = parse_decision(future.result())
        except Exception as error:  # a failed judgment keeps the worker model; try again later
            self.c.run.event('model_handoff_judge_error', worker=self.wid, task=self.task, error=f'{type(error).__name__}: {error}'[:300])
            return
        if decision is None:
            self.c.run.event('model_handoff_judge_unparsed', worker=self.wid, task=self.task)
            return
        self.c.run.event('model_handoff_judged', worker=self.wid, task=self.task, calls=calls,
                         minutes=round((time.time() - self.started) / 60, 1), **decision)
        if decision['handoff'] and self.c.run.state().get('status') == 'running':
            target = self.c.target
            self.decided_at = time.time()
            write_json(self.order_path, {'generation': self.generation, 'task': self.task, 'provider': provider_name(target),
                                         'model': target['id'], 'thinking': self.c.settings['thinking'],
                                         'decided_at': now(), 'phase': decision['phase'], 'reason': decision['reason']})
            self.c.run.event('model_handoff_decided', worker=self.wid, task=self.task, to=target['id'], calls=calls,
                             minutes=round((self.decided_at - self.started) / 60, 1))

    def check_applied(self):
        """The extension records its switch in the native session; read it back from there."""
        for entry in session_entries(self.session, self.decided_at - 1):
            if entry.get('type') == 'model_change' and entry.get('modelId') == self.c.target['id']:
                self.applied_at = _epoch(entry.get('timestamp')) or time.time()
                self.c.run.event('model_handoff_applied', worker=self.wid, task=self.task, to=self.c.target['id'],
                                 minutes=round((self.applied_at - self.started) / 60, 1))
                if model_state.visible(self.c.config):
                    model_state.record_switch(self.c.run.root, self.task, self.c.settings['to'], self.calls().get(self.source_id, 0))
                self.current = self.c.settings['to']
                if self.up_key and self.current != self.up_key:
                    self.watch_from = self.applied_at
                return
            if entry.get('type') == 'custom' and entry.get('customType') == 'swarm-model-handoff-v1':
                data = entry.get('data') or {}
                if data.get('status') not in (None, 'applied'):
                    self.applied_at = time.time()
                    self.c.run.event('model_handoff_not_applied', worker=self.wid, task=self.task, status=data.get('status'),
                                     error=str(data.get('error', ''))[:300])
                    return

    def check_escalation(self):
        """Escalate to upgrade_to when the trajectory since watch_from shows the worker is stuck."""
        if time.time() - self.checked_at < ESCALATION_CHECK_SECONDS or self.c.run.state().get('status') != 'running':
            return
        self.checked_at = time.time()
        found = escalation_signal(session_entries(self.session, self.watch_from - 1))
        if not found:
            return
        target = self.c.config['models'][self.up_key]
        self.up_decided_at, self.up_signal = time.time(), found[0]
        calls = self.calls().get(self.c.config['models'][self.current]['id'], 0)
        write_json(self.order_path, {'generation': self.generation, 'task': self.task, 'seq': 2, 'provider': provider_name(target),
                                     'model': target['id'], 'thinking': self.c.settings.get('upgrade_thinking'),
                                     'decided_at': now(), 'phase': 'escalation', 'reason': f'{found[0]}: {found[1]}'})
        self.c.run.event('model_upgrade_decided', worker=self.wid, task=self.task, to=target['id'], signal=found[0], detail=found[1],
                         calls_on_current=calls, minutes=round((self.up_decided_at - self.started) / 60, 1))

    def check_upgrade_applied(self):
        target_id = self.c.config['models'][self.up_key]['id']
        for entry in session_entries(self.session, self.up_decided_at - 1):
            if entry.get('type') == 'model_change' and entry.get('modelId') == target_id:
                self.up_applied_at = _epoch(entry.get('timestamp')) or time.time()
                self.c.run.event('model_upgrade_applied', worker=self.wid, task=self.task, to=target_id, signal=self.up_signal,
                                 minutes=round((self.up_applied_at - self.started) / 60, 1))
                if model_state.visible(self.c.config):
                    model_state.record_switch(self.c.run.root, self.task, self.up_key,
                                              self.calls().get(self.c.config['models'][self.current]['id'], 0))
                self.current = self.up_key
                return
            if entry.get('type') == 'custom' and entry.get('customType') == 'swarm-model-handoff-v1':
                data = entry.get('data') or {}
                if data.get('seq') == 2 and data.get('status') not in (None, 'applied'):
                    self.up_applied_at = time.time()
                    self.c.run.event('model_upgrade_not_applied', worker=self.wid, task=self.task, status=data.get('status'),
                                     error=str(data.get('error', ''))[:300])
                    return

    def finish(self, reason=None):
        if self.future is not None and self.future.done():
            self.settle_judgment()
        if self.decided_at is not None and self.applied_at is None:
            self.check_applied()
        if self.up_decided_at is not None and self.up_applied_at is None:
            self.check_upgrade_applied()
        self.order_path.unlink(missing_ok=True)
        self.c.run.event('model_handoff_summary', worker=self.wid, task=self.task, generation=self.generation,
                         judgments=self.judgments, decided=self.decided_at is not None, applied=self.applied_at is not None,
                         upgraded=self.up_applied_at is not None and self.current == self.up_key, upgrade_signal=self.up_signal,
                         calls_by_model=self.calls(), minutes=round((time.time() - self.started) / 60, 1), end=reason)
