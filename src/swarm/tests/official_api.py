# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Local stand-ins for the OpenAI and Anthropic APIs that check requests the way the real services do.

No real model or network is used. Each server accepts only what the official API accepts from this
harness and answers in the official response shapes, streamed (SSE) or not:

- OpenAIAPI: POST /v1/responses and /v1/responses/compact, `Authorization: Bearer <key>`, a known
  model, `input`, a valid reasoning effort. Usage carries `input_tokens_details.cached_tokens`.
- AnthropicAPI: POST /v1/messages, `x-api-key: <key>` and `anthropic-version`, no Authorization
  header, `max_tokens`, user-first `messages`, adaptive thinking only (current Claude models reject
  thinking budgets and disabled thinking), a valid `output_config.effort`, cache_control TTLs of 5m
  or 1h with 1-hour entries before 5-minute ones. Usage carries the per-TTL cache-write breakdown
  (`cache_creation.ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens`).

Every request is recorded as (path, lower-cased headers, body); rejected requests get the
provider's own error shape and status. `reply` is the answer text, or a function of the request body.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OPENAI_EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
ANTHROPIC_EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
ANTHROPIC_VERSIONS = ('2023-06-01', '2026-10-21')


class _Server:
    def __init__(self, key, models, reply):
        self.key, self.models, self.reply = key, set(models), reply
        self.received = []
        self.usage = {}
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                headers = {k.lower(): v for k, v in self.headers.items()}
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = None
                server.received.append((self.path, headers, body))
                status, content_type, chunks = server.handle(self.path, headers, body)
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Connection', 'close')
                self.end_headers()
                for chunk in chunks:
                    self.wfile.write(chunk)
                    self.wfile.flush()

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.httpd.server_port}/v1'

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def text(self, body):
        return self.reply(body) if callable(self.reply) else self.reply

    @staticmethod
    def json_reply(status, payload):
        return status, 'application/json', [json.dumps(payload).encode()]

    @staticmethod
    def sse(events):
        return 200, 'text/event-stream', [f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events]


class OpenAIAPI(_Server):
    """POST /v1/responses as api.openai.com serves it to this harness."""

    def __init__(self, key, models=('gpt-6.1-sol', 'gpt-6-luna'), reply='SWARM_READY',
                 usage=None):
        super().__init__(key, models, reply)
        self.usage = usage or {'input_tokens': 1200, 'input_tokens_details': {'cached_tokens': 1000},
                               'output_tokens': 300, 'output_tokens_details': {'reasoning_tokens': 250}}

    def error(self, status, message, kind='invalid_request_error', code=None):
        return self.json_reply(status, {'error': {'message': message, 'type': kind, 'param': None, 'code': code}})

    def handle(self, path, headers, body):
        if path not in ('/v1/responses', '/v1/responses/compact'):
            return self.error(404, f'Invalid URL (POST {path})')
        if headers.get('authorization') != 'Bearer ' + self.key:
            return self.error(401, 'Incorrect API key provided.', code='invalid_api_key')
        if 'x-api-key' in headers or 'anthropic-version' in headers:
            return self.error(400, 'Unexpected Anthropic headers')
        if not isinstance(body, dict) or body.get('model') not in self.models:
            return self.error(404, 'The requested model does not exist.', code='model_not_found')
        if 'input' not in body:
            return self.error(400, "Missing required parameter: 'input'.")
        effort = (body.get('reasoning') or {}).get('effort')
        if effort is not None and effort not in OPENAI_EFFORTS:
            return self.error(400, f"Invalid value for 'reasoning.effort': {effort!r}.")
        text = self.text(body)
        usage = {**self.usage, 'total_tokens': self.usage['input_tokens'] + self.usage['output_tokens']}
        part = {'type': 'output_text', 'text': text, 'annotations': []}
        message = {'id': 'msg_1', 'type': 'message', 'status': 'completed', 'role': 'assistant', 'content': [part]}
        reasoning = {'id': 'rs_1', 'type': 'reasoning', 'summary': []}
        response = {'id': 'resp_1', 'object': 'response', 'status': 'completed', 'model': body['model'],
                    'output': [reasoning, message], 'usage': usage}
        if not body.get('stream'):
            return self.json_reply(200, response)
        started = {**response, 'status': 'in_progress', 'output': [], 'usage': None}
        where = {'item_id': 'msg_1', 'output_index': 1, 'content_index': 0}
        events = [{'type': 'response.created', 'response': started},
                  {'type': 'response.in_progress', 'response': started},
                  {'type': 'response.output_item.added', 'output_index': 0, 'item': reasoning},
                  {'type': 'response.output_item.done', 'output_index': 0, 'item': reasoning},
                  {'type': 'response.output_item.added', 'output_index': 1, 'item': {**message, 'status': 'in_progress', 'content': []}},
                  {'type': 'response.content_part.added', **where, 'part': {**part, 'text': ''}},
                  {'type': 'response.output_text.delta', **where, 'delta': text},
                  {'type': 'response.output_text.done', **where, 'text': text},
                  {'type': 'response.content_part.done', **where, 'part': part},
                  {'type': 'response.output_item.done', 'output_index': 1, 'item': message},
                  {'type': 'response.completed', 'response': response}]
        return self.sse([{**e, 'sequence_number': i} for i, e in enumerate(events)])


