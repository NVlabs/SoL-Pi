# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""config.layered / config.resolve: layering, validation and feature gating of the run configuration."""
import json
import tempfile
import unittest
from pathlib import Path

import helpers
from sol_pi_swarm import config as swarm_config
from sol_pi_swarm.util import parse_duration


class ConfigCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / 'project'
        self.project.mkdir()

    def resolve(self, project_cfg=None, overrides=None):
        return helpers.resolve(self.project, project_cfg, overrides)

    def rejects(self, project_cfg, pattern):
        with self.assertRaisesRegex(ValueError, pattern):
            self.resolve(project_cfg)


class Defaults(ConfigCase):
    def test_defaults_describe_a_swarm_without_scorer(self):
        c = self.resolve()
        self.assertEqual((c['coordinator']['runtime'], c['coordinator']['model'], c['coordinator']['thinking']), ('pi', 'opus', 'high'))
        self.assertEqual((c['worker']['model'], c['worker']['thinking'], c['reducer']['model']), ('sol', 'xhigh', 'sol'))
        self.assertEqual(c['team'], {'mode': 'swarm', 'max_workers': 20, 'max_concurrent': 20, 'shared_line_limit': 4, 'task_models': [],
                                     'task_models_session': 'separate', 'task_model_fields': ['context', 'tools', 'model'],
                                 'knowledge_scope': 'team', 'push_updates': True, 'shared_evidence': 'team',
                                 'worker_notes': True})
        self.assertEqual(c['duration_seconds'], 7200)
        self.assertIsNone(c['evaluation'])
        self.assertIsNone(c['task']['check'])
        self.assertEqual(c['isolation']['mode'], 'none')
        self.assertEqual(c['gateway']['anthropic_cache_ttl'], '1h')
        self.assertEqual(c['features'], {'codex_coordinator': False, 'task_models': False, 'single_mode': False})
        self.assertEqual(c['project'], str(self.project.resolve()))
        self.assertEqual(c['id'], 'test-run')
        self.assertIn('test-run', c['label'])
        # run.json is plain JSON.
        self.assertEqual(json.loads(json.dumps(c)), c)

    def test_models_keep_their_key_and_provider_is_normalized(self):
        c = self.resolve({'providers': {'openai': {'base_url': 'https://example.invalid/v1/'}}})
        self.assertEqual(c['models']['opus']['key'], 'opus')
        self.assertEqual(c['providers']['openai']['base_url'], 'https://example.invalid/v1')
        self.assertTrue(Path(c['providers']['openai']['key_file']).is_absolute())

    def test_shipped_defaults_call_the_official_apis_with_the_published_handoff(self):
        c = helpers.resolve(self.project, shipped=True)
        self.assertEqual(c['providers']['openai']['base_url'], 'https://api.openai.com/v1')
        self.assertEqual(c['providers']['openai']['auth'], 'bearer')
        self.assertEqual(c['providers']['anthropic']['base_url'], 'https://api.anthropic.com/v1')
        self.assertEqual(c['providers']['anthropic']['auth'], 'x-api-key')
        self.assertTrue(c['providers']['anthropic']['key_file'].endswith('/.config/sol-pi-swarm/anthropic.key'))
        models = {k: (m['provider'], m['id'], m['api']) for k, m in c['models'].items()}
        self.assertEqual(models, {'opus': ('anthropic', 'claude-opus-5-5', 'anthropic-messages'),
                                  'sol': ('openai', 'gpt-6.1-sol', 'openai-responses'),
                                  'luna': ('openai', 'gpt-6-luna', 'openai-responses')})
        self.assertEqual(c['worker']['model_handoff'], {'to': 'luna', 'thinking': 'xhigh', 'judge': 'luna', 'judge_thinking': 'high',
                                                        'min_calls': 10, 'every_calls': 10, 'downgrade': True, 'upgrade_to': None,
                                                        'upgrade_thinking': 'xhigh'})
        # A worker on the handoff target needs handoff turned off, and the error says how.
        with self.assertRaisesRegex(ValueError, 'enabled = false'):
            helpers.resolve(self.project, {'worker': {'model': 'luna'}}, shipped=True)

    def test_layers_later_wins_and_lists_are_replaced(self):
        project = {'worker': {'model': 'luna'}, 'task': {'skills': []}, 'isolation': {'readonly_paths': ['/a', '/b']}}
        overrides = {'worker': {'thinking': 'max'}, 'isolation': {'readonly_paths': ['/c']}}
        c = self.resolve(project, overrides)
        self.assertEqual((c['worker']['model'], c['worker']['thinking']), ('luna', 'max'))
        self.assertEqual(c['isolation']['readonly_paths'], ['/c'])
        merged = swarm_config.merge({'a': {'x': 1, 'y': [1, 2]}}, {'a': {'y': [3]}})
        self.assertEqual(merged, {'a': {'x': 1, 'y': [3]}})

    def test_user_config_is_a_layer_between_defaults_and_project(self):
        user = Path(self.tmp.name) / 'user.toml'
        user.write_text('[worker]\nmodel = "luna"\nthinking = "max"\n\n[worker.model_handoff]\nenabled = false\n')
        data = swarm_config.layered({'worker': {'thinking': 'xhigh'}}, None, user_config=user)
        c = swarm_config.resolve(data, self.project, 'TASK.md', 'r')
        self.assertEqual((c['worker']['model'], c['worker']['thinking']), ('luna', 'xhigh'))
        # A missing user config is simply skipped.
        self.assertEqual(self.resolve()['worker']['model'], 'sol')

    def test_model_helpers(self):
        c = self.resolve()
        self.assertEqual(swarm_config.models_for(c, 'main'), {c['models']['opus']['id']})
        self.assertEqual(swarm_config.models_for(c, 'w00'), {c['models']['sol']['id']})
        self.assertEqual(swarm_config.model_by_id(c, c['models']['luna']['id'])['key'], 'luna')
        self.assertIsNone(swarm_config.model_by_id(c, 'unknown/model'))
        self.assertFalse(swarm_config.scored(c))
        self.assertTrue(swarm_config.scored(self.resolve({'evaluation': {'command': 'true'}})))


