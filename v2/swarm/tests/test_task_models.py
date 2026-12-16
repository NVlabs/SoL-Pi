# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Per-task model, tools and context (task_models.py, the sub-agent tuple <I, C, T, M>)."""
import json
import tempfile
import unittest
from pathlib import Path

import helpers
from sol_pi_swarm import config as swarm_config
from sol_pi_swarm import prompts
from sol_pi_swarm import task_models as tm
from sol_pi_swarm.coordinator_tools import Adapter
from sol_pi_swarm.run import Run
from sol_pi_swarm.supervisor import Supervisor

TUPLE = {'team': {'max_workers': 3, 'task_models': ['opus']}, 'features': {'task_models': True},
         'worker': {'model': 'luna', 'thinking': 'high'}, 'reducer': {'model': 'luna'}}
PLAIN = {'team': {'max_workers': 3}, 'worker': {'model': 'luna', 'thinking': 'high'}, 'reducer': {'model': 'luna'}}


def config_for(project_cfg):
    with tempfile.TemporaryDirectory() as tmp:
        return helpers.resolve(Path(tmp), project_cfg)


class TupleCase(helpers.RunCase):
    PROJECT = TUPLE

    def setUp(self):
        super().setUp()
        self.run = Run(self.root)
        self.adapter = Adapter(self.run)

    def dispatch(self, worker=None, **fields):
        if worker is None:
            self.n += 1
            worker = self.adapter.call('team', {'action': 'create_worker', 'request_id': f'tuple-{self.n}'})['result']['worker']
        return worker, self.adapter.call('dispatch', {'tasks': [{'worker': worker, 'goal': 'Profile M=256', 'seconds': 60, **fields}]})


class Disabled(TupleCase):
    PROJECT = PLAIN

    def test_disabled_rejects_tuple_fields_and_keeps_record(self):
        self.assertFalse(tm.enabled(self.config))
        _, result = self.dispatch(model='opus')
        self.assertIn('Unknown dispatch field', result['result']['entries'][0]['error'])
        _, result = self.dispatch()
        value = result['result']['entries'][0]['value']
        self.assertFalse({'context', 'tools', 'model'} & set(value))

    def test_launch_uses_the_worker_settings(self):
        self.assertEqual(tm.launch(self.config, {'id': 't1'}), ('luna', 'high', None, ''))
        self.assertEqual(tm.launch(self.config, None), ('luna', 'high', None, ''))