class AnthropicAPI(_Server):
    """POST /v1/messages as api.anthropic.com serves it to this harness."""

    def __init__(self, key, models=('claude-opus-5-5', 'claude-haiku-5-5'), reply='SWARM_READY',
                 usage=None):
        super().__init__(key, models, reply)
        # Written tokens are reported under the TTL the request asked for.
        self.usage = usage or {'input_tokens': 20, 'cache_creation_input_tokens': 3000, 'cache_read_input_tokens': 9000,
                               'output_tokens': 400}

    def error(self, status, kind, message):
        return self.json_reply(status, {'type': 'error', 'error': {'type': kind, 'message': message}, 'request_id': 'req_1'})

    @staticmethod
    def cache_blocks(body):
        blocks = [body] if isinstance(body.get('cache_control'), dict) else []
        for key in ('tools', 'system'):
            blocks += [b for b in body.get(key) or [] if isinstance(b, dict) and isinstance(b.get('cache_control'), dict)] \
                if isinstance(body.get(key), list) else []
        for message in body.get('messages') or []:
            content = message.get('content') if isinstance(message, dict) else None
            blocks += [b for b in content if isinstance(b, dict) and isinstance(b.get('cache_control'), dict)] if isinstance(content, list) else []
        return [b['cache_control'] for b in blocks]

    def handle(self, path, headers, body):
        if path != '/v1/messages':
            return self.error(404, 'not_found_error', 'Not Found')
        if 'authorization' in headers:
            return self.error(401, 'authentication_error', 'invalid x-api-key')
        if headers.get('x-api-key') != self.key:
            return self.error(401, 'authentication_error', 'invalid x-api-key')
        if headers.get('anthropic-version') not in ANTHROPIC_VERSIONS:
            return self.error(400, 'invalid_request_error', 'anthropic-version: header is required')
        if not isinstance(body, dict) or body.get('model') not in self.models:
            return self.error(404, 'not_found_error', f"model: {body.get('model') if isinstance(body, dict) else None}")
        if type(body.get('max_tokens')) is not int or body['max_tokens'] < 1:
            return self.error(400, 'invalid_request_error', 'max_tokens: Field required')
        messages = body.get('messages')
        if not isinstance(messages, list) or not messages or messages[0].get('role') != 'user':
            return self.error(400, 'invalid_request_error', 'messages: first message must use the "user" role')
        thinking = body.get('thinking')
        if thinking is not None and thinking.get('type') != 'adaptive':
            return self.error(400, 'invalid_request_error', f"thinking.type: {thinking.get('type')!r} is not supported for this model")
        if thinking is not None and 'budget_tokens' in thinking:
            return self.error(400, 'invalid_request_error', 'thinking.budget_tokens: not supported for this model; use output_config.effort')
        effort = (body.get('output_config') or {}).get('effort')
        if effort is not None and effort not in ANTHROPIC_EFFORTS:
            return self.error(400, 'invalid_request_error', f'output_config.effort: invalid value {effort!r}')
        ttls = [c.get('ttl', '5m') for c in self.cache_blocks(body)]
        if any(t not in ('5m', '1h') for t in ttls):
            return self.error(400, 'invalid_request_error', 'cache_control.ttl: must be "5m" or "1h"')
        if '5m' in ttls and '1h' in ttls[ttls.index('5m'):]:
            return self.error(400, 'invalid_request_error', 'cache_control: 1h entries must come before 5m entries')
        written = self.usage['cache_creation_input_tokens'] if ttls else 0
        one_hour = written if ttls and ttls[-1] == '1h' else 0
        usage = {**self.usage, 'cache_creation_input_tokens': written,
                 'cache_creation': {'ephemeral_5m_input_tokens': written - one_hour, 'ephemeral_1h_input_tokens': one_hour}}
        text = self.text(body)
        # Summarized thinking may itself hold JSON-like text; a client must read only the text blocks.
        thinking_text = 'Options: {"handoff": false} keeps the model; the tests pass, so hand off.'
        content = [{'type': 'thinking', 'thinking': thinking_text, 'signature': 'sig'}, {'type': 'text', 'text': text}]
        message = {'id': 'msg_1', 'type': 'message', 'role': 'assistant', 'model': body['model'], 'content': content,
                   'stop_reason': 'end_turn', 'stop_sequence': None, 'usage': usage}
        if not body.get('stream'):
            return self.json_reply(200, message)
        start_usage = {**usage, 'output_tokens': 1}
        return self.sse([{'type': 'message_start', 'message': {**message, 'content': [], 'stop_reason': None, 'usage': start_usage}},
                         {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
                         {'type': 'ping'},
                         {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': text}},
                         {'type': 'content_block_stop', 'index': 0},
                         {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn', 'stop_sequence': None},
                          'usage': {'output_tokens': usage['output_tokens']}},
                         {'type': 'message_stop'}])