class Durations(ConfigCase):
    def test_parse_duration(self):
        for text, seconds in (('2h', 7200), ('90m', 5400), ('45s', 45), ('1h30m', 5400), (600, 600), ('120', 120), (' 2H ', 7200)):
            self.assertEqual(parse_duration(text), seconds, text)
        for bad in (0, -5, '0m', 'abc', '1x', 'h', True, '1.5h'):
            with self.assertRaises(ValueError, msg=repr(bad)):
                parse_duration(bad)

    def test_time_limit_check_and_evaluation_durations(self):
        c = self.resolve({'task': {'time_limit': '90m', 'check': 'make test', 'check_timeout': '2m'},
                          'evaluation': {'command': './score.sh', 'direction': 'minimize', 'timeout': '30s', 'parallel': 2}})
        self.assertEqual(c['duration_seconds'], 5400)
        self.assertEqual(c['task']['check'], {'command': 'make test', 'timeout': 120})
        self.assertEqual(c['evaluation'], {'command': './score.sh', 'direction': 'minimize', 'timeout': 30, 'parallel': 2})
        self.rejects({'task': {'time_limit': 'soon'}}, 'duration')
        self.rejects({'task': {'time_limit': 0}}, 'positive')

    def test_evaluation_validation(self):
        self.assertIsNone(self.resolve({'evaluation': {'direction': 'maximize'}})['evaluation'])   # no command, no scorer
        self.assertEqual(self.resolve({'evaluation': {'command': 'x'}})['evaluation']['direction'], 'maximize')
        self.rejects({'evaluation': {'command': 'x', 'direction': 'up'}}, 'direction')
        self.rejects({'evaluation': {'command': 'x', 'parallel': 0}}, 'parallel')
        self.rejects({'evaluation': {'command': 'x', 'parallel': True}}, 'parallel')


class FeatureGates(ConfigCase):
    def test_codex_coordinator_needs_the_feature_and_a_responses_model(self):
        self.rejects({'coordinator': {'runtime': 'codex'}}, 'features.codex_coordinator')
        self.rejects({'coordinator': {'runtime': 'codex'}, 'features': {'codex_coordinator': True}}, 'openai-responses')
        c = self.resolve({'coordinator': {'runtime': 'codex', 'model': 'sol'}, 'features': {'codex_coordinator': True}})
        self.assertEqual(c['coordinator']['runtime'], 'codex')
        self.rejects({'coordinator': {'runtime': 'claude'}}, 'pi or codex')

    def test_single_mode_needs_the_feature_and_pi(self):
        self.rejects({'team': {'mode': 'single'}}, 'features.single_mode')
        c = self.resolve({'team': {'mode': 'single'}, 'features': {'single_mode': True}})
        self.assertEqual((c['team']['mode'], c['team']['max_workers'], c['team']['max_concurrent']), ('single', 0, 0))
        self.assertEqual(swarm_config.models_for(c, 'main'), {c['models']['opus']['id'], c['models']['sol']['id']})
        self.rejects({'team': {'mode': 'single'}, 'features': {'single_mode': True, 'codex_coordinator': True},
                      'coordinator': {'runtime': 'codex', 'model': 'sol'}}, 'Single mode runs the Pi runtime')
        self.rejects({'team': {'mode': 'pair'}}, 'swarm or single')

    def test_task_models_need_the_feature_and_known_models(self):
        self.rejects({'team': {'task_models': ['opus']}}, 'features.task_models')
        c = self.resolve({'team': {'task_models': ['opus']}, 'features': {'task_models': True}})
        self.assertEqual(c['team']['task_models'], ['sol', 'opus'])               # the worker model comes first
        self.assertEqual(swarm_config.models_for(c, 'w01'), {c['models']['sol']['id'], c['models']['opus']['id']})
        c = self.resolve({'team': {'task_models': ['luna', 'sol']}, 'features': {'task_models': True}})
        self.assertEqual(c['team']['task_models'], ['luna', 'sol'])
        self.rejects({'team': {'task_models': ['gpt-x']}, 'features': {'task_models': True}}, "'gpt-x' is not defined")
        # An empty list needs no feature.
        self.assertEqual(self.resolve({'team': {'task_models': []}})['team']['task_models'], [])


