#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import json
import os
import queue
import signal
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

from studio.chain import Chain, text
from studio.common import PLUGIN, Cancelled, StudioError, check_cancelled
from studio.discovery import discover
from studio.engines import Engines, SCHEMAS
from studio.links import save_link, saved_status


VERSION = '0.1.0'
PROTOCOLS = ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25')
ROOTS_ID = 'sol-studio:roots'
MAX_LINE = 1024 * 1024
OUTPUT_LOCK = threading.Lock()
STRING = {'type': 'string', 'minLength': 1, 'maxLength': 4096}
BOOL = {'type': 'boolean'}
PATHS = {'type': 'array', 'items': STRING, 'maxItems': 64}
PREVIEWS = {**PATHS, 'minItems': 1, 'maxItems': 8}
ENGINE_NAMES = {schema['name'] for schema in SCHEMAS}


def tool(name, description, properties, required=()):
    return {'name': name, 'description': description,
            'inputSchema': {'type': 'object', 'properties': properties,
                            'required': list(required), 'additionalProperties': False}}


TOOLS = {entry['name']: entry for entry in [
    tool('find_skills', 'Discover installed and project skills by task, or resolve an exact list of names/paths.',
         {'query': {'type': 'string', 'maxLength': 4096}, 'names': {**PATHS, 'minItems': 1}, 'workspace': STRING}),
    tool('chain_start', 'Link and RUN a trusted workspace build script after user confirmation. Rewrites no source files itself.',
         {'build': STRING, 'watch': PATHS, 'preview': {'anyOf': [STRING, PREVIEWS]}, 'workspace': STRING,
          'timeout_s': {'type': 'number', 'minimum': 0.1, 'maximum': 300, 'default': 45}}, ('build', 'watch', 'preview')),
    tool('look', 'Return the linked preview. RUN the linked build if tracked content changes or force is true.',
         {'view': STRING, 'force': BOOL, 'workspace': STRING}),
    tool('chain_status', 'Show the active chain or saved workspace settings without running it.',
         {'workspace': STRING}), *SCHEMAS,
]}


def valid(value, schema):
    if 'anyOf' in schema:
        return any(valid(value, choice) for choice in schema['anyOf'])
    kinds = {'string': lambda: isinstance(value, str), 'array': lambda: isinstance(value, list),
             'boolean': lambda: type(value) is bool, 'number': lambda: type(value) in (int, float)}
    if not kinds[schema['type']]():
        return False
    if isinstance(value, str):
        return '\0' not in value and schema.get('minLength', 0) <= len(value) <= schema['maxLength']
    if isinstance(value, list):
        return (schema.get('minItems', 0) <= len(value) <= schema['maxItems'] and
                all(valid(item, schema['items']) for item in value))
    if type(value) in (int, float):
        return schema['minimum'] <= value <= schema['maximum']
    return True


def send(**fields):
    with OUTPUT_LOCK:
        print(json.dumps({'jsonrpc': '2.0', **fields}, ensure_ascii=True, allow_nan=False), flush=True)


def rpc_error(ident, code, message):
    send(id=ident, error={'code': code, 'message': message})


class RPCError(Exception):
    pass


