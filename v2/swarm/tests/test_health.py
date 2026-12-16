# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Stream health (health.py) and the runtime adapters' event-stream readers (runtime/pi.py, runtime/codex.py)."""
import json
import tempfile
import unittest
from pathlib import Path

import helpers
from sol_pi_swarm import runtime
from sol_pi_swarm.health import StreamHealth, StreamWatch, retry_policy, stop_reason, transient_model_error
from sol_pi_swarm.runtime.codex import Codex
from sol_pi_swarm.runtime.pi import Pi, provider_name

REGION = 'Workspace is not authorized in this region.'


def pi_end(stop, error=None):
    message = {'role': 'assistant', 'stopReason': stop}
    if error:
        message['errorMessage'] = error
    return json.dumps({'type': 'message_end', 'message': message})


class LogCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        with tempfile.TemporaryDirectory() as project:
            self.config = helpers.resolve(Path(project))
        self.pi = Pi(self.config)
        self.codex = Codex(self.config)

    def log(self, name, *lines):
        path = self.dir / name
        with path.open('a') as handle:
            for line in lines:
                handle.write(line + '\n')
        return path


class RuntimeRecovery(LogCase):
    def test_terminal_error_is_not_hidden_by_process_success(self):
        p = self.log('log.jsonl', pi_end('error', REGION))
        self.assertIn('not authorized', self.pi.terminal_error(p))
        self.assertFalse(self.pi.had_success(p))
        self.log('log.jsonl', pi_end('stop'))
        self.assertIsNone(self.pi.terminal_error(p))
        self.assertTrue(self.pi.had_success(p))
        self.assertIsNone(self.pi.terminal_error(self.dir / 'missing.jsonl'))

    def test_pi_classifies_assistant_messages_only(self):
        self.assertEqual(self.pi.classify(json.loads(pi_end('error', 'boom'))), 'failure')
        self.assertEqual(self.pi.error_text(json.loads(pi_end('error', 'boom'))), 'boom')
        for stop in ('toolUse', 'stop', 'length'):
            self.assertEqual(self.pi.classify(json.loads(pi_end(stop))), 'success')
        self.assertIsNone(self.pi.classify({'type': 'message_end', 'message': {'role': 'user', 'stopReason': 'error'}}))
        self.assertIsNone(self.pi.classify({'type': 'tool_execution_end'}))

    def test_pi_markers_match_the_event_type_only(self):
        self.assertEqual(self.pi.marker(b'{"type":"tool_execution_start","x":1}'), 'tool_start')
        self.assertEqual(self.pi.marker(b'{"type":"tool_execution_end"}'), 'tool_end')
        self.assertEqual(self.pi.marker(b'{"type":"compaction_start"}'), 'compaction_start')
        self.assertEqual(self.pi.marker(b'{"type":"compaction_end"}'), 'compaction_end')
        self.assertIsNone(self.pi.marker(b'{"type":"message_update","text":"tool_execution_start"}'))

    def test_codex_stream(self):
        p = self.log('codex.jsonl', json.dumps({'type': 'thread.started', 'thread_id': 'th-1'}),
                     json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message'}}),
                     json.dumps({'type': 'turn.failed', 'error': 'stream disconnected'}))
        self.assertEqual(self.codex.session_id(p), 'th-1')
        self.assertTrue(self.codex.had_success(p))
        self.assertEqual(self.codex.terminal_error(p), 'stream disconnected')
        self.log('codex.jsonl', json.dumps({'type': 'turn.completed'}))
        self.assertIsNone(self.codex.terminal_error(p))
        self.assertEqual(self.codex.classify({'type': 'error', 'message': 'x'}), 'failure')
        self.assertEqual(self.codex.classify({'type': 'item.completed', 'item': {'type': 'command_execution'}}), 'success')
        self.assertIsNone(self.codex.classify({'type': 'item.started', 'item': {'type': 'command_execution'}}))
        self.assertEqual(self.codex.marker(b'{"type":"item.started","item":{"type":"command_execution"}}'), 'tool_start')
        self.assertEqual(self.codex.marker(b'{"type":"item.completed","item":{"type":"command_execution"}}'), 'tool_end')
        self.assertIsNone(self.codex.marker(b'not json'))

    def test_runtime_registry(self):
        self.assertIsInstance(runtime.get('pi', self.config), Pi)
        self.assertIsInstance(runtime.get('codex', self.config), Codex)
        with self.assertRaisesRegex(ValueError, 'Unknown runtime'):
            runtime.get('claude', self.config)
        self.assertEqual(runtime.records(self.log('mixed.jsonl', '{"a":1}', 'garbage', '{"b":2}')), [{'a': 1}, {'b': 2}])
        self.assertEqual(provider_name(self.config['models']['opus']), 'anthropic-messages')
        self.assertEqual(provider_name(self.config['models']['sol']), 'openai-responses')


