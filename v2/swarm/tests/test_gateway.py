# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Model gateway: per-invocation admission, usage-only accounting with configured prices, provider
routing (Bearer vs x-api-key), Anthropic cache TTL, upstream retries and error metadata.

Upstreams are local fake HTTP servers on 127.0.0.1; no real model or network is used.
"""
import copy
import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import helpers
from sol_pi_swarm.gateway import (SCALE, AdmissionError, Gateway, Ledger, admission_status, anthropic_usage, apply_cache_ttl,
                                 charge, cost_of, error_metadata, open_upstream, price_for, read_keys, request_shape,
                                 upstream_request)

KEY = 'fake-test-credential'
ANTHROPIC_KEY = 'fake-anthropic-credential'


class Upstream:
    """A fake provider. `respond(path, headers, body)` returns (status, headers, chunks)."""

    def __init__(self, respond):
        self.received = []
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                upstream.received.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                status, headers, chunks = respond(self.path, self.headers, body)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                for chunk in chunks:
                    self.wfile.write(chunk)
                    self.wfile.flush()

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/v1'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def start_gateway(root, config):
    """Start a real Gateway; its servers poll for shutdown every 50 ms instead of 500 ms to keep tests fast."""
    gateway = Gateway(root, config)
    gateway.thread = threading.Thread(target=gateway.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    gateway.unix_thread = threading.Thread(target=gateway.unix_server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    gateway.start()
    return gateway


def sse(*events):
    return [b'data: ' + json.dumps(e).encode() + b'\n\n' for e in events]


class LedgerCase(unittest.TestCase):
    PROJECT = {'team': {'max_workers': 3}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = helpers.make_run(self.base, self.PROJECT, repo=False)
        self.config = helpers.load_config(self.root)
        self.clock = [time.time()]
        self.ledger = Ledger(self.root, self.config, clock=lambda: self.clock[0])
        self.token = self.ledger.identity('main', 'g')
        self.opus = self.config['models']['opus']['id']
        self.sol = self.config['models']['sol']['id']

    def body(self, model=None, **extra):
        return {'model': model or self.opus, 'input': 'short text', 'stream': False, **extra}

    def requests(self):
        return self.ledger.snapshot()['requests']


class Admission(LedgerCase):
    def test_admit_records_identity_and_settles_once(self):
        request = self.ledger.admit(self.token, self.body(), 'responses')
        usage = {'input_tokens': 100, 'output_tokens': 50, 'output_tokens_details': {'reasoning_tokens': 30}, 'input_tokens_details': {'cached_tokens': 90}}
        self.ledger.settle(request, usage)
        self.ledger.settle(request, {'input_tokens': 0, 'output_tokens': 0})
        # 10 uncached x $4 + 90 cached x $0.2 + 50 output x $20 per million; reasoning is part of output, not added again.
        self.assertAlmostEqual(self.ledger.snapshot()['settled_usd'], (10 * 4 + 90 * 0.2 + 50 * 20) / 1e6)
        self.assertEqual(self.requests(), {'settled': 1})
        self.assertEqual(self.ledger.snapshot()['by_role_usd'], {'coordinator': (10 * 4 + 90 * 0.2 + 50 * 20) / 1e6})
        with self.ledger.db() as c:
            row = c.execute('SELECT actor,generation,task,model,operation,usage,request_bytes FROM requests').fetchone()
        self.assertEqual(tuple(row[:5]), ('main', 'g', None, self.opus, 'responses'))
        self.assertEqual(json.loads(row[5]), usage)
        self.assertGreater(row[6], 0)

    def test_concurrent_admissions_are_all_recorded(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(lambda _: self.ledger.admit(self.token, self.body(), 'responses'), range(16)))
        self.assertEqual(len(set(ids)), 16)
        self.assertEqual(self.requests(), {'pending_usage': 16})
        self.assertEqual(self.ledger.snapshot()['usage_incomplete_requests'], 16)

    def test_missing_usage_keeps_the_request_pending_across_restart(self):
        request = self.ledger.admit(self.token, self.body(), 'responses')
        self.ledger.settle(request, None)
        self.ledger.settle(request, 'garbage')
        reopened = Ledger(self.root, self.config, clock=lambda: self.clock[0])
        self.assertEqual(reopened.snapshot()['requests'], {'pending_usage': 1})
        self.assertEqual(reopened.snapshot()['usage_incomplete_requests'], 1)
        reopened.settle(request, {'input_tokens': 10, 'output_tokens': 1})
        self.assertEqual(reopened.snapshot()['requests'], {'settled': 1})

    # Regression: incomplete usage for a priced model stays pending, never $0.
    def test_partial_usage_is_not_settled_as_free(self):
        request = self.ledger.admit(self.token, self.body(), 'responses')
        for usage in ({}, {'input_tokens': 2}, {'input_tokens': False, 'output_tokens': 0}):
            self.ledger.settle(request, usage)
        self.assertEqual(self.requests(), {'pending_usage': 1})
        self.assertEqual(self.ledger.snapshot()['usage_incomplete_requests'], 1)

    def test_model_without_price_is_settled_unpriced(self):
        project = {'team': {'max_workers': 3}, 'models': {'local': {'provider': 'openai', 'id': 'local/model', 'api': 'openai-responses',
                                                                     'context_window': 1000, 'max_output_tokens': 100}},
                   'coordinator': {'model': 'local'}}
        root = helpers.make_run(self.base / 'unpriced', project, repo=False)
        ledger = Ledger(root, helpers.load_config(root))
        token = ledger.identity('main', 'g')
        request = ledger.admit(token, {'model': 'local/model'}, 'responses')
        ledger.settle(request, {'input_tokens': 10, 'output_tokens': 1})
        self.assertEqual(ledger.snapshot()['requests'], {'settled_unpriced': 1})
        self.assertEqual(ledger.snapshot()['settled_usd'], 0)

    def test_expired_revoked_or_unknown_rejects_before_recording(self):
        cases = []
        self.clock[0] = json.loads((self.root / 'state.json').read_text())['deadline_epoch'] + 1
        with self.assertRaises(AdmissionError) as error:
            self.ledger.admit(self.token, self.body(), 'responses')
        cases.append(error.exception.code)
        self.clock[0] = time.time()
        with self.assertRaises(AdmissionError) as error:
            self.ledger.admit(self.token, self.body('unknown/model'), 'responses')
        cases.append(error.exception.code)
        with self.assertRaises(AdmissionError) as error:
            self.ledger.admit(self.token, self.body(self.sol), 'responses')       # a worker model, not the coordinator's
        cases.append(error.exception.code)
        self.ledger.revoke(self.token)
        with self.assertRaises(AdmissionError) as error:
            self.ledger.admit(self.token, self.body(), 'responses')
        cases.append(error.exception.code)
        self.assertEqual(cases, ['gateway_run_inactive', 'gateway_model_unauthorized', 'gateway_model_unauthorized', 'gateway_identity_expired'])
        self.assertEqual(self.requests(), {})

    def test_inactive_run_rejects(self):
        token = self.ledger.identity('main', 'h')
        helpers.write_state(self.root, status='complete')
        with self.assertRaises(AdmissionError) as error:
            self.ledger.admit(token, self.body(), 'responses')
        self.assertEqual(error.exception.code, 'gateway_run_inactive')
        # A probe identity (setup checks) is not tied to the run's liveness and may call every role's models.
        probe = self.ledger.identity('probe', 'p')
        self.ledger.admit(probe, self.body(), 'responses')
        self.ledger.admit(probe, self.body(self.sol), 'responses')
        with self.assertRaises(AdmissionError):
            self.ledger.admit(probe, self.body('unknown/model'), 'responses')

    def test_local_rejection_is_recorded_and_cleared_by_a_later_success(self):
        status, code = self.ledger.reject(self.token, AdmissionError('gateway_run_inactive', 'stopped'))
        self.assertEqual((status, code), (403, 'gateway_run_inactive'))
        self.assertEqual(self.ledger.unresolved_rejection('main'), code)
        self.assertEqual(self.requests(), {})
        self.assertEqual(self.ledger.snapshot()['admission_rejections'], {code: 1})
        self.clock[0] += 1
        request = self.ledger.admit(self.token, self.body(), 'responses')
        self.ledger.settle(request, {'input_tokens': 10, 'output_tokens': 1})
        self.assertIsNone(self.ledger.unresolved_rejection('main'))
        self.assertIsNone(self.ledger.unresolved_rejection('w00'))
        self.assertEqual(admission_status(PermissionError('expired')), (403, 'gateway_authorization_rejected'))
        self.assertEqual(admission_status(ValueError('bad')), (400, 'gateway_invalid_request'))
        self.assertEqual(admission_status(RuntimeError('x')), (500, 'gateway_internal_error'))
        # An unknown token is rejected without a row.
        self.assertEqual(self.ledger.reject('nope', ValueError('x')), (400, 'gateway_invalid_request'))
        self.assertEqual(self.ledger.snapshot()['admission_rejections'], {code: 1})

    def test_provider_error_categories(self):
        for status in (429, 503, 400):
            self.ledger.provider_error('r', status)
        self.assertEqual(self.ledger.snapshot()['provider_errors'],
                         {'provider_rate_limit': 1, 'provider_server_error': 1, 'provider_request_rejected': 1})

    def test_worker_call_records_task_and_reducer_and_stops_after_cancel(self):
        slots = helpers.make_slots(self.root)
        worker = slots.team.operate('main', 'create_worker', 'create')['worker']
        task = slots.assign('main', worker, 'Question', seconds=30)
        slots.start(worker, 'g', time.time() + 600)
        token = self.ledger.identity(worker, 'g', task['id'])
        rid = self.ledger.admit(token, self.body(self.sol), 'responses')
        with self.ledger.db() as c:
            r = c.execute('SELECT * FROM requests WHERE id=?', (rid,)).fetchone()
        self.assertEqual((r['task'], r['actor'], r['generation']), (task['id'], worker, 'g'))
        with self.assertRaises(AdmissionError):
            self.ledger.admit(token, self.body(), 'responses')                    # the coordinator's model
        # A stale generation of the same worker is not admitted.
        stale = self.ledger.identity(worker, 'old', task['id'])
        with self.assertRaises(AdmissionError):
            self.ledger.admit(stale, self.body(self.sol), 'responses')
        slots.cancel('main', task['id'], 'Changed direction')
        with self.assertRaises(PermissionError) as rejected:
            self.ledger.admit(token, self.body(self.sol), 'responses')
        self.assertEqual(self.ledger.reject(token, rejected.exception), (403, 'gateway_invocation_inactive'))
        self.assertEqual(self.ledger.snapshot()['provider_errors'], {})
        self.assertEqual(self.ledger.snapshot()['admission_rejections'], {'gateway_invocation_inactive': 1})
        self.assertEqual(self.ledger.snapshot()['by_role_usd'], {'workers': 0.0})

    def test_draining_worker_may_finish_but_stopping_worker_may_not(self):
        slots = helpers.make_slots(self.root)
        team = slots.team
        a = team.operate('main', 'create_worker', 'a')['worker']
        b = team.operate('main', 'create_worker', 'b')['worker']
        tokens = {}
        for w in (a, b):
            task = slots.assign('main', w, 'Question', seconds=30)
            slots.start(w, 'g' + w, time.time() + 600)
            tokens[w] = self.ledger.identity(w, 'g' + w, task['id'])
        team.operate('main', 'handoff', 'h', worker=a, reason='wrap up')
        team.operate('main', 'stop', 's', worker=b, reason='stop now')
        self.ledger.admit(tokens[a], self.body(self.sol), 'responses')
        with self.assertRaises(AdmissionError):
            self.ledger.admit(tokens[b], self.body(self.sol), 'responses')

    def test_invalidate_identities(self):
        self.ledger.invalidate_identities()
        with self.assertRaises(AdmissionError):
            self.ledger.admit(self.token, self.body(), 'responses')


class Prices(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.config = helpers.resolve(Path(tmp))
        self.models = self.config['models']

    def test_charge_rounds_up_to_whole_nanodollars(self):
        self.assertEqual(charge(1, 0.0000001), 1)
        self.assertEqual(charge(1_000_000, 2), 2 * SCALE)
        self.assertEqual(charge(0, 5), 0)

    def test_price_tiers(self):
        sol = self.models['sol']
        self.assertEqual(price_for(sol, 272000)['input'], 2)                     # at the threshold: base price
        self.assertEqual(price_for(sol, 272001), {'input': 4, 'output': 15, 'cache_read': 0.2, 'cache_write': 5})
        tiers = {'price': {'input': 1, 'output': 2}, 'price_tiers': [{'input_tokens_above': 2000, 'input': 3}, {'input_tokens_above': 1000, 'input': 2}]}
        self.assertEqual([price_for(tiers, n)['input'] for n in (1000, 1001, 2001)], [1, 2, 3])
        self.assertEqual(price_for(tiers, 5000)['output'], 2)                     # tiers override only what they name
        self.assertEqual(price_for({}, 10), {})

    def test_cost_with_price_tiers(self):
        sol = self.models['sol']
        small = {'input_tokens': 1000, 'output_tokens': 100}
        self.assertEqual(cost_of(sol, small), charge(1000, 2) + charge(100, 10))
        large = {'input_tokens': 300000, 'output_tokens': 1000, 'input_tokens_details': {'cached_tokens': 200000}}
        self.assertEqual(cost_of(sol, large), charge(100000, 4) + charge(200000, 0.2) + charge(1000, 15))
        self.assertAlmostEqual(cost_of(sol, large) / SCALE, 0.455)

    def test_cost_with_one_hour_cache_writes(self):
        opus = self.models['opus']
        usage = {'input_tokens': 1000, 'output_tokens': 10,
                 'input_tokens_details': {'cached_tokens': 100, 'cache_write_tokens': 600, 'cache_write_1h_tokens': 400}}
        expected = charge(300, 4) + charge(100, 0.2) + charge(200, 5) + charge(400, 8) + charge(10, 20)
        self.assertEqual(cost_of(opus, usage), expected)
        self.assertEqual(expected, 5_620_000)
        # Without a 1-hour price the ordinary cache-write price applies.
        luna = self.models['luna']
        self.assertEqual(cost_of(luna, usage), charge(300, 0.1) + charge(100, 0.01) + charge(600, 0.125) + charge(10, 0.5))
        # Without cache prices, cached and written tokens cost the input price.
        plain = {'price': {'input': 1, 'output': 2}}
        self.assertEqual(cost_of(plain, usage), charge(1000, 1) + charge(10, 2))

    def test_incomplete_usage_or_price_has_no_cost(self):
        opus = self.models['opus']
        for usage in (None, {}, {'input_tokens': 5}, {'input_tokens': -1, 'output_tokens': 1}, {'input_tokens': True, 'output_tokens': 1},
                      {'input_tokens': 10, 'output_tokens': 1, 'input_tokens_details': {'cached_tokens': 8, 'cache_write_tokens': 5}},
                      {'input_tokens': 10, 'output_tokens': 1, 'input_tokens_details': {'cache_write_tokens': 2, 'cache_write_1h_tokens': 3}},
                      {'input_tokens': 10, 'output_tokens': 1, 'input_tokens_details': {'cached_tokens': 1.5}}):
            self.assertIsNone(cost_of(opus, usage), usage)
        self.assertIsNone(cost_of(None, {'input_tokens': 1, 'output_tokens': 1}))
        self.assertIsNone(cost_of({'id': 'x'}, {'input_tokens': 1, 'output_tokens': 1}))

    def test_anthropic_usage_in_responses_shape(self):
        usage = {'input_tokens': 10, 'output_tokens': 5, 'cache_read_input_tokens': 100, 'cache_creation_input_tokens': 50,
                 'cache_creation': {'ephemeral_1h_input_tokens': 50, 'ephemeral_5m_input_tokens': 0}}
        converted = anthropic_usage(usage)
        self.assertEqual(converted['input_tokens'], 160)
        self.assertEqual(converted['output_tokens'], 5)
        self.assertEqual(converted['input_tokens_details'], {'cached_tokens': 100, 'cache_write_tokens': 50, 'cache_write_1h_tokens': 50})
        self.assertEqual(converted['anthropic_usage'], usage)
        self.assertEqual(anthropic_usage({'input_tokens': 1, 'output_tokens': 2})['input_tokens_details']['cache_write_1h_tokens'], 0)
        for bad in (None, {}, {'input_tokens': 1}, {'input_tokens': 1, 'output_tokens': -2}):
            self.assertIsNone(anthropic_usage(bad), bad)


class Routing(unittest.TestCase):
    def config(self):
        with tempfile.TemporaryDirectory() as tmp:
            return helpers.resolve(Path(tmp), {'providers': {'anthropic': {'base_url': 'https://anthropic.example/v1', 'key_file': '/k', 'auth': 'x-api-key'}},
                                               'models': {'opus': {'provider': 'anthropic'}}})

    def test_bearer_provider(self):
        config = self.config()
        keys = {'openai': KEY, 'anthropic': ANTHROPIC_KEY}
        req = upstream_request(config, keys, config['models']['sol'], 'responses', {'model': 'm', 'stream': True})
        self.assertEqual(req.full_url, 'https://api.openai.com/v1/responses')
        self.assertEqual(req.get_header('Authorization'), 'Bearer ' + KEY)
        self.assertIsNone(req.get_header('X-api-key'))
        self.assertIsNone(req.get_header('Anthropic-version'))
        self.assertEqual(req.get_header('Accept'), 'text/event-stream')
        self.assertEqual(json.loads(req.data), {'model': 'm', 'stream': True})
        compact = upstream_request(config, keys, config['models']['sol'], 'responses/compact', {'model': 'm'})
        self.assertEqual(compact.full_url, 'https://api.openai.com/v1/responses/compact')
        self.assertEqual(compact.get_header('Accept'), 'application/json')

    def test_x_api_key_provider_with_messages(self):
        config = self.config()
        keys = {'openai': KEY, 'anthropic': ANTHROPIC_KEY}
        req = upstream_request(config, keys, config['models']['opus'], 'messages', {'model': 'm'}, beta='context-1m')
        self.assertEqual(req.full_url, 'https://anthropic.example/v1/messages')
        self.assertEqual(req.get_header('X-api-key'), ANTHROPIC_KEY)
        self.assertIsNone(req.get_header('Authorization'))
        self.assertEqual(req.get_header('Anthropic-version'), '2023-06-01')
        self.assertEqual(req.get_header('Anthropic-beta'), 'context-1m')
        no_beta = upstream_request(config, keys, config['models']['opus'], 'messages', {'model': 'm'})
        self.assertIsNone(no_beta.get_header('Anthropic-beta'))

    def test_messages_through_a_bearer_provider_still_send_the_api_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = helpers.resolve(Path(tmp), {'providers': {'anthropic': {'auth': 'bearer'}}})
        req = upstream_request(config, {'anthropic': KEY}, config['models']['opus'], 'messages', {'model': 'm'})
        self.assertEqual(req.get_header('Authorization'), 'Bearer ' + KEY)
        self.assertEqual(req.get_header('Anthropic-version'), '2023-06-01')

    def test_read_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = Path(tmp) / 'good.key', Path(tmp) / 'bad.key'
            good.write_text('  secret-value\n')
            bad.write_text('one\ntwo\n')
            config = {'providers': {'a': {'key_file': str(good)}, 'b': {'key_file': str(Path(tmp) / 'missing')}}}
            self.assertEqual(read_keys(config), {'a': 'secret-value'})
            config['providers']['c'] = {'key_file': str(bad)}
            with self.assertRaisesRegex(ValueError, 'exactly one line'):
                read_keys(config)


class CacheTTL(unittest.TestCase):
    def test_all_prefix_locations_without_prompt_changes(self):
        def block(text):
            return {'type': 'text', 'text': text, 'cache_control': {'type': 'ephemeral'}}
        b = {'thinking': {'type': 'adaptive'}, 'output_config': {'effort': 'high'},
             'tools': [{'name': 'x', 'input_schema': {}, 'cache_control': {'type': 'ephemeral'}}],
             'system': [block('system')], 'messages': [{'role': 'user', 'content': [block('history')]}]}
        old = copy.deepcopy(b)
        apply_cache_ttl(b)
        for v in [b['tools'][0], b['system'][0], b['messages'][0]['content'][0]]:
            self.assertEqual(v['cache_control']['ttl'], '1h')
            v['cache_control'].pop('ttl')
        self.assertEqual(b, old)

    def test_no_new_breakpoints_or_tool_schema_mutation(self):
        b = {'messages': [{'role': 'user', 'content': 'plain'}], 'system': 'plain system',
             'tools': [{'name': 't', 'input_schema': {'properties': {'cache_control': {'type': 'string'}}}}]}
        old = copy.deepcopy(b)
        apply_cache_ttl(b)
        self.assertEqual(b, old)

    def test_top_level_idempotence_and_five_minutes(self):
        b = {'cache_control': {'type': 'ephemeral', 'ttl': '5m'}, 'messages': []}
        apply_cache_ttl(b)
        self.assertEqual(b['cache_control']['ttl'], '1h')
        self.assertEqual(apply_cache_ttl(copy.deepcopy(b)), b)
        self.assertEqual(apply_cache_ttl(b, '5m')['cache_control']['ttl'], '5m')
        with self.assertRaisesRegex(ValueError, 'TTL'):
            apply_cache_ttl(b, '1d')


class ErrorMetadata(unittest.TestCase):
    def test_only_allowlisted_fields(self):
        headers = {'Retry-After': '37', 'x-ratelimit-remaining-tokens': '0', 'anthropic-ratelimit-requests-reset': '2026-10-26T00:00:00Z',
                   'Set-Cookie': 'session=secret', 'x-request-id': 'bad value with <script>'}
        payload = {'error': {'code': 'rate_limit_exceeded', 'type': 'requests', 'message': 'Too many tokens per minute for prompt SECRET'}}
        meta = error_metadata(headers, payload)
        self.assertEqual(meta['headers'], {'retry-after': '37', 'x-ratelimit-remaining-tokens': '0',
                                           'anthropic-ratelimit-requests-reset': '2026-10-26T00:00:00Z'})
        self.assertEqual(meta['error_fields'], {'code': 'rate_limit_exceeded', 'type': 'requests'})
        self.assertEqual(meta['message_hints'], ['tokens_per_minute'])
        self.assertNotIn('SECRET', json.dumps(meta))
        self.assertEqual(error_metadata({}, {'error': 'text'})['error_fields'], {})
        self.assertEqual(error_metadata({}, None), {'headers': {}, 'error_fields': {}, 'message_hints': []})

    def test_request_shape_has_no_text(self):
        body = {'messages': [{'role': 'user', 'content': 'PRIVATE'}, {'role': 'assistant', 'content': [{'type': 'thinking', 'thinking': 'PRIVATE'}, {'type': 'tool_use'}]},
                             {'role': 'user', 'content': []}]}
        shape = request_shape(body)
        self.assertEqual(shape['messages'], 3)
        self.assertEqual(shape['last_roles'], ['user', 'assistant', 'user'])
        self.assertEqual(shape['last_kinds'], [['text'], ['thinking', 'tool_use'], []])
        self.assertEqual(shape['empty_messages'], 1)
        self.assertNotIn('PRIVATE', json.dumps(shape))


class UpstreamRetry(unittest.TestCase):
    def serve(self, responses):
        calls = []

        def respond(path, headers, body):
            code, payload = responses[min(len(calls), len(responses) - 1)]
            calls.append(code)
            return code, {}, [payload]
        upstream = Upstream(respond)
        self.addCleanup(upstream.close)
        return urllib.request.Request(upstream.url + '/messages', data=b'{}'), calls

    def test_transient_auth_database_401_is_retried(self):
        busy = b'{"error":{"message":"Authentication Error, Error in connector: FATAL: sorry, too many clients already"}}'
        req, calls = self.serve([(401, busy), (401, busy), (200, b'{"ok":true}')])
        waits = []
        with open_upstream(urllib.request.build_opener(), req, wait=waits.append) as response:
            self.assertEqual(response.read(), b'{"ok":true}')
        self.assertEqual(calls, [401, 401, 200])
        self.assertEqual(waits, [1, 2])

    def test_real_auth_failure_is_not_retried_and_keeps_body(self):
        req, calls = self.serve([(401, b'{"error":{"code":"invalid_api_key"}}')])
        with self.assertRaises(urllib.error.HTTPError) as error:
            open_upstream(urllib.request.build_opener(), req, wait=lambda _: None)
        self.addCleanup(error.exception.close)
        self.assertEqual(error.exception.code, 401)
        self.assertIn(b'invalid_api_key', error.exception.read())
        self.assertEqual(calls, [401])

    def test_other_errors_and_exhausted_retries_raise(self):
        busy = b'too many clients'
        req, calls = self.serve([(401, busy)])
        with self.assertRaises(urllib.error.HTTPError) as error:
            open_upstream(urllib.request.build_opener(), req, attempts=3, wait=lambda _: None)
        error.exception.close()
        self.assertEqual(calls, [401, 401, 401])
        req, calls = self.serve([(500, b'{}')])
        with self.assertRaises(urllib.error.HTTPError) as error:
            open_upstream(urllib.request.build_opener(), req, wait=lambda _: None)
        error.exception.close()
        self.assertEqual(calls, [500])


class GatewayHTTP(unittest.TestCase):
    """The real HTTP gateway between agents and a fake upstream."""

    def respond(self, path, headers, body):
        marker = body.get('input') if isinstance(body.get('input'), str) else ''
        if marker == 'reject':
            return 400, {'Content-Type': 'application/json'}, [json.dumps({'error': {'code': 'context_length_exceeded', 'message': 'private upstream text'}}).encode()]
        if marker == 'limit':
            return 429, {'Retry-After': '37', 'x-ratelimit-remaining-tokens': '0'}, [b'{"error":{"message":"private"}}']
        if path.endswith('/messages'):
            if body.get('stream'):
                return 200, {'Content-Type': 'text/event-stream'}, sse(
                    {'type': 'message_start', 'message': {'usage': {'input_tokens': 10, 'cache_read_input_tokens': 100, 'cache_creation_input_tokens': 50,
                                                                    'cache_creation': {'ephemeral_1h_input_tokens': 50}, 'output_tokens': 1}}},
                    {'type': 'content_block_delta', 'delta': {'text': 'private-text'}},
                    {'type': 'message_delta', 'usage': {'output_tokens': 20}},
                    {'type': 'message_stop'})
            return 200, {'Content-Type': 'application/json'}, [json.dumps({'content': [], 'usage': {'input_tokens': 5, 'output_tokens': 2}}).encode()]
        if body.get('stream'):
            return 200, {'Content-Type': 'text/event-stream'}, sse(
                {'type': 'response.output_text.delta', 'delta': 'private-text'},
                {'type': 'response.completed', 'response': {'usage': {'input_tokens': 100, 'output_tokens': 50}}})
        return 200, {'Content-Type': 'application/json'}, [json.dumps({'output': [], 'usage': {'input_tokens': 150000, 'output_tokens': 2}}).encode()]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.upstream = Upstream(self.respond)
        self.addCleanup(self.upstream.close)
        (self.base / 'openai.key').write_text(KEY)
        (self.base / 'anthropic.key').write_text(ANTHROPIC_KEY + '\n')
        self.project = {'providers': {'openai': {'base_url': self.upstream.url, 'key_file': str(self.base / 'openai.key')},
                                      'anthropic': {'base_url': self.upstream.url, 'key_file': str(self.base / 'anthropic.key'), 'auth': 'x-api-key'}},
                        'models': {'opus': {'provider': 'anthropic'}}}
        self.root = helpers.make_run(self.base, self.project, repo=False)
        self.config = helpers.load_config(self.root)
        self.gateway = start_gateway(self.root, self.config)
        self.addCleanup(self.gateway.close)
        self.token = self.gateway.ledger.identity('probe', 'http')
        self.sol = self.config['models']['sol']['id']
        self.opus = self.config['models']['opus']['id']

    def post(self, path, body, token=None, headers=None):
        req = urllib.request.Request(self.gateway.url + path, data=json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer ' + (token or self.token), 'Content-Type': 'application/json', **(headers or {})})
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, response.read()

    def test_stream_passes_content_and_settles_usage_but_never_logs_content_or_key(self):
        status, payload = self.post('/responses', {'model': self.sol, 'input': 'hello', 'stream': True})
        self.assertEqual(status, 200)
        self.assertIn(b'private-text', payload)
        path, headers, body = self.upstream.received[0]
        self.assertEqual(path, '/v1/responses')
        self.assertEqual(headers['authorization'], 'Bearer ' + KEY)
        self.assertEqual(body, {'model': self.sol, 'input': 'hello', 'stream': True})
        self.assertEqual(self.gateway.ledger.snapshot()['requests'], {'settled': 1})
        self.assertAlmostEqual(self.gateway.ledger.snapshot()['settled_usd'], (100 * 2 + 50 * 10) / 1e6)
        # The isolated actor reaches the same accounted handler over the Unix socket.
        connection = http.client.HTTPConnection('localhost')
        connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.sock.connect(str(self.gateway.socket_path))
        connection.request('POST', '/v1/responses', body=json.dumps({'model': self.sol, 'input': 'x', 'stream': True}),
                           headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn(b'private-text', response.read())
        connection.close()
        self.assertEqual(self.gateway.ledger.snapshot()['requests'], {'settled': 2})
        with self.gateway.ledger.db() as c:
            dump = '\n'.join(c.iterdump())
        self.assertNotIn(KEY, dump)
        self.assertNotIn('private-text', dump)
        self.assertNotIn(self.token, json.dumps([h for _, h, _ in self.upstream.received]))

    def test_non_stream_compact_large_body_and_provider_errors(self):
        for path in ('responses', 'responses/compact'):
            body = {'model': self.sol, 'input': 'x' * 1100000}
            self.assertEqual(self.post('/' + path, body)[0], 200)
            self.assertEqual(self.upstream.received[-1][0], '/v1/' + path)
            self.assertEqual(self.upstream.received[-1][2], body)                 # no mutation, no output cap
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.post('/responses', {'model': self.sol, 'input': 'reject', 'max_output_tokens': 999})
        self.addCleanup(error.exception.close)
        self.assertEqual(error.exception.code, 400)
        payload = error.exception.read()
        self.assertIn(b'context_length_exceeded', payload)
        self.assertNotIn(b'private upstream', payload)
        self.assertEqual(self.gateway.ledger.snapshot()['requests'], {'settled': 2, 'pending_usage': 1})
        self.assertEqual(self.gateway.ledger.snapshot()['provider_errors'], {'provider_request_rejected': 1})
        # Some clients call /v1/messages?beta=true: the query is matched off and never forwarded.
        self.assertEqual(self.post('/responses?beta=true', {'model': self.sol, 'input': 'q'})[0], 200)
        self.assertEqual(self.upstream.received[-1][0], '/v1/responses')
        count = len(self.upstream.received)
        with self.assertRaises(urllib.error.HTTPError) as unknown:
            self.post('/files?beta=true', {'model': self.sol})
        self.assertEqual(unknown.exception.code, 400)
        unknown.exception.close()
        self.assertEqual(len(self.upstream.received), count)
        with self.assertRaises(urllib.error.HTTPError) as limited:
            self.post('/responses', {'model': self.sol, 'input': 'limit'})
        self.addCleanup(limited.exception.close)
        self.assertEqual(limited.exception.code, 429)
        self.assertEqual(limited.exception.headers['Retry-After'], '37')
        with self.gateway.ledger.db() as c:
            details = json.loads(c.execute('SELECT metadata FROM provider_error_details WHERE http_status=429').fetchone()[0])
            rejected = json.loads(c.execute('SELECT metadata FROM provider_error_details WHERE http_status=400').fetchone()[0])
        self.assertEqual(details['headers']['x-ratelimit-remaining-tokens'], '0')
        self.assertNotIn('private', json.dumps(details))
        self.assertEqual(rejected['request_limits'], {'max_output_tokens': 999})
        self.assertEqual(self.gateway.ledger.snapshot()['provider_errors'], {'provider_request_rejected': 1, 'provider_rate_limit': 1})
        # The unsupported path was refused before the token was read, so no actor is charged with a rejection.
        self.assertEqual(self.gateway.ledger.snapshot()['admission_rejections'], {})

    def test_messages_use_x_api_key_cache_ttl_and_anthropic_usage(self):
        system = [{'type': 'text', 'text': 'policy', 'cache_control': {'type': 'ephemeral'}}]
        status, payload = self.post('/messages?beta=true', {'model': self.opus, 'system': system, 'messages': [], 'stream': True},
                                    headers={'anthropic-beta': 'fine-grained-tool-streaming-2025-05-14', 'x-api-key': 'client-supplied'})
        self.assertEqual(status, 200)
        self.assertIn(b'private-text', payload)
        path, headers, body = self.upstream.received[-1]
        self.assertEqual(path, '/v1/messages')
        self.assertEqual(headers['x-api-key'], ANTHROPIC_KEY)
        self.assertNotIn('authorization', headers)
        self.assertEqual(headers['anthropic-version'], '2023-06-01')
        self.assertEqual(headers['anthropic-beta'], 'fine-grained-tool-streaming-2025-05-14')
        self.assertEqual(body['system'][0]['cache_control'], {'type': 'ephemeral', 'ttl': '1h'})
        # message_start + message_delta usage: 10 uncached, 100 cache reads, 50 one-hour writes, 20 output tokens.
        expected = charge(10, 4) + charge(100, 0.2) + charge(50, 8) + charge(20, 20)
        self.assertEqual(self.gateway.ledger.snapshot()['requests'], {'settled': 1})
        self.assertAlmostEqual(self.gateway.ledger.snapshot()['settled_usd'], expected / SCALE)
        status, _ = self.post('/messages', {'model': self.opus, 'messages': []})
        self.assertEqual(status, 200)
        self.assertEqual(self.gateway.ledger.snapshot()['requests'], {'settled': 2})

    def test_messages_accept_the_token_as_x_api_key(self):
        req = urllib.request.Request(self.gateway.url + '/messages', data=json.dumps({'model': self.opus, 'messages': []}).encode(),
                                     headers={'x-api-key': self.token, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=30) as response:
            self.assertEqual(response.status, 200)

    def test_unknown_or_expired_tokens_never_reach_the_provider(self):
        for token in ('not-a-token', self.gateway.ledger.identity('main', 'old')):
            if token != 'not-a-token':
                self.gateway.ledger.revoke(token)
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.post('/responses', {'model': self.sol, 'input': 'x'}, token=token)
            self.addCleanup(error.exception.close)
            self.assertEqual(error.exception.code, 403)
            self.assertEqual(json.load(error.exception)['error']['code'], 'gateway_identity_expired')
        self.assertEqual(self.upstream.received, [])
        log = [json.loads(x) for x in (self.root / 'control/admission-errors.jsonl').read_text().splitlines()]
        self.assertEqual({x['reason'] for x in log}, {'gateway_identity_expired'})

    def test_close_invalidates_tokens(self):
        self.gateway.close()
        with self.assertRaises(AdmissionError):
            self.gateway.ledger.admit(self.token, {'model': self.sol}, 'responses')
        self.gateway = start_gateway(self.root, self.config)   # a restarted gateway starts without identities

    # Regression: a failure after admission but before any response byte returns HTTP 502.
    def test_failure_before_the_response_returns_an_http_error(self):
        (self.base / 'anthropic.key').unlink()
        gateway = start_gateway(self.root, self.config)          # no key for the anthropic provider
        self.addCleanup(gateway.close)
        token = gateway.ledger.identity('probe', 'k')
        req = urllib.request.Request(gateway.url + '/messages', data=json.dumps({'model': self.opus, 'messages': []}).encode(),
                                     headers={'Authorization': 'Bearer ' + token})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req, timeout=30)
        self.addCleanup(error.exception.close)
        self.assertGreaterEqual(error.exception.code, 500)

    # Regression: the body is read before a rejection, so the client receives the JSON error.
    def test_unsupported_path_error_body_survives_a_large_request(self):
        req = urllib.request.Request(self.gateway.url + '/files', data=json.dumps({'model': self.sol, 'pad': 'x' * 1_000_000}).encode(),
                                     headers={'Authorization': 'Bearer ' + self.token})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req, timeout=30)
        with error.exception:
            self.assertEqual(json.load(error.exception)['error']['code'], 'gateway_invalid_request')


class GatewayUnreachable(unittest.TestCase):
    def test_unreachable_upstream_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / 'k').write_text(KEY)
            probe = socket.socket()
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
            probe.close()
            root = helpers.make_run(base, {'providers': {'openai': {'base_url': f'http://127.0.0.1:{port}/v1', 'key_file': str(base / 'k')}}}, repo=False)
            config = helpers.load_config(root)
            gateway = start_gateway(root, config)
            try:
                token = gateway.ledger.identity('probe', 'x')
                req = urllib.request.Request(gateway.url + '/responses', data=json.dumps({'model': config['models']['sol']['id']}).encode(),
                                             headers={'Authorization': 'Bearer ' + token})
                with self.assertRaises((urllib.error.URLError, http.client.HTTPException, ConnectionError)):
                    urllib.request.urlopen(req, timeout=30)
                with gateway.ledger.db() as c:
                    detail = json.loads(c.execute('SELECT metadata FROM provider_error_details').fetchone()[0])
                self.assertEqual(detail, {'transport_error': 'URLError'})
                self.assertEqual(gateway.ledger.snapshot()['requests'], {'pending_usage': 1})
            finally:
                gateway.close()


if __name__ == '__main__':
    unittest.main()