class Enabled(TupleCase):
    def test_enabled_stores_fields_and_work_returns_them(self):
        self.assertTrue(tm.enabled(self.config))
        worker, result = self.dispatch(context='WORKED: split-K. FAILED: 2-CTA.', tools=['bash', 'read'], model='opus')
        value = result['result']['entries'][0]['value']
        self.assertEqual((value['model'], value['tools'], value['context']), ('opus', ['read', 'bash'], 'WORKED: split-K. FAILED: 2-CTA.'))
        started = self.start(worker, 'gen-1')
        self.assertEqual(started['model'], 'opus')
        self.assertEqual(started['tools'], ['read', 'bash'])
        current = self.slots.current(worker)
        self.assertEqual(current['task']['context'], 'WORKED: split-K. FAILED: 2-CTA.')

    def test_defaults_are_omitted_and_invalid_values_rejected(self):
        worker, result = self.dispatch(model='luna', tools=list(tm.TOOL_UNIVERSE), context='  ')
        self.assertTrue(result['result']['entries'][0]['ok'], result)
        self.assertFalse({'context', 'tools', 'model'} & set(result['result']['entries'][0]['value']))
        for bad in ({'model': 'sol'}, {'model': ['opus']}, {'tools': ['browser']}, {'tools': []}, {'tools': 'bash'},
                    {'context': 'x' * (tm.CONTEXT_LIMIT + 1)}, {'context': 5}):
            _, result = self.dispatch(worker=worker, **bad)
            self.assertFalse(result['result']['entries'][0]['ok'], bad)

    def test_validate_entry(self):
        self.assertEqual(tm.validate_entry(self.config, {'tools': ['write', 'read']}), {'tools': ['read', 'write']})
        self.assertEqual(tm.validate_entry(self.config, {'context': 'c', 'model': 'opus'}), {'context': 'c', 'model': 'opus'})
        self.assertEqual(tm.validate_entry(self.config, {'goal': 'g'}), {})
        with self.assertRaisesRegex(ValueError, 'at least one tool'):
            tm.validate_entry(self.config, {'tools': []})
        with self.assertRaisesRegex(ValueError, 'must be one of: luna, opus'):
            tm.validate_entry(self.config, {'model': 'sol'})

    def test_launch_chooses_model_thinking_tools_and_session(self):
        self.assertEqual(tm.launch(self.config, {'id': 't1'}), ('luna', 'high', None, ''))
        self.assertEqual(tm.launch(self.config, {'id': 't2', 'model': 'opus', 'tools': ['read', 'bash']}),
                         ('opus', 'high', ['read', 'bash'], '--opus'))
        self.assertEqual(tm.model_pool(self.config), {'luna': 'high', 'opus': 'high'})

    def test_model_entry_thinking_overrides_the_worker_level(self):
        config = config_for({**TUPLE, 'models': {'opus': {'thinking': 'xhigh'}}})
        self.assertEqual(tm.model_pool(config), {'luna': 'high', 'opus': 'xhigh'})
        self.assertEqual(tm.launch(config, {'model': 'opus'})[1], 'xhigh')

    def test_supervisor_command_uses_the_chosen_model_and_its_own_session(self):
        supervisor = Supervisor(self.root)
        worker, result = self.dispatch(model='opus', tools=['read', 'bash'])
        task = self.start(worker, 'g')
        args, stdin, runtime = supervisor.command(worker, 1, task, None)
        self.assertIsNone(stdin)
        self.assertEqual(runtime.name, 'pi')
        joined = ' '.join(args)
        self.assertIn('--provider anthropic-messages', joined)
        self.assertIn('--model ' + self.config['models']['opus']['id'], joined)
        self.assertIn('--thinking high', joined)
        self.assertIn('--tools read,bash', joined)
        self.assertIn(f'--session {self.root}/sessions/{worker}--opus.jsonl', joined)
        self.assertIn(self.config['models']['opus']['id'] + ' high', args[-1])      # the prompt names the chosen model
        events = [json.loads(x) for x in (self.root / 'events.jsonl').read_text().splitlines()]
        self.assertEqual(events[-1]['type'], 'task_model_launch')
        plain = dict(task)
        plain.pop('model')
        plain.pop('tools')
        args, _, _ = supervisor.command(worker, 1, plain, None)
        joined = ' '.join(args)
        self.assertIn('--provider openai-responses', joined)
        self.assertIn(f'--session {self.root}/sessions/{worker}.jsonl', joined)
        self.assertNotIn('--tools', joined)

    def test_gateway_model_sets(self):
        ids = self.config['models']
        self.assertEqual(swarm_config.models_for(config_for(PLAIN), 'w00'), {ids['luna']['id']})
        self.assertEqual(swarm_config.models_for(self.config, 'w00'), {ids['luna']['id'], ids['opus']['id']})

    def test_prompts_carry_contract_only_when_enabled(self):
        for project, on in ((PLAIN, False), (TUPLE, True)):
            config = config_for(project)
            contract = prompts.runtime_contract(self.root, config)
            worker = prompts.worker_prompt(self.root, config, 'w00', 1)
            self.assertEqual('subagent_tuple_contract' in contract, on)
            self.assertEqual('"context", "tools" and "model"' in contract['bindings']['delegate']['description'], on)
            self.assertEqual('SUB-AGENT TUPLE' in worker, on)
        table = tm.coordinator_contract(self.config)
        self.assertIn('| opus |', table)
        self.assertIn('| luna |', table)
        self.assertIn('$4', table)
        self.assertIn('"luna" or "opus"', table)
        opus = self.config['models']['opus']['id']
        self.assertIn(f'{opus} high', prompts.worker_prompt(self.root, self.config, 'w00', 1, model=opus, thinking='high'))

    def test_single_entry_pool_is_disabled(self):
        config = config_for({**TUPLE, 'team': {'max_workers': 3, 'task_models': ['luna']}})
        self.assertEqual(config['team']['task_models'], ['luna'])
        self.assertFalse(tm.enabled(config))