class RetryPolicy(unittest.TestCase):
    def test_intermittent_region_failure_backs_off_on_the_same_route(self):
        first = retry_policy(REGION, 0, True)
        self.assertEqual(first, {'region_failures': 1, 'delay': 30, 'fatal': False})
        second = retry_policy(REGION, 1, False)
        self.assertEqual(second, {'region_failures': 2, 'delay': 60, 'fatal': False})
        # A region error never ends the actor; stop_reason decides about the run.
        self.assertFalse(retry_policy(REGION, 5, False)['fatal'])
        self.assertEqual(retry_policy(None, 2, True), {'region_failures': 0, 'delay': 0, 'fatal': False})
        self.assertEqual(retry_policy(REGION, 2, True)['region_failures'], 1)

    def test_transient_and_fatal_errors(self):
        self.assertEqual(retry_policy('HTTP 429 Too Many Requests', 3, False), {'region_failures': 3, 'delay': 30, 'fatal': False})
        self.assertEqual(retry_policy('529 overloaded', 3, True)['region_failures'], 0)
        self.assertEqual(retry_policy('Invalid API key', 0, False), {'region_failures': 0, 'delay': 30, 'fatal': True})
        self.assertEqual(retry_policy('context window exceeded', 0, False), {'region_failures': 0, 'delay': 10, 'fatal': False})
        self.assertTrue(transient_model_error('Service Unavailable (503)'))
        self.assertFalse(transient_model_error('error 5030 in tool'))
        self.assertFalse(transient_model_error(None))


class StopReason(unittest.TestCase):
    NOW = 10_000

    def actor(self, **values):
        return {'last_activity': self.NOW, 'failures': 0, 'first_failure': None, 'last_success': self.NOW - 30, 'last_error': '', **values}

    def test_healthy_team(self):
        self.assertIsNone(stop_reason({'main': self.actor(), 'w00': self.actor()}, self.NOW, 2))
        self.assertIsNone(stop_reason({}, self.NOW, 1))

    def test_coordinator_silence_and_persistent_failure(self):
        self.assertEqual(stop_reason({'main': self.actor(last_activity=self.NOW - 901)}, self.NOW, 1), 'coordinator_stream_inactive_900_seconds')
        failing = self.actor(failures=3, first_failure=self.NOW - 121, last_error='bad request')
        self.assertEqual(stop_reason({'main': failing}, self.NOW, 1), 'coordinator_model_failed_persistently')
        # Fewer than three failures, or failures younger than two minutes, are tolerated.
        self.assertIsNone(stop_reason({'main': {**failing, 'failures': 2}}, self.NOW, 1))
        self.assertIsNone(stop_reason({'main': {**failing, 'first_failure': self.NOW - 60}}, self.NOW, 1))

    def test_rate_limits_get_a_long_grace(self):
        limited = self.actor(failures=10, first_failure=self.NOW - 1000, last_error='429 rate limit')
        self.assertIsNone(stop_reason({'main': limited}, self.NOW, 1))
        self.assertEqual(stop_reason({'main': {**limited, 'first_failure': self.NOW - 1800}}, self.NOW, 1), 'coordinator_model_failed_persistently')

    def test_majority_failure_without_recent_success(self):
        failing = self.actor(failures=3, first_failure=self.NOW - 200, last_error='boom', last_success=self.NOW - 500)
        actors = {'main': self.actor(last_success=self.NOW - 500), 'w00': failing, 'w01': failing, 'w02': failing}
        self.assertEqual(stop_reason(actors, self.NOW, 4), 'majority_model_failure_without_recent_success')
        actors['main'] = self.actor(last_success=self.NOW - 10)             # any recent success keeps the run going
        self.assertIsNone(stop_reason(actors, self.NOW, 4))
        actors['main'] = self.actor(last_success=self.NOW - 500)
        actors['w02'] = self.actor(last_success=self.NOW - 500)              # half is not a majority
        self.assertIsNone(stop_reason(actors, self.NOW, 4))

    def test_all_streams_silent(self):
        quiet = self.actor(last_activity=self.NOW - 901)
        self.assertEqual(stop_reason({'w00': quiet, 'w01': quiet}, self.NOW, 2), 'all_actor_streams_inactive_900_seconds')
        self.assertIsNone(stop_reason({'w00': quiet, 'w01': self.actor()}, self.NOW, 2))


