# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""The shipped defaults against local servers that check the official OpenAI and Anthropic request formats.

tests/official_api.py stands in for api.openai.com and api.anthropic.com. The run uses the shipped
providers (auth styles, model IDs, prices) with only the base URLs and key files pointed at the
local servers, so these tests check what a real installation sends: headers, paths and bodies of
agent calls and of handoff-judge calls, and the comparison cost recorded from official usage.
"""
import copy
import json
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import helpers
from official_api import AnthropicAPI, OpenAIAPI
from test_gateway import start_gateway

from sol_pi_swarm import audit, doctor
from sol_pi_swarm.config import MODEL_JUDGE
from sol_pi_swarm.gateway import SCALE
from sol_pi_swarm.model_handoff import JUDGE_INSTRUCTIONS, ModelHandoff, judge_effort, judge_request, parse_decision

OPENAI_KEY = 'sk-test-openai'
ANTHROPIC_KEY = 'sk-ant-test'
DECISION = '{"handoff": true, "phase": "cleanup", "reason": "the tests pass"}'
HAIKU = {'provider': 'anthropic', 'id': 'claude-haiku-5-5', 'api': 'anthropic-messages', 'context_window': 200000,
         'max_output_tokens': 64000, 'reasoning': True, 'compat': {'forceAdaptiveThinking': True},
         'thinking_levels': {'off': False, 'minimal': 'low', 'low': 'low', 'medium': 'medium', 'high': 'high', 'xhigh': 'xhigh'},
         'price': {'input': 0.1, 'output': 0.5, 'cache_read': 0.01, 'cache_write': 0.125, 'cache_write_1h': 0.2}}


class OfficialCase(unittest.TestCase):
    PROJECT = {}
    REPLY = 'SWARM_READY'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.openai = OpenAIAPI(OPENAI_KEY, reply=self.REPLY)
        self.addCleanup(self.openai.close)
        self.anthropic = AnthropicAPI(ANTHROPIC_KEY, reply=self.REPLY)
        self.addCleanup(self.anthropic.close)
        (self.base / 'openai.key').write_text(OPENAI_KEY + '\n')
        (self.base / 'anthropic.key').write_text(ANTHROPIC_KEY + '\n')
        # Only where the requests go and which key files hold the keys differ from the shipped defaults.
        providers = {'providers': {'openai': {'base_url': self.openai.url, 'key_file': str(self.base / 'openai.key')},
                                   'anthropic': {'base_url': self.anthropic.url, 'key_file': str(self.base / 'anthropic.key')}}}
        self.root = helpers.make_run(self.base, helpers.swarm_config.merge(providers, self.PROJECT), repo=False, shipped=True)
        self.config = helpers.load_config(self.root)
        self.gateway = start_gateway(self.root, self.config)
        self.addCleanup(lambda: self.gateway.close())   # tests may restart it

    def post(self, operation, body, token, auth='bearer'):
        headers = {'Content-Type': 'application/json'}
        headers.update({'Authorization': 'Bearer ' + token} if auth == 'bearer' else {'x-api-key': token, 'anthropic-version': '2023-06-01'})
        request = urllib.request.Request(f'{self.gateway.url}/{operation}', data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()

    def settled(self):
        with self.gateway.ledger.db() as c:
            return [dict(r) for r in c.execute("SELECT actor, model, operation, status, charged FROM requests ORDER BY created")]


class Defaults(OfficialCase):
    def test_shipped_providers_and_models(self):
        c = self.config
        self.assertEqual((c['providers']['openai']['auth'], c['providers']['anthropic']['auth']), ('bearer', 'x-api-key'))
        self.assertEqual({k: (m['provider'], m['id']) for k, m in c['models'].items()},
                         {'opus': ('anthropic', 'claude-opus-5-5'), 'sol': ('openai', 'gpt-6.1-sol'), 'luna': ('openai', 'gpt-6-luna')})
        self.assertIsNotNone(c['worker']['model_handoff'])


class AgentCalls(OfficialCase):
    """What Pi sends through the gateway reaches each API in its own format and is priced from official usage."""

    def test_streamed_messages_call_with_one_hour_cache(self):
        token = self.gateway.ledger.identity('probe', 'probe')
        body = {'model': 'claude-opus-5-5', 'max_tokens': 32000, 'stream': True,
                'system': [{'type': 'text', 'text': 'You coordinate.', 'cache_control': {'type': 'ephemeral'}}],
                'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'hi', 'cache_control': {'type': 'ephemeral'}}]}],
                'thinking': {'type': 'adaptive', 'display': 'summarized'}, 'output_config': {'effort': 'high'}}
        status, payload = self.post('messages', body, token, auth='x-api-key')
        self.assertEqual(status, 200, payload)
        self.assertIn(b'"type": "message_stop"', payload)
        path, headers, sent = self.anthropic.received[-1]
        self.assertEqual(path, '/v1/messages')
        self.assertEqual(headers['x-api-key'], ANTHROPIC_KEY)
        self.assertNotIn('authorization', headers)
        self.assertEqual(headers['anthropic-version'], '2023-06-01')
        self.assertEqual([b['cache_control'] for b in sent['system']], [{'type': 'ephemeral', 'ttl': '1h'}])
        self.assertEqual(sent['messages'][0]['content'][0]['cache_control'], {'type': 'ephemeral', 'ttl': '1h'})
        self.assertNotIn(token, json.dumps(headers))
        # 20 uncached + 9000 cache reads + 3000 one-hour writes + 400 output at the Opus 5.5 list prices.
        expected = (20 * 4 + 9000 * 0.2 + 3000 * 8 + 400 * 20) / 1e6
        [row] = self.settled()
        self.assertEqual((row['model'], row['operation'], row['status']), ('claude-opus-5-5', 'messages', 'settled'))
        self.assertAlmostEqual(row['charged'] / SCALE, expected, places=9)

    def test_five_minute_ttl_is_priced_at_the_five_minute_rate(self):
        self.gateway.close()
        self.config['gateway']['anthropic_cache_ttl'] = '5m'
        self.gateway = start_gateway(self.root, self.config)
        token = self.gateway.ledger.identity('probe', 'probe')
        body = {'model': 'claude-opus-5-5', 'max_tokens': 100,
                'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'hi', 'cache_control': {'type': 'ephemeral'}}]}]}
        status, payload = self.post('messages', body, token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(self.anthropic.received[-1][2]['messages'][0]['content'][0]['cache_control']['ttl'], '5m')
        [row] = self.settled()
        self.assertAlmostEqual(row['charged'] / SCALE, (20 * 4 + 9000 * 0.2 + 3000 * 5 + 400 * 20) / 1e6, places=9)

    def test_streamed_responses_call(self):
        token = self.gateway.ledger.identity('probe', 'probe')
        status, payload = self.post('responses', {'model': 'gpt-6.1-sol', 'input': 'hi', 'stream': True, 'reasoning': {'effort': 'xhigh'}}, token)
        self.assertEqual(status, 200, payload)
        self.assertIn(b'response.completed', payload)
        path, headers, _ = self.openai.received[-1]
        self.assertEqual(path, '/v1/responses')
        self.assertEqual(headers['authorization'], 'Bearer ' + OPENAI_KEY)
        self.assertNotIn('x-api-key', headers)
        self.assertNotIn('anthropic-version', headers)
        [row] = self.settled()
        self.assertAlmostEqual(row['charged'] / SCALE, (200 * 2 + 1000 * 0.1 + 300 * 10) / 1e6, places=9)

    def test_long_context_responses_use_the_higher_tier(self):
        self.openai.usage = {'input_tokens': 300000, 'input_tokens_details': {'cached_tokens': 200000}, 'output_tokens': 1000}
        token = self.gateway.ledger.identity('probe', 'probe')
        self.post('responses', {'model': 'gpt-6.1-sol', 'input': 'long'}, token)
        [row] = self.settled()
        self.assertAlmostEqual(row['charged'] / SCALE, (100000 * 4 + 200000 * 0.2 + 1000 * 15) / 1e6, places=9)

    def test_provider_rejections_keep_their_status(self):
        (self.base / 'anthropic.key').write_text('sk-ant-wrong\n')
        self.gateway.close()
        self.gateway = start_gateway(self.root, self.config)
        token = self.gateway.ledger.identity('probe', 'probe')
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post('messages', {'model': 'claude-opus-5-5', 'max_tokens': 10, 'messages': [{'role': 'user', 'content': 'x'}]}, token)
        self.assertEqual(caught.exception.code, 401)
        caught.exception.close()
        # A thinking budget is what current Claude models reject; the gateway forwards the 400 unchanged in status.
        (self.base / 'anthropic.key').write_text(ANTHROPIC_KEY + '\n')
        self.gateway.close()
        self.gateway = start_gateway(self.root, self.config)
        token = self.gateway.ledger.identity('probe', 'probe')
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post('messages', {'model': 'claude-opus-5-5', 'max_tokens': 10, 'messages': [{'role': 'user', 'content': 'x'}],
                                   'thinking': {'type': 'enabled', 'budget_tokens': 1024}}, token)
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()


class JudgeCase(OfficialCase):
    REPLY = DECISION

    def judge(self):
        controller = ModelHandoff(SimpleNamespace(root=self.root), self.config, self.gateway)
        self.addCleanup(controller.close)
        invocation = SimpleNamespace(generation='gen1', wid='w00', task='t1')
        return controller.ask_judge(invocation, 'Make the tests pass.', '[1] bash: pytest -> 3 passed', 'calls: 12')


class ResponsesJudge(JudgeCase):
    """The shipped judge (GPT-6-Luna) keeps its Responses request."""

    def test_judge_request_and_accounting(self):
        self.assertEqual(parse_decision(self.judge())['handoff'], True)
        path, headers, body = self.openai.received[-1]
        self.assertEqual(path, '/v1/responses')
        self.assertEqual(headers['authorization'], 'Bearer ' + OPENAI_KEY)
        self.assertEqual((body['model'], body['store'], body['max_output_tokens'], body['reasoning']), ('gpt-6-luna', False, 4000, {'effort': 'high'}))
        self.assertEqual([m['role'] for m in body['input']], ['developer', 'user'])
        self.assertEqual(body['input'][0]['content'], JUDGE_INSTRUCTIONS)
        [row] = self.settled()
        self.assertEqual((row['actor'], row['model'], row['status']), (MODEL_JUDGE, 'gpt-6-luna', 'settled'))


class MessagesJudge(JudgeCase):
    """A Claude judge sends a Messages request: system prompt, adaptive thinking, effort from its thinking levels."""
    PROJECT = {'models': {'haiku': HAIKU}, 'worker': {'model_handoff': {'enabled': True, 'judge': 'haiku', 'judge_thinking': 'medium'}}}

    def test_judge_request_and_accounting(self):
        self.assertEqual(parse_decision(self.judge())['phase'], 'cleanup')
        path, headers, body = self.anthropic.received[-1]
        self.assertEqual(path, '/v1/messages')
        self.assertEqual(headers['x-api-key'], ANTHROPIC_KEY)
        self.assertNotIn('authorization', headers)
        self.assertEqual(body['model'], 'claude-haiku-5-5')
        self.assertEqual(body['system'], JUDGE_INSTRUCTIONS)
        self.assertEqual([m['role'] for m in body['messages']], ['user'])
        self.assertIn('Make the tests pass.', body['messages'][0]['content'])
        self.assertEqual((body['thinking'], body['output_config'], body['max_tokens']), ({'type': 'adaptive'}, {'effort': 'medium'}, 16000))
        self.assertNotIn('temperature', body)
        [row] = self.settled()
        self.assertEqual((row['actor'], row['model'], row['status']), (MODEL_JUDGE, 'claude-haiku-5-5', 'settled'))
        # The reply's thinking block holds JSON-like text too; only the text block is read.
        self.assertEqual(self.judge(), DECISION)

    def test_doctor_checks_the_judge_key_and_probes_the_judge(self):
        result = doctor.probe_judge(self.gateway, self.config)
        self.assertTrue(result['passed'], result)
        self.assertEqual(result['model'], 'claude-haiku-5-5')
        self.assertEqual(self.settled()[-1]['actor'], 'probe')
        self.assertEqual(set(self.gateway.ledger.snapshot()['by_role_usd']), {'preflight'})
        self.assertEqual(set(audit.usage_report(SimpleNamespace(root=self.root))['by_role_and_model']), {'preflight/claude-haiku-5-5'})
        # With every agent on OpenAI, the judge alone needs the Anthropic key.
        config = copy.deepcopy(self.config)
        config['coordinator']['model'] = 'sol'
        self.assertEqual(doctor.used_providers(config), ['anthropic', 'openai'])
        (self.base / 'anthropic.key').unlink()
        self.assertIn(('key for anthropic', False), [(name, ok) for name, ok, _ in doctor.tool_checks(config)])
        # Escalation only: neither `to` nor the judge is called, so neither is checked.
        config['worker']['model_handoff'].update(downgrade=False, upgrade_to='sol')
        self.assertEqual(doctor.used_providers(config), ['openai'])
        self.assertEqual(doctor.used_models(config), {'sol'})

    def test_doctor_reports_an_unusable_judge_reply(self):
        self.anthropic.reply = 'I think so.'
        result = doctor.probe_judge(self.gateway, self.config)
        self.assertFalse(result['passed'])
        self.assertEqual(result['error'], 'reply is not a judge decision')


class JudgeRequestShape(unittest.TestCase):
    def test_effort_follows_the_thinking_levels_and_never_disables_thinking(self):
        self.assertEqual(judge_effort(HAIKU, 'xhigh'), 'xhigh')
        self.assertEqual(judge_effort(HAIKU, 'minimal'), 'low')
        self.assertEqual(judge_effort(HAIKU, 'off'), 'low')
        self.assertEqual(judge_effort({'thinking_levels': {}}, 'max'), 'max')
        operation, body = judge_request(HAIKU, 'off', 'p')
        self.assertEqual((operation, body['thinking']), ('messages', {'type': 'adaptive'}))
        operation, body = judge_request({**HAIKU, 'max_output_tokens': 8000}, 'high', 'p')
        self.assertEqual(body['max_tokens'], 8000)
        # A Responses judge maps its level the same way: "off" is not an OpenAI effort.
        luna = {'api': 'openai-responses', 'id': 'gpt-6-luna', 'thinking_levels': {'xhigh': 'xhigh', 'max': 'max', 'minimal': 'low'}}
        self.assertEqual([judge_request(luna, level, 'p')[1]['reasoning'] for level in ('off', 'minimal', 'high', 'max')],
                         [{'effort': 'low'}, {'effort': 'low'}, {'effort': 'high'}, {'effort': 'max'}])


class DoctorTargets(unittest.TestCase):
    def test_probe_targets_include_the_handoff_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = helpers.resolve(Path(tmp), {'worker': {'model_handoff': {'enabled': True, 'upgrade_to': 'opus'}}, 'models': {'opus': {'api': 'openai-responses'}}})
        targets = {label: (key, thinking) for label, _, key, thinking in doctor.probe_targets(config)}
        self.assertEqual(targets['handoff model'], ('luna', 'xhigh'))
        self.assertNotIn('handoff upgrade model', targets)   # opus is already probed as the coordinator
        with tempfile.TemporaryDirectory() as tmp:
            config = helpers.resolve(Path(tmp), {'models': {'mid': helpers.MID},
                                                 'worker': {'model_handoff': {'enabled': True, 'downgrade': False, 'upgrade_to': 'mid'}}})
        targets = {label: (key, thinking) for label, _, key, thinking in doctor.probe_targets(config)}
        self.assertEqual(targets['handoff upgrade model'], ('mid', 'xhigh'))
        self.assertNotIn('handoff model', targets)   # escalation only: `to` is never called
        self.assertNotIn('luna', doctor.used_models(config))
        self.assertIn('mid', doctor.used_models(config))      # the escalation model is still key-checked
        # A model the coordinator reaches through Codex is still probed through Pi.
        config['coordinator'].update(runtime='codex', model='mid')
        self.assertIn('handoff upgrade model', {t[0] for t in doctor.probe_targets(config)})
        with tempfile.TemporaryDirectory() as tmp:
            config = helpers.resolve(Path(tmp))
        self.assertNotIn('handoff model', {t[0] for t in doctor.probe_targets(config)})

    def test_the_judge_follows_the_handoff_target_unless_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = helpers.resolve(Path(tmp), {'models': {'mid': helpers.MID}, 'worker': {'model_handoff': {'enabled': True, 'to': 'mid'}}})
            self.assertEqual(config['worker']['model_handoff']['judge'], 'mid')
            config = helpers.resolve(Path(tmp), {'worker': {'model_handoff': {'enabled': True}}}, shipped=True)
            self.assertEqual(config['worker']['model_handoff']['judge'], 'luna')


if __name__ == '__main__':
    unittest.main()