class Validation(ConfigCase):
    def test_unknown_model_keys(self):
        self.rejects({'coordinator': {'model': 'nope'}}, r"coordinator.model 'nope' is not defined")
        self.rejects({'worker': {'model': 'nope'}}, r"worker.model 'nope' is not defined")
        self.rejects({'reducer': {'model': 'nope'}}, r"reducer.model 'nope' is not defined")
        self.rejects({'worker': {'thinking': 'ultra'}}, 'worker.thinking')
        self.rejects({'worker': {'runtime': 'codex'}}, 'worker.runtime must be pi')

    def test_team_limits(self):
        self.rejects({'team': {'max_workers': 0}}, 'max_workers')
        self.rejects({'team': {'max_workers': 1001}}, 'max_workers')
        self.rejects({'team': {'max_workers': '4', 'max_concurrent': '4'}}, 'max_workers')
        self.rejects({'team': {'max_concurrent': 0}}, 'max_concurrent')
        self.rejects({'team': {'shared_line_limit': 0}}, 'shared_line_limit')
        self.rejects({'team': {'shared_evidence': 'none'}}, 'shared_evidence')
        self.rejects({'team': {'worker_notes': 'no'}}, 'worker_notes')
        self.assertEqual(self.resolve({'team': {'shared_evidence': 'own'}})['team']['shared_evidence'], 'own')
        # Concurrency above the worker capacity is clamped to it.
        c = self.resolve({'team': {'max_workers': 3, 'max_concurrent': 8}})
        self.assertEqual((c['team']['max_workers'], c['team']['max_concurrent']), (3, 3))
        c = self.resolve({'team': {'max_workers': 6}})
        self.assertEqual(c['team']['max_concurrent'], 6)

    # Regression: max_concurrent follows max_workers unless set explicitly.
    def test_max_concurrent_follows_max_workers_unless_set(self):
        c = self.resolve({'team': {'max_workers': 40}})
        self.assertEqual(c['team']['max_concurrent'], 40)

    # Regression: a non-integer max_concurrent is a ValueError, checked before min().
    def test_non_integer_max_concurrent_is_a_configuration_error(self):
        with self.assertRaisesRegex(ValueError, 'max_concurrent'):
            self.resolve({'team': {'max_concurrent': '8'}})

    def test_model_entries(self):
        def model(**change):
            entry = {'provider': 'openai', 'id': 'x/y', 'api': 'openai-responses', 'context_window': 1000, 'max_output_tokens': 100}
            entry.update(change)
            return {'models': {'extra': {k: v for k, v in entry.items() if v is not None}}}
        self.assertEqual(self.resolve(model())['models']['extra']['id'], 'x/y')
        self.rejects(model(id=None), 'models.extra needs id')
        self.rejects(model(provider='elsewhere'), 'unknown provider')
        self.rejects(model(api='chat-completions'), 'api must be one of')
        self.rejects(model(context_window=0), 'context_window')
        self.rejects(model(max_output_tokens=1.5), 'max_output_tokens')
        self.rejects(model(thinking_levels={'turbo': 'high'}), 'thinking_levels')
        self.rejects(model(price={'input': -1, 'output': 1}), 'price.input')
        self.rejects(model(price={'input': 1, 'output': True}), 'price.output')
        self.rejects(model(price_tiers=[{'input': 2}]), 'input_tokens_above')
        self.rejects({'models': {'Bad Key': {}}}, 'Model key')

    def test_providers_and_sections(self):
        self.rejects({'providers': {'Bad': {'base_url': 'u', 'key_file': 'k'}}}, 'Provider name')
        self.rejects({'providers': {'other': {'base_url': 'u'}}}, 'needs base_url and key_file')
        self.rejects({'providers': {'other': {'base_url': 'u', 'key_file': 'k', 'auth': 'basic'}}}, 'bearer or x-api-key')
        c = self.resolve({'providers': {'anthropic': {'base_url': 'https://api.example/v1', 'key_file': '~/k', 'auth': 'x-api-key'}}})
        self.assertEqual(c['providers']['anthropic']['auth'], 'x-api-key')
        self.rejects({'isolation': {'mode': 'docker'}}, 'isolation.mode')
        self.rejects({'gateway': {'anthropic_cache_ttl': '1d'}}, 'anthropic_cache_ttl')
        self.rejects({'dashboard': {'port': 70000}}, 'dashboard.port')
        self.assertEqual(self.resolve({'gateway': {'anthropic_cache_ttl': '5m'}})['gateway']['anthropic_cache_ttl'], '5m')


if __name__ == '__main__':
    unittest.main()
