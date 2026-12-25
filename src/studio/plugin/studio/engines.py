# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import json
import os
import select
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from studio.common import PLUGIN, StudioError, check_cancelled, chromium, data_dir, inside, kill_group, log_dir, tail


RUNTIME = PLUGIN / 'runtime'
SCHEMAS = json.loads((RUNTIME / 'schema/studio_tools.json').read_text(encoding='utf-8'))['tools']
BOOT = 'import runpy,sys; sys.path[:0]=sys.argv[1:3]; runpy.run_path(sys.argv[3],run_name="__main__")'
PYTHON_HELP = 'Set SOL_STUDIO_ENGINE_PYTHON to a Python 3.10 or newer executable (required by mcp).'


def probe(command, cwd, cancel, timeout, env=None):
    check_cancelled(cancel)
    process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    deadline = time.monotonic() + timeout
    try:
        while True:
            check_cancelled(cancel)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                stdout, stderr = process.communicate(timeout=min(remaining, .1))
                return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                pass
    finally:
        kill_group(process)
        process.stdout.close()
        process.stderr.close()


class Resident:
    def __init__(self, root, data, env, python, cancel):
        check_cancelled(cancel)
        self.sequence = 0
        self.log = log_dir(root) / 'core.log'
        env.update(STUDIO_WORKSPACE=str(root), STUDIO_EVIDENCE_DIR=str(self.log.parent),
                   STUDIO_ENGINE_PYTHONPATH=str(data / 'python'), TMPDIR=str(self.log.parent),
                   PYTHONDONTWRITEBYTECODE='1')
        server = RUNTIME / 'server'
        with self.log.open('wb') as output:
            self.proc = subprocess.Popen([python, '-I', '-B', '-u', '-c', BOOT, str(data / 'python'),
                                          str(server), str(server / 'studio_mcp.py')], cwd=root, env=env,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=output,
                                         start_new_session=True)
        self.buffer = bytearray()
        try:
            os.set_blocking(self.proc.stdin.fileno(), False)
            reply = self.request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                                'clientInfo': {'name': 'sol-studio-proxy', 'version': '0.1.0'}}, 12, cancel)
            if 'result' not in reply:
                raise StudioError(f'Core initialization failed: {reply}')
            self.write({'method': 'notifications/initialized'}, time.monotonic() + 2, cancel)
        except BaseException:
            self.close()
            raise

    def write(self, message, deadline, cancel):
        data = memoryview((json.dumps({'jsonrpc': '2.0', **message}) + '\n').encode())
        descriptor = self.proc.stdin.fileno()
        while data:
            check_cancelled(cancel)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StudioError('Timed out writing to the resident runtime')
            if select.select([], [descriptor], [], min(remaining, .1))[1]:
                data = data[os.write(descriptor, data):]

    def request(self, method, params, timeout, cancel):
        check_cancelled(cancel)
        self.sequence += 1
        deadline = time.monotonic() + timeout
        self.write({'id': self.sequence, 'method': method, 'params': params}, deadline, cancel)
        while True:
            check_cancelled(cancel)
            line, separator, rest = self.buffer.partition(b'\n')
            if separator:
                self.buffer = rest
                reply = json.loads(line)
                if reply.get('id') == self.sequence:
                    return reply
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StudioError(f'Resident runtime timed out after {timeout}s')
            if not select.select([self.proc.stdout], [], [], min(remaining, .1))[0]:
                continue
            chunk = os.read(self.proc.stdout.fileno(), 65536)
            if not chunk:
                raise StudioError('Resident runtime exited: ' + tail(self.log))
            self.buffer.extend(chunk)
            if len(self.buffer) > 24 * 1024 * 1024:
                raise StudioError('Resident runtime response exceeded 24 MiB')

    def close(self):
        kill_group(self.proc)
        self.proc.stdin.close()
        self.proc.stdout.close()


