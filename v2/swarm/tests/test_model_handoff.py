# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""worker.model_handoff: configuration, the judge's view of a task, and the supervisor-side controller.

The judge is a stand-in function and the gateway ledger is real (requests are inserted directly), so no
model or network is involved.
"""
import json
import tempfile
import time
import unittest
from concurrent.futures import wait
from datetime import datetime, timezone
from pathlib import Path

from helpers import MID, RunCase, load_config, make_run, resolve

from sol_pi_swarm import audit
from sol_pi_swarm import config as swarm_config
from sol_pi_swarm.config import MODEL_JUDGE
from sol_pi_swarm.gateway import AdmissionError, Ledger
from sol_pi_swarm.model_handoff import (STEP_LIMIT, ModelHandoff, escalation_signal, parse_decision, render_trajectory, response_text,
                                       session_entries)
from sol_pi_swarm.run import Run
from sol_pi_swarm.runtime.pi import Pi as PiRuntime
from sol_pi_swarm.util import write_json

HANDOFF = {'worker': {'model_handoff': {'enabled': True}}}
SCORED = {'evaluation': {'command': 'echo 1'}}


def stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def message(role, content, epoch, **extra):
    return {'type': 'message', 'timestamp': stamp(epoch), 'message': {'role': role, 'content': content, **extra}}


class Config(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name)

    def test_on_in_the_shipped_defaults_and_off_when_disabled(self):
        self.assertIsNotNone(resolve(self.project, shipped=True)['worker']['model_handoff'])
        config = resolve(self.project, {'worker': {'model_handoff': {'enabled': False}}}, shipped=True)
        self.assertIsNone(config['worker']['model_handoff'])
        self.assertNotIn(config['models']['luna']['id'], swarm_config.models_for(config, 'w00'))
        self.assertEqual(swarm_config.models_for(config, MODEL_JUDGE), set())

    def test_defaults_when_enabled(self):
        config = resolve(self.project, HANDOFF)
        self.assertEqual(config['worker']['model_handoff'], {
            'to': 'luna', 'thinking': 'xhigh', 'judge': 'luna', 'judge_thinking': 'high',
            'min_calls': 10, 'every_calls': 10, 'downgrade': True, 'upgrade_to': None, 'upgrade_thinking': 'xhigh'})
        luna, sol = config['models']['luna']['id'], config['models']['sol']['id']
        self.assertTrue({luna, sol} <= swarm_config.models_for(config, 'w00'))
        self.assertEqual(swarm_config.models_for(config, MODEL_JUDGE), {luna})

    def test_rejects_invalid_settings(self):
        cases = [({'to': 'sol'}, 'must differ'), ({'to': 'nope'}, 'not defined'), ({'to': 'opus'}, "worker model's api"),
                 ({'start': 'calls'}, 'start was removed'), ({'every_calls': 0}, 'every_calls'), ({'min_calls': -1}, 'min_calls'),
                 ({'thinking': 'huge'}, 'thinking must be')]
        for settings, message_part in cases:
            with self.subTest(settings=settings):
                with self.assertRaisesRegex(ValueError, message_part):
                    resolve(self.project, {'worker': {'model_handoff': {'enabled': True, **settings}}})

    def test_pi_runtime_loads_the_extension_and_the_target_model(self):
        config = resolve(self.project, HANDOFF)
        runtime = PiRuntime(config)
        ids = {m['id'] for p in runtime.models_file()['providers'].values() for m in p['models']}
        self.assertIn(config['models']['luna']['id'], ids)
        args = runtime.worker_command(Path('/run'), Path('/run/sessions/w00.jsonl'), 'go', 'sol', 'xhigh')
        self.assertIn('/run/harness/sol_pi_swarm/runtime/pi_extensions/worker-handoff.mjs', args)
        plain = PiRuntime(resolve(self.project)).worker_command(Path('/run'), Path('/run/sessions/w00.jsonl'), 'go', 'sol', 'xhigh')
        self.assertFalse(any('worker-handoff' in a for a in plain))


class JudgeView(unittest.TestCase):
    def test_renders_only_this_invocation(self):
        t = 1_800_000_000
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp) / 'w00.jsonl'
            rows = [{'type': 'session', 'timestamp': stamp(t - 500)},
                    message('user', 'old task', t - 400),
                    message('assistant', [{'type': 'text', 'text': 'old work'}], t - 390),
                    message('user', [{'type': 'text', 'text': 'Task t7: make it faster'}], t),
                    message('assistant', [{'type': 'thinking', 'thinking': 'secret'}, {'type': 'text', 'text': 'Profiling first.'},
                                          {'type': 'toolCall', 'name': 'bash', 'arguments': {'command': 'make bench'}}], t + 5),
                    message('toolResult', [{'type': 'text', 'text': 'x' * 5000}], t + 9, toolName='bash', isError=True),
                    {'type': 'model_change', 'timestamp': stamp(t + 10), 'modelId': 'm'}]
            session.write_text('\n'.join(json.dumps(r) for r in rows) + '\n')
            prompt, steps = render_trajectory(session_entries(session, t - 1))
        self.assertEqual(prompt, 'Task t7: make it faster')
        self.assertIn('AGENT: Profiling first.', steps)
        self.assertIn('TOOL CALL bash: {"command": "make bench"}', steps)
        self.assertIn('RESULT bash (error): ', steps)
        self.assertLess(len(steps), 1200)
        self.assertNotIn('old work', steps)
        self.assertNotIn('secret', steps)

    def test_keeps_the_most_recent_steps(self):
        entries = [message('user', 'task', 1)] + [message('assistant', [{'type': 'text', 'text': f'step {i}'}], 2 + i) for i in range(STEP_LIMIT + 20)]
        _, steps = render_trajectory(entries)
        self.assertTrue(steps.startswith('[... 20 earlier steps omitted ...]'))
        self.assertIn(f'step {STEP_LIMIT + 19}', steps)
        self.assertNotIn('step 19\n', steps)

    def test_parses_the_decision(self):
        self.assertEqual(parse_decision('ok {"handoff": true, "phase": "tuning", "reason": "works"}'),
                         {'handoff': True, 'phase': 'tuning', 'reason': 'works'})
        self.assertIsNone(parse_decision('{"handoff": "yes"}'))
        self.assertIsNone(parse_decision('no json'))
        payload = {'output': [{'type': 'reasoning'}, {'type': 'message', 'content': [{'type': 'output_text', 'text': '{"handoff": false}'}]}]}
        self.assertEqual(response_text(payload), '{"handoff": false}')


class FakeGateway:
    def __init__(self, root, config):
        self.ledger = Ledger(root, config)
        self.url = 'http://127.0.0.1:9/v1'


class ControllerCase(RunCase):
    """A controller and one worker invocation (w00, generation gen1, task t1) with helpers; no tests here."""
    PROJECT = {**SCORED, 'worker': {'model_handoff': {'enabled': True, 'min_calls': 10, 'every_calls': 5}}}

    def setUp(self):
        super().setUp()
        self.run = Run(self.root)
        self.gateway = FakeGateway(self.root, self.config)
        self.replies = []
        self.seen = []
        self.controller = ModelHandoff(self.run, self.config, self.gateway, judge=self.judge)
        self.addCleanup(self.controller.close)
        self.session = self.root / 'sessions' / 'w00.jsonl'
        self.started = time.time() - 60
        self.session.write_text(json.dumps(message('user', 'Task t1: improve the solver', self.started + 1)) + '\n')
        self.inv = self.controller.begin('w00', 'gen1', {'id': 't1', 'seconds': 3000}, self.session, self.started)
        self.sol, self.luna = self.config['models']['sol']['id'], self.config['models']['luna']['id']

    def judge(self, invocation, prompt, trajectory, signals):
        self.seen.append((prompt, signals))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def calls(self, n, model=None):
        with self.gateway.ledger.db() as c:
            for _ in range(n):
                c.execute("INSERT INTO requests VALUES(hex(randomblob(8)),'w00','gen1','t1',?,'responses',?,NULL,'settled',NULL,1)",
                          (model or self.sol, time.time()))

    def candidate(self, correct, score=1.0, label='a', generation='gen1'):
        cid = label * 64
        write_json(self.root / 'candidates' / cid / 'candidate.json', {
            'id': cid, 'worker': 'w00', 'generation': generation, 'submitted_at': stamp(time.time()),
            'evaluation': {'correct': correct, 'score': score if correct else None, 'reason': None if correct else 'wrong output'}})

    def step(self):
        """One poll, waiting for a judgment it started to finish, then one more poll to settle it."""
        self.inv.poll()
        if self.inv.future is not None:
            wait([self.inv.future], timeout=5)
            self.inv.poll()

    def events(self, kind):
        return [json.loads(l) for l in (self.root / 'events.jsonl').read_text().splitlines() if json.loads(l)['type'] == kind] \
            if (self.root / 'events.jsonl').exists() else []


class Controller(ControllerCase):

    def test_judges_from_min_calls_then_every_few_calls_whatever_the_scores(self):
        self.candidate(True, 7.5)
        self.candidate(False, label='b')
        self.calls(9)
        self.step()
        self.assertEqual(self.seen, [], 'a valid score does not start the judging; the call count does')
        self.calls(1)
        self.replies = ['{"handoff": false, "phase": "design", "reason": "still comparing"}']
        self.step()
        self.assertEqual(len(self.seen), 1)
        self.assertIn('Task t1: improve the solver', self.seen[0][0])
        self.assertIn('valid, score 7.5', self.seen[0][1], 'scores of the task are shown as context')
        self.assertIn('invalid: wrong output', self.seen[0][1])
        self.calls(4)
        self.step()
        self.assertEqual(len(self.seen), 1)
        self.calls(1)
        self.replies = ['{"handoff": false, "phase": "debugging", "reason": "unclear failure"}']
        self.step()
        self.assertEqual(len(self.seen), 2)
        self.assertEqual([e['phase'] for e in self.events('model_handoff_judged')], ['design', 'debugging'])
        self.assertFalse(self.inv.order_path.exists())

    def test_approval_orders_the_switch_and_reads_it_back_from_the_session(self):
        self.calls(10)
        self.replies = ['{"handoff": true, "phase": "tuning", "reason": "approach works"}']
        self.step()
        order = json.loads(self.inv.order_path.read_text())
        self.assertEqual({k: order[k] for k in ('generation', 'task', 'provider', 'model', 'thinking')},
                         {'generation': 'gen1', 'task': 't1', 'provider': 'openai-responses', 'model': self.luna, 'thinking': 'xhigh'})
        self.assertEqual(len(self.events('model_handoff_decided')), 1)
        self.calls(50)
        self.step()
        self.assertEqual(len(self.seen), 1, 'one-way: no further judgments after an approval')
        self.assertEqual(self.events('model_handoff_applied'), [])
        with self.session.open('a') as out:
            out.write(json.dumps({'type': 'model_change', 'timestamp': stamp(time.time() + 1), 'provider': 'openai-responses',
                                  'modelId': self.luna}) + '\n')
        self.step()
        self.assertEqual(len(self.events('model_handoff_applied')), 1)
        self.calls(6, self.luna)
        self.inv.finish('reported')
        summary = self.events('model_handoff_summary')[-1]
        self.assertEqual((summary['decided'], summary['applied'], summary['judgments']), (True, True, 1))
        self.assertEqual(summary['calls_by_model'], {self.sol: 60, self.luna: 6})
        self.assertFalse(self.inv.order_path.exists())

    def test_extension_failure_is_reported(self):
        self.calls(10)
        self.replies = ['{"handoff": true, "phase": "p", "reason": "r"}']
        self.step()
        with self.session.open('a') as out:
            out.write(json.dumps({'type': 'custom', 'customType': 'swarm-model-handoff-v1', 'timestamp': stamp(time.time() + 1),
                                  'data': {'status': 'model_not_found'}}) + '\n')
        self.step()
        self.assertEqual(self.events('model_handoff_not_applied')[0]['status'], 'model_not_found')

    def test_a_failed_or_unreadable_judgment_keeps_the_worker_model(self):
        self.calls(10)
        self.replies = [RuntimeError('provider down')]
        self.step()
        self.calls(5)
        self.replies = ['I think so']
        self.step()
        self.assertEqual(len(self.events('model_handoff_judge_error')), 1)
        self.assertEqual(len(self.events('model_handoff_judge_unparsed')), 1)
        self.assertFalse(self.inv.order_path.exists())

    def test_scores_of_other_invocations_are_not_shown(self):
        self.candidate(True, 9.0, label='e', generation='previous')
        cid = 'c' * 64
        write_json(self.root / 'candidates' / cid / 'candidate.json', {
            'id': cid, 'worker': 'w00', 'submitted_at': stamp(self.started - 100), 'evaluation': {'correct': True, 'score': 8}})
        self.calls(10)
        self.replies = ['{"handoff": false, "phase": "p", "reason": "r"}']
        self.step()
        self.assertNotIn('score 9.0', self.seen[0][1])
        self.assertNotIn('score 8', self.seen[0][1])

    def test_stale_order_from_an_earlier_invocation_is_removed(self):
        write_json(self.controller.orders / 'w00.json', {'generation': 'old'})
        self.controller.begin('w00', 'gen2', {'id': 't2'}, self.session)
        self.assertFalse((self.controller.orders / 'w00.json').exists())


class Unscored(ControllerCase):
    PROJECT = {'worker': {'model_handoff': {'enabled': True, 'min_calls': 8, 'every_calls': 5}}}

    def test_starts_after_min_calls_without_a_scorer(self):
        self.calls(7)
        self.step()
        self.assertEqual(self.seen, [])
        self.calls(1)
        self.replies = ['{"handoff": false, "phase": "p", "reason": "r"}']
        self.step()
        self.assertEqual(len(self.seen), 1)


class Audit(RunCase):
    PROJECT = HANDOFF

    def test_judge_calls_must_belong_to_the_worker_invocation_they_judged(self):
        worker = self.worker()
        task = self.assign(worker)['id']
        self.slots.start(worker, 'gen1', self.deadline())
        ledger = Ledger(self.root, self.config)
        luna, sol = self.config['models']['luna']['id'], self.config['models']['sol']['id']

        def check(*rows):
            with ledger.db() as c:
                c.execute('DELETE FROM requests')
                for actor, generation, task_field, model in rows:
                    c.execute("INSERT INTO requests VALUES(hex(randomblob(8)),?,?,?,?,'responses',0,0,'settled',NULL,1)",
                              (actor, generation, task_field, model))
            return audit.team_checks(Run(self.root))[0]['model_call_attribution']

        self.assertTrue(check((worker, 'gen1', task, sol), (worker, 'gen1', task, luna), (MODEL_JUDGE, 'gen1', f'{worker}:{task}', luna)))
        self.assertFalse(check((MODEL_JUDGE, 'gen1', f'{worker}:{task}', sol)), 'judge on a model it may not use')
        self.assertFalse(check((MODEL_JUDGE, 'other', f'{worker}:{task}', luna)), 'judge for another invocation')
        self.assertFalse(check((MODEL_JUDGE, 'gen1', f'w99:{task}', luna)), 'judge for a worker that does not own the task')
        usage = {'input_tokens': 10, 'output_tokens': 1, 'input_tokens_details': {'cached_tokens': 0}}
        with ledger.db() as c:
            c.execute('UPDATE requests SET usage=?', (json.dumps(usage),))
        self.assertTrue(any(k.startswith('model_judge/') for k in audit.usage_report(Run(self.root))['by_role_and_model']))


class GatewayAccounting(unittest.TestCase):
    def test_judge_identity_is_admitted_for_the_judge_model_only_and_reported_apart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_run(tmp, HANDOFF, repo=False)
            config = load_config(root)
            ledger = Ledger(root, config)
            token = ledger.identity(MODEL_JUDGE, 'gen1', 'w00:t1')
            request = ledger.admit(token, {'model': config['models']['luna']['id']}, 'responses')
            ledger.settle(request, {'input_tokens': 1000, 'output_tokens': 100, 'input_tokens_details': {'cached_tokens': 0}})
            with self.assertRaises(AdmissionError):
                ledger.admit(token, {'model': config['models']['sol']['id']}, 'responses')
            self.assertIn('model_judge', ledger.snapshot()['by_role_usd'])
            self.assertNotIn('workers', ledger.snapshot()['by_role_usd'])



class TaskModels(ControllerCase):
    """The coordinator picks a model per task (sol, mid or luna) in one shared session; handoff starts from it."""
    PROJECT = {**SCORED, 'features': {'task_models': True},
               'team': {'task_models': ['sol', 'mid', 'luna'], 'task_models_session': 'shared', 'task_model_fields': ['model']},
               'worker': {'model_handoff': {'enabled': True, 'min_calls': 10, 'every_calls': 5}}, 'models': {'mid': MID}}

    def test_a_task_started_on_the_target_is_never_judged(self):
        inv = self.controller.begin('w00', 'gen1', {'id': 't2', 'seconds': 600, 'model': 'luna'}, self.session, self.started)
        self.assertFalse(inv.active)
        self.calls(30, self.luna)
        inv.poll()
        self.assertIsNone(inv.future)
        self.assertEqual(self.seen, [])

    def test_a_task_started_on_mid_hands_off_from_mid_and_the_coordinator_sees_it(self):
        from sol_pi_swarm import model_state
        mid = self.config['models']['mid']['id']
        model_state.record_start(self.root, 't3', 'w00', 'mid')
        self.inv = self.controller.begin('w00', 'gen1', {'id': 't3', 'seconds': 600, 'model': 'mid'}, self.session, self.started)
        self.calls(9, self.sol)                                    # other models' calls do not count toward the start
        self.calls(9, mid)
        self.step()
        self.assertEqual(self.seen, [])
        self.calls(1, mid)
        self.replies = ['{"handoff": true, "phase": "measurement", "reason": "approach validated"}']
        self.step()
        self.assertEqual(len(self.events('model_handoff_decided')), 1)
        with self.session.open('a') as out:
            out.write(json.dumps({'type': 'model_change', 'timestamp': stamp(time.time() + 1), 'provider': 'openai-responses',
                                  'modelId': self.luna}) + '\n')
        self.step()
        self.assertEqual(model_state.describe(model_state.load(self.root)['t3']), 'mid→luna@10')


def tool_step(epoch, call_id, name, args, result_text='ok', error=False):
    """One assistant tool call and its result as Pi session entries."""
    return [message('assistant', [{'type': 'toolCall', 'id': call_id, 'name': name, 'arguments': args}], epoch),
            message('toolResult', [{'type': 'text', 'text': result_text}], epoch + 1, toolCallId=call_id, toolName=name, isError=error)]


class EscalationSignals(unittest.TestCase):
    """Trajectory signals that a worker is stuck (repeated failures, invalid or repeated actions, no progress)."""
    T = 1_800_000_000

    def steps(self, specs):
        out = []
        for i, (name, args, text, error) in enumerate(specs):
            out += tool_step(self.T + 10 * i, f'c{i}', name, args, text, error)
        return out

    def test_a_healthy_trajectory_does_not_escalate(self):
        specs = []
        for i in range(12):
            specs += [('edit', {'path': 'a.py', 'edits': [i]}, 'Successfully replaced 1 block(s)', False),
                      ('bash', {'command': 'pytest -q'}, 'Command exited with code 1' if i < 3 else '5 passed', i < 3)]
        self.assertIsNone(escalation_signal(self.steps(specs), now=self.T + 300))

    def test_the_same_command_failing_again_and_again(self):
        specs = []
        for i in range(4):
            specs += [('edit', {'path': 'a.py', 'edits': [i]}, 'Successfully replaced 1 block(s)', False),
                      ('bash', {'command': 'pytest  -q'}, 'FAILED\nCommand exited with code 1', True)]
        self.assertEqual(escalation_signal(self.steps(specs), now=self.T + 100)[0], 'repeated_failure')
        # a write whose then_run check keeps failing counts the same way
        specs = [('write', {'path': 'a.py', 'content': str(i), 'then_run': {'command': 'make check', 'timeout': 30}},
                  'Successfully wrote 1 bytes to a.py  [then_run:failed]  Command exited with code 2', True) for i in range(4)]
        signal = escalation_signal(self.steps(specs), now=self.T + 100)
        self.assertEqual(signal[0], 'repeated_failure')
        self.assertIn('make check', signal[1])

    def test_many_invalid_actions(self):
        specs = [('bash', {'command': f'tool{i} --flag'}, 'Command exited with code 2', i % 5 != 0) for i in range(10)]
        self.assertEqual(escalation_signal(self.steps(specs), now=self.T + 100)[0], 'invalid_actions')

    def test_repeating_one_call_without_changing_files(self):
        specs = [('read', {'path': 'log.txt'}, 'same', False), ('bash', {'command': 'ls'}, 'x', False)] * 3
        self.assertEqual(escalation_signal(self.steps(specs), now=self.T + 100)[0], 'repeated_action')

    def test_no_progress_for_long(self):
        specs = [('read', {'path': f'f{i}.py'}, 'text', False) for i in range(25)]
        entries = self.steps(specs)
        self.assertIsNone(escalation_signal(entries, now=self.T + 300))
        self.assertEqual(escalation_signal(entries, now=self.T + 11 * 60)[0], 'no_progress')
        specs[-1] = ('write', {'path': 'out.py', 'content': 'x'}, 'Successfully wrote', False)
        self.assertIsNone(escalation_signal(self.steps(specs), now=self.T + 11 * 60))


class Escalation(ControllerCase):
    """Sol starts, the judge hands the task to Luna, and stuck Luna is escalated back to Sol (once)."""
    PROJECT = {**SCORED, 'worker': {'model_handoff': {'enabled': True, 'min_calls': 10, 'every_calls': 5, 'upgrade_to': 'sol'}}}

    def stuck(self, start):
        with self.session.open('a') as out:
            for i in range(4):
                for entry in tool_step(start + i, f'f{i}', 'bash', {'command': 'pytest -q'}, 'Command exited with code 1', True):
                    out.write(json.dumps(entry) + '\n')

    def switch(self, model_id):
        with self.session.open('a') as out:
            out.write(json.dumps({'type': 'model_change', 'timestamp': stamp(time.time() + 1), 'provider': 'openai-responses',
                                  'modelId': model_id}) + '\n')

    def test_down_then_up_once(self):
        from sol_pi_swarm import model_state
        model_state.record_start(self.root, 't1', 'w00', 'sol')
        self.stuck(time.time() - 30)                      # failures on Sol before the handoff do not count
        self.calls(10)
        self.replies = ['{"handoff": true, "phase": "tuning", "reason": "approach works"}']
        self.step()
        self.switch(self.luna)
        self.inv.poll()
        self.assertEqual(self.inv.current, 'luna')
        self.inv.checked_at = 0
        self.inv.poll()
        self.assertEqual(self.events('model_upgrade_decided'), [])
        self.stuck(time.time() + 2)
        self.calls(7, self.luna)
        self.inv.checked_at = 0
        self.inv.poll()
        [decided] = self.events('model_upgrade_decided')
        self.assertEqual((decided['signal'], decided['calls_on_current']), ('repeated_failure', 7))
        order = json.loads(self.inv.order_path.read_text())
        self.assertEqual((order['seq'], order['model'], order['thinking']), (2, self.sol, 'xhigh'))
        self.switch(self.sol)
        self.inv.poll()
        self.assertEqual(len(self.events('model_upgrade_applied')), 1)
        self.assertEqual(model_state.describe(model_state.load(self.root)['t1']), 'sol→luna@10→sol@7')
        self.stuck(time.time() + 5)
        self.inv.checked_at = 0
        self.inv.poll()
        self.assertEqual(len(self.events('model_upgrade_decided')), 1, 'one escalation per task')
        self.inv.finish('reported')
        summary = self.events('model_handoff_summary')[-1]
        self.assertEqual((summary['applied'], summary['upgraded'], summary['upgrade_signal']), (True, True, 'repeated_failure'))


class LunaFirst(ControllerCase):
    """Luna starts every task (no downgrade judge); a stuck task escalates to Sol."""
    PROJECT = {**SCORED, 'worker': {'model': 'luna', 'model_handoff': {'enabled': True, 'downgrade': False, 'upgrade_to': 'sol'}}}

    def test_escalates_without_any_judge_call(self):
        self.assertFalse(self.inv.active)
        self.calls(30, self.luna)
        self.step()
        self.assertEqual(self.seen, [])
        with self.session.open('a') as out:
            for i in range(10):
                for entry in tool_step(time.time() + i, f'e{i}', 'bash', {'command': f'cmd{i}'}, 'Command exited with code 127', True):
                    out.write(json.dumps(entry) + '\n')
        self.inv.checked_at = 0
        self.inv.poll()
        [decided] = self.events('model_upgrade_decided')
        self.assertEqual(decided['signal'], 'invalid_actions')

    def test_config_rules(self):
        from sol_pi_swarm import config as swarm_config
        self.assertEqual(self.config['worker']['model_handoff']['upgrade_to'], 'sol')
        self.assertIn(self.config['models']['sol']['id'], swarm_config.models_for(self.config, 'w00'))
        for bad in ({'downgrade': False}, {'downgrade': False, 'upgrade_to': 'nope'}, {'upgrade_to': 'luna', 'to': 'luna', 'downgrade': False},
                    {'downgrade': 'no', 'upgrade_to': 'sol'}, {'upgrade_to': 'opus', 'downgrade': False}):
            with self.assertRaises(ValueError, msg=bad):
                resolve(self.root / 'x', {'worker': {'model': 'luna', 'model_handoff': {'enabled': True, **bad}}})


if __name__ == '__main__':
    unittest.main()