SHARED = {'team': {'max_workers': 3, 'task_models': ['sol', 'mid', 'luna'], 'task_models_session': 'shared', 'task_model_fields': ['model']},
          'features': {'task_models': True}, 'worker': {'model': 'sol', 'thinking': 'xhigh', 'model_handoff': {'enabled': True}},
          'reducer': {'model': 'sol'}, 'models': {'mid': helpers.MID}}


class SharedSessionModelOnly(TupleCase):
    """Per-task model only, one session per worker across models, and the coordinator sees which model runs."""
    PROJECT = SHARED

    def test_config_validation(self):
        for bad in ({'task_models_session': 'pooled'}, {'task_model_fields': ['model', 'budget']}, {'task_model_fields': []},
                    {'task_models': ['sol', 'opus'], 'task_models_session': 'shared'}):
            with self.assertRaises(ValueError, msg=bad):
                config_for({**SHARED, 'team': {**SHARED['team'], **bad}})
        self.assertEqual((self.config['team']['task_models_session'], self.config['team']['task_model_fields']), ('shared', ['model']))
        plain = config_for(PLAIN)
        self.assertEqual((plain['team']['task_models_session'], plain['team']['task_model_fields']), ('separate', ['context', 'tools', 'model']))

    def test_only_model_is_accepted_and_every_model_shares_the_session(self):
        worker, result = self.dispatch(context='WORKED: x')
        self.assertIn('Unknown dispatch field', result['result']['entries'][0]['error'])
        worker, result = self.dispatch(worker=worker, model='mid')
        self.assertTrue(result['result']['entries'][0]['ok'], result)
        task = self.start(worker, 'g')
        self.assertEqual(tm.launch(self.config, task), ('mid', 'xhigh', None, ''))
        args, _, _ = Supervisor(self.root).command(worker, 1, task, None)
        joined = ' '.join(args)
        self.assertIn('--model ' + self.config['models']['mid']['id'], joined)
        self.assertIn(f'--session {self.root}/sessions/{worker}.jsonl', joined)

    def test_contract_names_only_the_model_choice_and_the_handoff_view(self):
        text = tm.coordinator_contract(self.config)
        self.assertTrue(text.startswith('PER-TASK MODEL'))
        self.assertNotIn('context (optional', text)
        self.assertIn('"sol" or "mid" or "luna"', text)
        self.assertIn('keeps its own session across models', text)
        self.assertIn('sol→luna@20', text)
        self.assertIn('| mid |', text)
        contract = prompts.runtime_contract(self.root, self.config)
        self.assertIn('Each entry may also set "model" (see', contract['bindings']['delegate']['description'])
        worker = prompts.worker_prompt(self.root, self.config, 'w00', 1)
        self.assertIn('PER-TASK MODEL', worker)
        self.assertNotIn('SUB-AGENT TUPLE', worker)

    def test_observe_and_reports_show_each_task_model(self):
        from sol_pi_swarm import compact, model_state
        worker, _ = self.dispatch(model='mid')
        task = self.start(worker, 'g1')
        model_state.record_start(self.root, task['id'], worker, 'mid')
        [line] = [w for w in self.slots.board()['workers'] if w['worker'] == worker]
        self.assertEqual(line['active']['model'], 'mid')
        model_state.record_switch(self.root, task['id'], 'luna', 20)
        [line] = [w for w in self.slots.board()['workers'] if w['worker'] == worker]
        self.assertIn(f"active {task['id']} [mid→luna@20]", compact.worker_line(line))
        self.slots.report(worker, task['id'], 'g1', 'negative', 'No gain from the larger tile.')
        [note] = self.slots.feedback.packet()['notifications']
        self.assertEqual(note['model'], 'mid→luna@20')


class ModelViewOff(TupleCase):
    PROJECT = PLAIN

    def test_runs_without_per_task_models_or_handoff_show_nothing_new(self):
        worker, _ = self.dispatch()
        task = self.start(worker, 'g1')
        [line] = [w for w in self.slots.board()['workers'] if w['worker'] == worker]
        self.assertNotIn('model', line['active'])
        self.slots.report(worker, task['id'], 'g1', 'negative', 'Nothing.')
        [note] = self.slots.feedback.packet()['notifications']
        self.assertNotIn('model', note)
        self.assertFalse((self.root / 'control' / 'task-models.json').exists())


if __name__ == '__main__':
    unittest.main()
