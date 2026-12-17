# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Run-local model gateway: per-invocation tokens, usage accounting and provider routing.

Agents never see a provider key. Each actor invocation gets a fresh token that is valid only while
that invocation is active; the gateway checks the token and the requested model, forwards the
request to the model's provider with the real key, and records token usage and comparison cost.
Prices come from the run configuration and describe comparison costs, not an invoice. No prompt,
response content or provider key is written into the ledger (it holds the run's own gateway tokens).
"""
import io
import json
import socketserver
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import closing, contextmanager
from decimal import ROUND_CEILING, Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import MODEL_JUDGE, model_by_id, models_for
from .util import socket_dir

SCALE = 1_000_000_000  # integer nanodollars; every charge is rounded upwards
OPERATIONS = ('responses', 'responses/compact', 'messages')
SOCKET = 'model-gateway.sock'
MAX_BODY = 32 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A provider's 3xx becomes an HTTP error instead of a second request that carries the key elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def charge(tokens, rate):
    return int((Decimal(tokens) * Decimal(str(rate)) * 1000).to_integral_value(rounding=ROUND_CEILING))


def anthropic_usage(usage):
    """Messages usage in the Responses shape: input includes cache reads and writes."""
    if not isinstance(usage, dict):
        return None
    values = [usage.get('input_tokens'), usage.get('output_tokens'), usage.get('cache_read_input_tokens', 0), usage.get('cache_creation_input_tokens', 0)]
    if any(type(n) is not int or n < 0 for n in values):
        return None
    uncached, output, cached, written = values
    return {'input_tokens': uncached + cached + written, 'output_tokens': output,
            'input_tokens_details': {'cached_tokens': cached, 'cache_write_tokens': written,
                                     'cache_write_1h_tokens': (usage.get('cache_creation') or {}).get('ephemeral_1h_input_tokens', 0)},
            'output_tokens_details': {'reasoning_tokens': (usage.get('output_tokens_details') or {}).get('thinking_tokens', 0)},
            'anthropic_usage': usage}


def price_for(model, input_tokens):
    """The price table that applies to a request of this size (the highest matching tier)."""
    price = dict(model.get('price') or {})
    for tier in sorted(model.get('price_tiers', []), key=lambda t: t['input_tokens_above']):
        if input_tokens > tier['input_tokens_above']:
            price.update({k: v for k, v in tier.items() if k != 'input_tokens_above'})
    return price


def cost_of(model, usage):
    """Comparison cost in nanodollars, or None when the usage or price is incomplete."""
    if not isinstance(usage, dict) or not model or not model.get('price'):
        return None
    inp, out = usage.get('input_tokens'), usage.get('output_tokens')
    if any(type(n) is not int or n < 0 for n in (inp, out)):
        return None
    details = usage.get('input_tokens_details') or {}
    cached = details.get('cached_tokens', 0) or 0
    written = details.get('cache_write_tokens', 0) or 0
    one_hour = details.get('cache_write_1h_tokens', 0) or 0
    if any(type(n) is not int or n < 0 for n in (cached, written, one_hour)) or cached + written > inp or one_hour > written:
        return None
    price = price_for(model, inp)
    write_rate = price.get('cache_write', price['input'])
    total = (charge(inp - cached - written, price['input']) + charge(cached, price.get('cache_read', price['input']))
             + charge(written - one_hour, write_rate) + charge(out, price['output']))
    total += charge(one_hour, price.get('cache_write_1h', write_rate))
    return total


class AdmissionError(PermissionError):
    """Local rejection with a stable reason; never forwarded to a provider."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def admission_status(error):
    if isinstance(error, AdmissionError):
        return 403, error.code
    if isinstance(error, PermissionError):
        return 403, 'gateway_authorization_rejected'
    if isinstance(error, ValueError):
        return 400, 'gateway_invalid_request'
    return 500, 'gateway_internal_error'


class Ledger:
    def __init__(self, root, config, clock=time.time):
        self.root, self.config, self.clock = Path(root), config, clock
        self.path = self.root / 'control' / 'usage.sqlite'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.executescript('''
CREATE TABLE IF NOT EXISTS identities(token TEXT PRIMARY KEY, actor TEXT, generation TEXT, task TEXT, enabled INTEGER);
CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, actor TEXT, generation TEXT, task TEXT, model TEXT,
    operation TEXT, created REAL, charged INTEGER, status TEXT, usage TEXT, request_bytes INTEGER);
CREATE TABLE IF NOT EXISTS admission_rejections(id INTEGER PRIMARY KEY, actor TEXT, generation TEXT, reason TEXT, created REAL);
CREATE TABLE IF NOT EXISTS provider_errors(id INTEGER PRIMARY KEY, request TEXT, http_status INTEGER, category TEXT, created REAL);
CREATE TABLE IF NOT EXISTS provider_error_details(request TEXT, http_status INTEGER, created REAL, metadata TEXT);
''')

    @contextmanager
    def db(self):
        from .sqlite_store import transaction
        with transaction(self.path) as connection:
            yield connection

    def identity(self, actor, generation, task=None):
        token = uuid.uuid4().hex
        with self.db() as c:
            c.execute('INSERT INTO identities VALUES(?,?,?,?,1)', (token, actor, generation, task))
        return token

    def revoke(self, token):
        with self.db() as c:
            c.execute('UPDATE identities SET enabled=0 WHERE token=?', (token,))

    def invalidate_identities(self):
        with self.db() as c:
            c.execute('UPDATE identities SET enabled=0')

    def live(self, identity):
        """Admit only while the run and this exact invocation are active."""
        if identity['actor'] == 'probe':
            return
        state = json.loads((self.root / 'state.json').read_text()) if (self.root / 'state.json').exists() else {}
        if state.get('status') != 'running' or self.clock() >= state['deadline_epoch']:
            raise AdmissionError('gateway_run_inactive', 'Run deadline reached or run not active')
        if identity['actor'] not in ('main', MODEL_JUDGE):
            # No lock inversion: this connection never writes the shared database.
            with closing(sqlite3.connect(self.root / 'control' / 'research.sqlite')) as c:
                worker = c.execute('SELECT state,generation FROM team_workers WHERE id=?', (identity['actor'],)).fetchone()
                task = c.execute('SELECT state,generation FROM tasks WHERE id=?', (identity['task'],)).fetchone()
            if not worker or worker[0] not in ('ready', 'draining') or worker[1] != identity['generation'] or not task or task != ('leased', identity['generation']):
                raise AdmissionError('gateway_invocation_inactive', 'Worker invocation is no longer active')

    def admit(self, token, body, operation):
        model = body.get('model')
        with self.db() as c:
            identity = c.execute('SELECT * FROM identities WHERE token=? AND enabled=1', (token,)).fetchone()
            if not identity:
                raise AdmissionError('gateway_identity_expired', 'Unknown or expired invocation')
            actor = identity['actor']
            allowed = models_for(self.config, 'worker' if actor == 'probe' else actor)
            if actor == 'probe':
                allowed |= models_for(self.config, 'main') | models_for(self.config, MODEL_JUDGE)
            if model not in allowed:
                raise AdmissionError('gateway_model_unauthorized', 'Model not authorized for this actor')
            self.live(identity)
            request = uuid.uuid4().hex
            c.execute('INSERT INTO requests VALUES(?,?,?,?,?,?,?,NULL,?,NULL,?)',
                      (request, actor, identity['generation'], identity['task'], model, operation, self.clock(),
                       'pending_usage', len(json.dumps(body, ensure_ascii=False).encode())))
        return request

    def reject(self, token, error):
        status, reason = admission_status(error)
        with self.db() as c:
            identity = c.execute('SELECT actor,generation FROM identities WHERE token=?', (token,)).fetchone()
            if identity:
                c.execute('INSERT INTO admission_rejections(actor,generation,reason,created) VALUES(?,?,?,?)', (*identity, reason, self.clock()))
        return status, reason

    def provider_error(self, request, status):
        category = 'provider_rate_limit' if status == 429 else 'provider_server_error' if status >= 500 else 'provider_request_rejected'
        with self.db() as c:
            c.execute('INSERT INTO provider_errors(request,http_status,category,created) VALUES(?,?,?,?)', (request, status, category, self.clock()))

    def unresolved_rejection(self, actor):
        with self.db() as c:
            row = c.execute('SELECT reason,created FROM admission_rejections WHERE actor=? ORDER BY id DESC LIMIT 1', (actor,)).fetchone()
            if not row:
                return None
            if c.execute("SELECT 1 FROM requests WHERE actor=? AND created>=? AND status='settled'", (actor, row['created'])).fetchone():
                return None
            return row['reason']

    def settle(self, request, usage):
        # Unknown usage is never interpreted as free: the request stays pending_usage.
        if not isinstance(usage, dict):
            return
        with self.db() as c:
            row = c.execute('SELECT * FROM requests WHERE id=?', (request,)).fetchone()
            if not row or row['status'] != 'pending_usage':
                return
            model = model_by_id(self.config, row['model'])
            cost = cost_of(model, usage)
            if cost is None and model and model.get('price'):
                return  # incomplete usage for a priced model: keep waiting for a complete receipt
            c.execute('UPDATE requests SET charged=?,status=?,usage=? WHERE id=?',
                      (cost, 'settled' if cost is not None else 'settled_unpriced', json.dumps(usage), request))

    def snapshot(self):
        with self.db() as c:
            settled = c.execute('SELECT coalesce(sum(charged),0) FROM requests').fetchone()[0]
            by_actor = {r[0]: r[1] / SCALE for r in c.execute(
                "SELECT CASE WHEN actor='main' THEN 'coordinator' WHEN actor=? THEN 'model_judge' WHEN actor='probe' THEN 'preflight' "
                "ELSE 'workers' END, coalesce(sum(charged),0) "
                "FROM requests GROUP BY 1", (MODEL_JUDGE,))}
            return {'settled_usd': settled / SCALE, 'by_role_usd': by_actor,
                    'usage_incomplete_requests': c.execute("SELECT count(*) FROM requests WHERE status='pending_usage'").fetchone()[0],
                    'requests': dict(c.execute('SELECT status,count(*) FROM requests GROUP BY status')),
                    'admission_rejections': dict(c.execute('SELECT reason,count(*) FROM admission_rejections GROUP BY reason')),
                    'provider_errors': dict(c.execute('SELECT category,count(*) FROM provider_errors GROUP BY category')),
                    'basis': 'Token usage times the configured prices; a comparison cost, not an invoice.'}


def apply_cache_ttl(body, ttl='1h'):
    """Set only API cache metadata, never alter tools, messages or thinking."""
    if ttl not in ('1h', '5m'):
        raise ValueError('Unsupported Anthropic cache TTL')

    def update(block):
        if isinstance(block, dict) and isinstance(block.get('cache_control'), dict):
            block['cache_control'] = {**block['cache_control'], 'ttl': ttl}
    update(body)
    for key in ('tools', 'system'):
        for block in body.get(key, []) if isinstance(body.get(key), list) else []:
            update(block)
    for message in body.get('messages', []):
        for block in message.get('content', []) if isinstance(message.get('content'), list) else []:
            update(block)
    return body


def error_metadata(headers, payload):
    """Only allowlisted operational fields; never retain raw errors or prompts."""
    names = {'retry-after', 'retry-after-ms', 'request-id', 'x-request-id'}
    for prefix in ('x-ratelimit', 'anthropic-ratelimit'):
        for metric in ('requests', 'tokens', 'input-tokens', 'output-tokens'):
            for suffix in ('limit', 'remaining', 'reset'):
                names.update((f'{prefix}-{metric}-{suffix}', f'{prefix}-{suffix}-{metric}'))
    safe = {k.lower(): v for k, v in headers.items() if k.lower() in names and len(v) <= 160 and all(ch.isalnum() or ch in ' .,:_+-/' for ch in v)}
    error = payload.get('error', {}) if isinstance(payload, dict) else {}
    if not isinstance(error, dict):
        error = {}
    fields = {k: v for k in ('code', 'type') if isinstance((v := error.get(k)), str) and len(v) < 80 and all(ch.isalnum() or ch in '_-' for ch in v)}
    message = str(error.get('message', '')).lower()
    hints = [label for label, terms in {'tokens_per_minute': ('tokens per minute', 'tpm'), 'requests_per_minute': ('requests per minute', 'rpm'),
                                         'concurrency': ('concurrent', 'concurrency'), 'quota': ('quota', 'credit'), 'capacity': ('overloaded', 'capacity'),
                                         'prompt_too_long': ('prompt is too long', 'too long', 'context'), 'empty_content': ('empty', 'must be non-empty', 'non-empty'),
                                         'thinking_block': ('thinking', 'signature', 'redacted'), 'tool_pairing': ('tool_use', 'tool_result', 'tool use'),
                                         'role_order': ('alternate', 'roles', 'first message')}.items() if any(term in message for term in terms)]
    return {'headers': safe, 'error_fields': fields, 'message_hints': hints}


def request_shape(body):
    """Structure of a rejected Messages request (counts and types only, never text), for diagnosing 400s."""
    messages = body.get('messages') if isinstance(body.get('messages'), list) else []

    def kinds(message):
        content = message.get('content')
        return [b.get('type') for b in content if isinstance(b, dict)][:8] if isinstance(content, list) else ['text' if content else 'empty']
    return {'messages': len(messages), 'last_roles': [m.get('role') for m in messages[-4:] if isinstance(m, dict)],
            'last_kinds': [kinds(m) for m in messages[-4:] if isinstance(m, dict)],
            'empty_messages': sum(1 for m in messages if isinstance(m, dict) and not m.get('content')),
            'request_bytes': len(json.dumps(body, ensure_ascii=False).encode())}


TRANSIENT_AUTH = (b'too many clients', b'Error in connector')


def open_upstream(opener, req, attempts=4, wait=time.sleep):
    """Retry a provider's transient auth-database 401 before any response byte is forwarded."""
    for attempt in range(attempts):
        # A model can send nothing for minutes while thinking; the coordinator stall watch is 600 s.
        try:
            return opener.open(req, timeout=600)
        except urllib.error.HTTPError as error:
            if error.code != 401 or attempt == attempts - 1:
                raise
            body = error.read(65536)
            if not any(term in body for term in TRANSIENT_AUTH):
                raise urllib.error.HTTPError(error.url, error.code, error.msg, error.headers, io.BytesIO(body))
            wait(2 ** attempt)


def upstream_request(config, keys, model, operation, body, beta=None):
    provider_name = model['provider']
    provider = config['providers'][provider_name]
    key = keys[provider_name]
    headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream' if body.get('stream') else 'application/json'}
    if provider['auth'] == 'x-api-key':
        headers['x-api-key'] = key
    else:
        headers['Authorization'] = 'Bearer ' + key
    if operation == 'messages':
        headers['anthropic-version'] = '2023-06-01'
        if beta:
            headers['anthropic-beta'] = beta
    return urllib.request.Request(provider['base_url'] + '/' + operation, data=json.dumps(body).encode(), headers=headers)


def read_keys(config):
    keys = {}
    for name, provider in config['providers'].items():
        path = Path(provider['key_file'])
        if not path.is_file():
            continue
        key = path.read_text().strip()
        if not key or '\n' in key:
            raise ValueError(f'Key file for provider {name} must hold exactly one line')
        keys[name] = key
    return keys


class Gateway:
    def __init__(self, root, config):
        self.root = Path(root)
        self.ledger = Ledger(root, config)
        self.ledger.invalidate_identities()
        keys = read_keys(config)
        ledger = self.ledger

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                request, token, body, operation, started = None, '', {}, '', False
                try:
                    # Some clients add a query (e.g. /v1/messages?beta=true); it is never forwarded.
                    path = self.path.split('?', 1)[0]
                    operation = path.removeprefix('/v1/')
                    try:
                        size = int(self.headers.get('Content-Length', '0'))
                    except ValueError:
                        size = -1
                    # Read the declared body (bounded) before any rejection, so the client gets the error reply.
                    raw = self.rfile.read(min(max(size, 0), MAX_BODY))
                    if operation not in OPERATIONS:
                        raise ValueError('Only Responses, Responses compaction and Messages are supported')
                    if not 0 < size <= MAX_BODY:
                        raise ValueError('Invalid request body size')
                    body = json.loads(raw)
                    if operation == 'messages':
                        apply_cache_ttl(body, config['gateway']['anthropic_cache_ttl'])
                    token = self.headers.get('Authorization', '').removeprefix('Bearer ') or self.headers.get('x-api-key', '')
                    request = ledger.admit(token, body, operation)
                    model = model_by_id(config, body.get('model'))
                    if model['provider'] not in keys:
                        raise RuntimeError('No key file for provider ' + model['provider'])
                    req = upstream_request(config, keys, model, operation, body, self.headers.get('anthropic-beta'))
                    # Never forward untrusted request headers, credentials or query strings. Redirects are refused:
                    # urllib would resend the provider key to the new location. Proxy settings (HTTPS_PROXY) apply.
                    opener = urllib.request.build_opener(NoRedirect)
                    with open_upstream(opener, req) as response:
                        started = True
                        self.send_response(response.status)
                        self.send_header('Content-Type', response.headers.get('Content-Type', 'application/json'))
                        self.send_header('Connection', 'close')
                        self.end_headers()
                        if body.get('stream'):
                            message_usage = {}
                            for line in response:
                                if line.startswith(b'data: '):
                                    try:
                                        event = json.loads(line[6:])
                                        if operation == 'messages':
                                            if event.get('type') == 'message_start':
                                                message_usage.update(event.get('message', {}).get('usage', {}))
                                            elif event.get('type') == 'message_delta':
                                                message_usage.update(event.get('usage', {}))
                                            elif event.get('type') == 'message_stop':
                                                ledger.settle(request, anthropic_usage(message_usage))
                                        if event.get('type') in ('response.completed', 'response.incomplete'):
                                            ledger.settle(request, event.get('response', {}).get('usage'))
                                    except (ValueError, TypeError):
                                        pass
                                self.wfile.write(line)
                                self.wfile.flush()
                        else:
                            payload = response.read()
                            usage = json.loads(payload).get('usage')
                            ledger.settle(request, anthropic_usage(usage) if operation == 'messages' else usage)
                            self.wfile.write(payload)
                except urllib.error.HTTPError as error:
                    ledger.provider_error(request, error.code)
                    # Preserve the provider status and code for the agent's own handling; never echo raw bodies.
                    code = 'provider_http_error'
                    metadata = error_metadata(error.headers, {})
                    try:
                        payload = json.loads(error.read(65536))
                        metadata = error_metadata(error.headers, payload)
                        proposed = payload.get('error', {}).get('code')
                        if isinstance(proposed, str) and len(proposed) < 80 and all(c.isalnum() or c == '_' for c in proposed):
                            code = proposed
                    except (ValueError, TypeError, AttributeError):
                        pass
                    metadata['request_limits'] = {k: body[k] for k in ('max_tokens', 'max_output_tokens') if isinstance(body.get(k), int)}
                    if error.code == 400 and operation == 'messages':
                        metadata['request_shape'] = request_shape(body)
                    with ledger.db() as c:
                        c.execute('INSERT INTO provider_error_details VALUES(?,?,?,?)', (request, error.code, time.time(), json.dumps(metadata)))
                    self.send_response(error.code)
                    self.send_header('Content-Type', 'application/json')
                    for k, v in metadata['headers'].items():
                        if k in ('retry-after', 'retry-after-ms'):
                            self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(json.dumps({'error': {'code': code, 'message': 'Provider rejected request; ' + code}}).encode())
                except Exception as error:
                    if request is None:
                        status, reason = ledger.reject(token, error)
                        with (Path(root) / 'control' / 'admission-errors.jsonl').open('a') as log:
                            log.write(json.dumps({'time': time.time(), 'error_type': type(error).__name__, 'reason': reason,
                                                  'detail': str(error)[:300] if isinstance(error, (ValueError, PermissionError, RuntimeError)) else ''}) + '\n')
                        self.send_response(status)
                        self.send_header('Content-Type', 'application/json')
                        self.end_headers()
                        self.wfile.write(json.dumps({'error': {'code': reason, 'type': 'swarm_admission_error',
                                                               'message': reason + '; rejected locally before provider forwarding.'}}).encode())
                    else:
                        # Transport failure after admission: record the type only, so stalls stay diagnosable.
                        try:
                            with ledger.db() as c:
                                c.execute('INSERT INTO provider_error_details VALUES(?,?,?,?)', (request, 0, time.time(), json.dumps({'transport_error': type(error).__name__})))
                        except Exception:
                            pass
                        if not started:
                            ledger.provider_error(request, 502)
                            self.send_response(502)
                            self.send_header('Content-Type', 'application/json')
                            self.end_headers()
                            self.wfile.write(json.dumps({'error': {'code': 'gateway_upstream_unavailable', 'type': 'swarm_gateway_error',
                                                                   'message': f'Could not reach the provider: {type(error).__name__}'}}).encode())
                finally:
                    self.close_connection = True

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.url = f'http://127.0.0.1:{self.server.server_port}/v1'
        # The Unix socket serves the bubblewrap bridge; plain subprocesses use the loopback port.
        self.socket_path = socket_dir(self.root) / SOCKET
        self.socket_path.unlink(missing_ok=True)

        class UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True
        self.unix_server = UnixServer(str(self.socket_path), Handler)
        self.unix_thread = threading.Thread(target=self.unix_server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        self.unix_thread.start()

    def close(self):
        self.ledger.invalidate_identities()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.unix_server.shutdown()
        self.unix_server.server_close()
        self.unix_thread.join(timeout=5)
        self.socket_path.unlink(missing_ok=True)