class Server:
    def __init__(self):
        self.initialized = self.ready = self.client_roots = False
        self.roots = None
        self.waiting_for_roots = threading.Event()
        self.roots_ready = threading.Event()
        self.roots_lock = threading.Lock()
        self.chain = None
        self.last_workspace = None
        self.client = None
        self.engines = Engines()
        self.calls = queue.Queue()
        self.status_calls = queue.Queue()
        self.jobs = {}
        self.jobs_lock = threading.Lock()
        self.stopping = threading.Event()
        self.workers = [threading.Thread(target=self.work, args=(calls,))
                        for calls in (self.calls, self.status_calls)]
        for worker in self.workers:
            worker.start()

    def close(self):
        self.stopping.set()
        with self.jobs_lock:
            for cancel in self.jobs.values():
                cancel.set()
        self.calls.put(None)
        self.status_calls.put(None)
        for worker in self.workers:
            worker.join()
        self.engines.close()

    def work(self, calls):
        while not self.stopping.is_set():
            job = calls.get()
            if job is None:
                return
            ident, params, cancel = job
            try:
                check_cancelled(cancel)
                reply = {'result': self.call(params, cancel)}
            except Cancelled:
                reply = {}
            except RPCError as error:
                reply = {'error': dict(zip(('code', 'message'), error.args))}
            except (StudioError, OSError, RuntimeError, ValueError) as error:
                reply = {'result': {'content': [text(str(error))], 'isError': True}}
            except Exception as error:
                print(f'{type(error).__name__}: {error}', file=sys.stderr)
                reply = {'error': {'code': -32603, 'message': 'Internal error (see server stderr)'}}
            finally:
                with self.jobs_lock:
                    self.jobs.pop(ident, None)
            if reply and not cancel.is_set() and not self.stopping.is_set():
                try:
                    send(id=ident, **reply)
                except BrokenPipeError:
                    return

    def submit(self, ident, params):
        with self.jobs_lock:
            if ident in self.jobs or len(self.jobs) >= 32:
                raise RPCError(-32000, 'Duplicate request id or too many queued calls')
            cancel = self.jobs[ident] = threading.Event()
        calls = self.status_calls if params.get('name') == 'chain_status' else self.calls
        calls.put((ident, params, cancel))

    @staticmethod
    def project_dir():
        return (os.environ.get('CLAUDE_PROJECT_DIR') or os.environ.get('CODEX_PROJECT_DIR') or
                os.environ.get('STUDIO_WORKSPACE'))

    def workspace(self, cancel, explicit=None):
        supplied = explicit or self.project_dir()
        if supplied:
            root = Path(supplied).expanduser()
            if not root.is_absolute() and Path.cwd().resolve() == PLUGIN:
                raise StudioError('Server cwd is the plugin directory; pass an absolute workspace path.')
        else:
            with self.roots_lock:
                if self.client_roots and self.roots is None:
                    self.roots_ready.clear()
                    self.waiting_for_roots.set()
                    try:
                        send(id=ROOTS_ID, method='roots/list', params={})
                        deadline = time.monotonic() + 5
                        while not self.roots_ready.wait(.1):
                            check_cancelled(cancel)
                            if time.monotonic() >= deadline:
                                raise StudioError('Client did not answer MCP roots; pass an explicit workspace.')
                    finally:
                        self.waiting_for_roots.clear()
            roots = self.roots or []
            if len(roots) > 1:
                raise StudioError('Client reported multiple workspace roots; pass an explicit workspace.')
            root = roots[0] if roots else Path.cwd()
            if not roots and root.resolve() == PLUGIN:
                raise StudioError('Server cwd is the plugin directory; pass an absolute workspace path.')
        root = root.resolve()
        if not root.is_dir():
            raise StudioError(f'Workspace is not a directory: {root}')
        return root

    def roots_response(self, message):
        result = message.get('result')
        roots = result.get('roots', []) if isinstance(result, dict) else []
        paths = []
        for entry in roots if isinstance(roots, list) else []:
            uri = entry.get('uri') if isinstance(entry, dict) else None
            if not isinstance(uri, str):
                continue
            try:
                parsed = urlsplit(uri)
                path = Path(unquote(parsed.path))
                if parsed.scheme == 'file' and parsed.netloc in ('', 'localhost') and path.is_absolute():
                    path = path.resolve()
                    if path.is_dir() and path not in paths:
                        paths.append(path)
            except (OSError, ValueError, RuntimeError):
                continue
        self.roots = paths
        self.roots_ready.set()

    def inactive_status(self, cancel, workspace):
        try:
            root = self.workspace(cancel, workspace or self.last_workspace)
        except Cancelled:
            raise
        except StudioError as error:
            return {'active': False, 'message': f'No active chain. {error}'}
        return saved_status(root, cancel)

    def call(self, params, cancel):
        name = params.get('name')
        if not isinstance(name, str) or name not in TOOLS:
            raise RPCError(-32602, 'Unknown or missing tool name')
        if name == 'chain_start':
            self.chain = None
        args = params.get('arguments', {})
        if not isinstance(args, dict):
            raise RPCError(-32602, 'Tool arguments must be an object')
        if name in ENGINE_NAMES:
            try:
                root = self.chain.root if self.chain else (self.last_workspace or self.workspace(cancel))
            except Cancelled:
                raise
            except StudioError as error:
                raise StudioError(f'{error} Call find_skills(workspace=<absolute project path>) first.') from None
            return self.engines.call(root, name, args, cancel)
        schema = TOOLS[name]['inputSchema']
        if any(key not in args for key in schema['required']):
            raise StudioError('Missing required arguments: ' + ', '.join(key for key in schema['required'] if key not in args))
        for key, value in args.items():
            if key not in schema['properties'] or not valid(value, schema['properties'][key]):
                raise StudioError(f'Unknown or invalid argument: {key}')
        if name == 'find_skills':
            root = self.workspace(cancel, args.pop('workspace', None))
            blocks = [text(json.dumps(discover(root, client=self.client, cancel=cancel, **args), ensure_ascii=False))]
            self.last_workspace = root
        elif name == 'chain_start':
            root = self.workspace(cancel, args.pop('workspace', None))
            self.last_workspace = root
            chain = self.chain = Chain(root, **args)
            try:
                blocks = chain.look(cancel=cancel)
                check_cancelled(cancel)
            except BaseException:
                self.chain = None
                raise
            try:
                save_link(chain)
            except (OSError, RuntimeError, StudioError) as error:
                blocks.append(text(f'Linked for this session, but could not save chain settings: {error}'))
        elif name == 'look':
            workspace = args.pop('workspace', None)
            if not self.chain:
                blocks = [text(json.dumps(self.inactive_status(cancel, workspace)))]
            else:
                if workspace and self.workspace(cancel, workspace) != self.chain.root:
                    raise StudioError('The active chain is for a different workspace; call chain_start to relink.')
                blocks = self.chain.look(cancel=cancel, **args)
        else:
            chain = self.chain
            workspace = args.get('workspace')
            if chain and (workspace is None or self.workspace(cancel, workspace) == chain.root):
                status = chain.status()
            else:
                status = self.inactive_status(cancel, workspace)
            blocks = [text(json.dumps(status))]
        return {'content': blocks, 'isError': False}

    def message(self, message):
        if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
            rpc_error(None, -32600, 'Invalid Request')
            return
        ident = message.get('id')
        if ident is not None and type(ident) not in (str, int):
            rpc_error(None, -32600, 'Invalid Request id')
            return
        method = message.get('method')
        if 'method' not in message and ('result' in message or 'error' in message) and 'id' in message:
            if ident == ROOTS_ID and self.waiting_for_roots.is_set():
                self.roots_response(message)
            return
        if not isinstance(method, str):
            rpc_error(ident, -32600, 'Invalid Request method')
            return
        params = message.get('params', {})
        if 'id' not in message:
            if isinstance(params, dict) and method == 'notifications/initialized' and self.initialized:
                self.ready = True
            elif isinstance(params, dict) and method == 'notifications/roots/list_changed' and self.client_roots:
                self.roots = None
            elif isinstance(params, dict) and method == 'notifications/cancelled':
                request = params.get('requestId')
                if type(request) in (str, int):
                    with self.jobs_lock:
                        if request in self.jobs:
                            self.jobs[request].set()
            return
        try:
            if not isinstance(params, dict):
                raise RPCError(-32602, 'params must be an object')
            if method == 'initialize':
                requested = params.get('protocolVersion')
                capabilities = params.get('capabilities')
                info = params.get('clientInfo')
                if self.initialized or not isinstance(requested, str) or not isinstance(capabilities, dict) or not (
                    isinstance(info, dict) and isinstance(info.get('name'), str) and isinstance(info.get('version'), str)
                ):
                    raise RPCError(-32602, 'Invalid initialize parameters or already initialized')
                self.initialized = True
                client_name = info['name'].casefold()
                self.client = ('claude' if 'claude' in client_name or os.environ.get('SOL_STUDIO_PLUGIN_LAUNCH') == '1'
                               else ('codex' if 'codex' in client_name else None))
                self.client_roots = isinstance(capabilities.get('roots'), dict)
                result = {'protocolVersion': requested if requested in PROTOCOLS else PROTOCOLS[-1],
                          'capabilities': {'tools': {'listChanged': False}},
                          'serverInfo': {'name': 'sol-studio', 'version': VERSION}}
            elif method == 'ping':
                result = {}
            elif method not in ('tools/list', 'tools/call'):
                raise RPCError(-32601, 'Method not found')
            elif not self.ready:
                raise RPCError(-32002, 'Server not initialized')
            elif method == 'tools/list':
                result = {'tools': list(TOOLS.values())}
            else:
                self.submit(ident, params)
                return
            send(id=ident, result=result)
        except RPCError as error:
            rpc_error(ident, *error.args)


def nonfinite(value):
    raise ValueError(f'Invalid JSON number: {value}')


def main():
    server = Server()
    stream = sys.stdin.buffer
    try:
        while True:
            line = stream.readline(MAX_LINE + 1)
            if not line:
                return
            if len(line) > MAX_LINE:
                while line and not line.endswith(b'\n'):
                    line = stream.readline(MAX_LINE + 1)
                rpc_error(None, -32700, 'Message exceeds 1 MiB')
                continue
            try:
                message = json.loads(line.decode('utf-8'), parse_constant=nonfinite)
            except (ValueError, RecursionError):
                rpc_error(None, -32700, 'Parse error')
                continue
            server.message(message)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        server.close()


if __name__ == '__main__':
    if sys.version_info < (3, 9):
        sys.exit('SoL-Studio requires Python 3.9 or newer')
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    if hasattr(signal, 'SIGHUP'):
        signal.signal(signal.SIGHUP, signal.default_int_handler)
    main()