class Streams(LogCase):
    def test_stream_health_counts_failures_and_successes_incrementally(self):
        clock = [100.0]
        health = StreamHealth({'pi': self.pi}, clock=lambda: clock[0])
        log = self.dir / 'w00.jsonl'
        health.register('w00', 'g1', log, 'pi')
        health.poll()                                            # a missing log is not an error
        self.log('w00.jsonl', pi_end('error', 'boom'), pi_end('error', 'boom again'))
        clock[0] = 110
        health.poll()
        actor = health.public()['w00']
        self.assertEqual((actor['failures'], actor['first_failure'], actor['last_error'], actor['last_activity']), (2, 110, 'boom again', 110))
        self.assertNotIn('runtime', actor)
        # A partial line is kept until it is complete.
        with log.open('a') as handle:
            handle.write(pi_end('stop')[:20])
        health.poll()
        self.assertEqual(health.public()['w00']['failures'], 2)
        with log.open('a') as handle:
            handle.write(pi_end('stop')[20:] + '\n')
        clock[0] = 120
        health.poll()
        actor = health.public()['w00']
        self.assertEqual((actor['failures'], actor['first_failure'], actor['last_success'], actor['last_error']), (0, None, 120, ''))
        # A new invocation keeps the failure history of the worker.
        self.log('w00.jsonl', pi_end('error', 'again'))
        health.poll()
        health.register('w00', 'g2', self.dir / 'w00-2.jsonl', 'pi')
        self.assertEqual((health.public()['w00']['failures'], health.public()['w00']['generation']), (1, 'g2'))

    def test_stream_watch_waits_on_the_model_not_on_tools(self):
        clock = [0.0]
        log = self.dir / 'main.jsonl'
        watch = StreamWatch(log, self.pi, clock=lambda: clock[0])
        watch.poll()
        clock[0] = 601
        self.assertTrue(watch.model_stalled())
        self.log('main.jsonl', '{"type":"tool_execution_start"}')
        watch.poll()
        clock[0] = 5000
        self.assertFalse(watch.model_stalled())                  # a long tool call is not a stalled model
        self.log('main.jsonl', '{"type":"tool_execution_end"}', '{"type":"compaction_start"}')
        watch.poll()
        clock[0] = 5000 + 700
        self.assertFalse(watch.model_stalled())                  # compaction gets the longer allowance
        clock[0] = 5000 + 721
        self.assertTrue(watch.model_stalled())
        self.log('main.jsonl', '{"type":"compaction_end"}')
        watch.poll()
        self.assertFalse(watch.model_stalled())
        self.assertFalse(watch.compacting)
        self.assertEqual(watch.open_tools, 0)


if __name__ == '__main__':
    unittest.main()