class Engines:
    def __init__(self):
        self.sessions = {}
        self.key = None

    def close(self):
        for session in self.sessions.values():
            session.close()
        self.sessions.clear()
        self.key = None

    @staticmethod
    def prepare(name, cancel):
        data = data_dir()
        env = os.environ.copy()
        override = env.get('SOL_STUDIO_ENGINE_PYTHON')
        python = shutil.which(os.path.expanduser(override)) if override else sys.executable
        if not python:
            raise StudioError('Engine Python executable not found. ' + PYTHON_HELP)
        python = os.path.abspath(python)
        try:
            check = probe([python, '-I', '-B', '-c', 'import sys; sys.exit(sys.version_info < (3, 10))'],
                          RUNTIME, cancel, 5)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise StudioError(f'Cannot run engine Python {python}: {error}. ' + PYTHON_HELP) from None
        if check.returncode:
            raise StudioError(f'Engine Python {python} did not pass the Python >= 3.10 check. ' + PYTHON_HELP)
        if name == 'blender':
            blender = shutil.which(env.get('STUDIO_BLENDER') or 'blender')
            if not blender:
                raise StudioError('Blender 4.5 is missing. Install Blender 4.5 on PATH or set STUDIO_BLENDER to its executable.')
            env['STUDIO_BLENDER'] = blender
        elif name == 'web':
            node = shutil.which(env.get('STUDIO_NODE') or 'node')
            if not node:
                raise StudioError('Node.js is missing. Install Node.js 20+ on PATH or set STUDIO_NODE to its executable.')
            env['STUDIO_NODE'] = node
            env['NODE_PATH'] = os.pathsep.join(filter(None, (str(data / 'node_modules'), env.get('NODE_PATH'))))
            env.setdefault('PLAYWRIGHT_BROWSERS_PATH', str(data / 'browsers'))
            module = env.get('STUDIO_PW_MODULE') or env.get('PW_MODULE') or 'playwright'
            check = probe([node, '-e', 'console.log(require(process.argv[1]).chromium.executablePath())', module],
                          RUNTIME, cancel, 8, env)
            if check.returncode:
                raise StudioError('Node Playwright is missing or broken. Install it with: npm install --prefix '
                                  f'{shlex.quote(str(data))} playwright')
            chrome = chromium()
            if chrome:
                env['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH'] = chrome
            elif not Path(check.stdout.strip()).is_file():
                raise StudioError('Chromium is missing. Install Chrome/Chromium or run: '
                                  f'PLAYWRIGHT_BROWSERS_PATH={shlex.quote(env["PLAYWRIGHT_BROWSERS_PATH"])} '
                                  f'{shlex.quote(str(data / "node_modules/.bin/playwright"))} install chromium')
        packages = ['anyio', 'jsonschema', 'mcp>=1.9,<2', 'Pillow']
        imports = 'anyio,jsonschema,mcp,PIL.Image'
        if name == 'mujoco':
            packages.extend(['mujoco', 'numpy'])
            imports += ',mujoco,numpy'
        target = str(data / 'python')
        check = probe([python, '-I', '-B', '-c',
                       f'import sys; sys.path.insert(0, sys.argv[1]); import {imports}', target], RUNTIME, cancel, 10)
        if check.returncode:
            command = shlex.join([python, '-m', 'pip', 'install', '--upgrade', '--target', target, *packages])
            detail = check.stderr.strip().splitlines()[-1:]
            raise StudioError(f'{name} Python dependencies unavailable ({" ".join(detail)}). Install with: {command}. '
                              'To choose another interpreter: ' + PYTHON_HELP)
        return data, env, python

    def call(self, root, name, args, cancel):
        if os.name != 'posix':
            raise StudioError('Resident engines require a POSIX host')
        for key in {'blender': ('file',), 'mujoco': ('model',), 'web': ('path',)}[name]:
            if isinstance(args.get(key), str) and args[key]:
                inside(root, args[key])
        if name == 'blender' and isinstance(args.get('look'), dict):
            camera = args['look'].get('camera')
            if isinstance(camera, str) and camera.lower().endswith('.json'):
                inside(root, camera)
        if self.key != root:
            self.close()
            self.key = root
        session = self.sessions.get(name)
        try:
            if session is None or session.proc.poll() is not None:
                if session is not None:
                    self.sessions.pop(name).close()
                    session = None
                data, env, python = self.prepare(name, cancel)
                session = self.sessions[name] = Resident(root, data, env, python, cancel)
            reply = session.request('tools/call', {'name': name, 'arguments': args}, 120, cancel)
        except (OSError, ValueError, StudioError, subprocess.TimeoutExpired) as error:
            log = session.log if session else None
            if session:
                self.sessions.pop(name).close()
            raise StudioError(f'{name}: {error}' + (f'\n{tail(log)}' if log else '')) from None
        if 'error' in reply:
            raise StudioError(f'{name}: {reply["error"].get("message", "runtime error")}')
        return reply['result']
