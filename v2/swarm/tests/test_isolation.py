# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Actor boundary (isolation.py): mode "none", the bubblewrap command line, and the model-only network bridge.

The bubblewrap command line is checked with bwrap mocked; the real boundary test needs Linux with bwrap and
is skipped elsewhere. The bridge itself is plain TCP-to-Unix-socket relaying and runs on any platform.
"""
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers
from sol_pi_swarm import isolation
from sol_pi_swarm.isolation import ENV_NAMES, bridge, wrap

ISOLATION_SCRIPT = helpers.REPO / 'sol_pi_swarm' / 'isolation.py'


def which_bwrap_only(name):
    return '/usr/bin/bwrap' if name == 'bwrap' else None


def free_port():
    probe = socket.socket()
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


class FakeGatewaySocket:
    """A Unix socket that answers every HTTP request with GATEWAY."""

    def __init__(self, folder):
        self.path = str(Path(folder) / 'g.sock')

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.recv(65536)
                self.request.sendall(b'HTTP/1.0 200 OK\r\nContent-Length: 7\r\n\r\nGATEWAY')
        self.server = socketserver.UnixStreamServer(self.path, Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class WrapCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.reference = self.base / 'workspace'
        self.reference.mkdir()
        self.toolchain = self.base / 'toolchain'
        self.toolchain.mkdir()
        self.sol_pi = self.base / 'sol-pi'
        self.sol_pi.mkdir()
        self.sockets = Path(tempfile.mkdtemp(prefix='swarm-sock-', dir='/tmp')).resolve()
        self.addCleanup(shutil.rmtree, self.sockets, True)
        self.gateway = {'url': 'http://127.0.0.1:4100/v1', 'socket': str(self.sockets / 'model-gateway.sock')}
        # An absolute agent command, so the test does not depend on what is installed on this machine.
        self.pi = self.toolchain / 'bin' / 'pi'
        self.pi.parent.mkdir()
        self.pi.write_text('#!/bin/sh\n')
        self.pi.chmod(0o755)

    def run_dir(self, isolation_cfg=None, mode='bubblewrap'):
        cfg = {'isolation': {'mode': mode, 'readonly_paths': [str(self.reference)], 'runtime_paths': [str(self.toolchain)],
                             'environment': {'PATH': '/usr/bin:/bin', 'CARGO_HOME': '/cache/cargo'}, **(isolation_cfg or {})},
               'runtime': {'pi': {'sol_pi_path': str(self.sol_pi)}}}
        root = helpers.make_run(self.base / mode, cfg, repo=False)
        for name in ('main', 'harness'):
            (root / name).mkdir(exist_ok=True)
        (root / 'harness' / 'sol_pi_swarm').mkdir(exist_ok=True)
        return root, helpers.load_config(root)

    def wrapped(self, isolation_cfg=None, env=None):
        root, config = self.run_dir(isolation_cfg)
        env = {'PATH': '/x', 'ANTHROPIC_API_KEY': 'provider-key', 'SSH_AUTH_SOCK': '/tmp/agent', 'SWARM_ROOT': str(root),
               'SWARM_MODEL_TOKEN': 'gateway-token', 'SWARM_WORKER': 'w00', **(env or {})}
        with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
            args, clean = wrap([str(self.pi), '--print'], root, config, env, root / 'main', self.gateway)
        return root, args, clean


class ModeNone(WrapCase):
    def test_none_runs_the_command_unchanged(self):
        root, config = self.run_dir(mode='none')
        env = {'A': '1', 'ANTHROPIC_API_KEY': 'k'}
        command = ['pi', '--print']
        self.assertEqual(wrap(command, root, config, env, root / 'main', {}), (command, env))

    def test_working_directory_must_be_inside_the_run(self):
        root, config = self.run_dir(mode='none')
        with self.assertRaisesRegex(ValueError, 'inside the run'):
            wrap(['true'], root, config, {}, self.base, {})
        root, config = self.run_dir()
        with self.assertRaisesRegex(ValueError, 'inside the run'):
            wrap(['true'], root, config, {}, '/tmp', self.gateway)


class Bubblewrap(WrapCase):
    def test_never_falls_back_when_the_boundary_is_unavailable(self):
        root, config = self.run_dir()
        with patch.object(isolation, 'available', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'bwrap'):
                wrap(['true'], root, config, {}, root / 'main', self.gateway)
        if not (sys.platform == 'linux' and shutil.which('bwrap')):
            self.assertFalse(isolation.available())

    def test_mounts_environment_and_bridge(self):
        root, args, env = self.wrapped()
        joined = ' '.join(args)
        self.assertEqual(args[0], '/usr/bin/bwrap')
        for flag in ('--unshare-all', '--die-with-parent', '--new-session', '--clearenv'):
            self.assertIn(flag, args)
        for path in (self.reference, self.toolchain, self.sol_pi):
            self.assertIn(f'--ro-bind {path} {path}', joined)
        self.assertIn(f'--bind {root} {root}', joined)
        self.assertIn(f'--ro-bind {root / "harness"} {root / "harness"}', joined)
        self.assertIn(f'--ro-bind {root / "run.json"} {root / "run.json"}', joined)
        self.assertIn(f'--bind {self.sockets} {self.sockets}', joined)
        self.assertIn(f'--chdir {root / "main"}', joined)
        self.assertNotIn('--share-net', args)
        # Only the allowlisted environment survives; credentials and agent sockets do not.
        self.assertIn('/usr/bin', env['PATH'].split(':'))
        self.assertEqual(env['CARGO_HOME'], '/cache/cargo')
        self.assertEqual(env['SWARM_MODEL_TOKEN'], 'gateway-token')
        self.assertEqual(env['HOME'], str(root / 'isolated-home'))
        self.assertTrue((root / 'isolated-home').is_dir())
        self.assertEqual((env['NO_PROXY'], env['USER']), ('*', 'swarm'))
        self.assertNotIn('ANTHROPIC_API_KEY', env)
        self.assertNotIn('SSH_AUTH_SOCK', env)
        self.assertTrue(set(env) <= ENV_NAMES | {'CARGO_HOME', 'HOME', 'USER', 'LOGNAME', 'NO_PROXY', 'no_proxy'})
        self.assertNotIn('provider-key', joined)
        # Without network sharing the actor reaches only the gateway, through the bridge.
        tail = args[args.index('--') + 1:]
        self.assertEqual(tail[1:], [str(root / 'harness' / 'sol_pi_swarm' / 'isolation.py'), 'bridge', self.gateway['socket'], '4100', '--', str(self.pi), '--print'])

    def test_shared_network_needs_no_bridge(self):
        _, args, env = self.wrapped({'share_network': True})
        self.assertIn('--share-net', args)
        self.assertNotIn('bridge', args)
        self.assertEqual(args[-3:], ['--', str(self.pi), '--print'])
        self.assertEqual(env['NO_PROXY'], 'localhost,127.0.0.1,::1')
        if Path('/etc/resolv.conf').exists():
            self.assertIn('/etc/resolv.conf', args)

    def test_resources_are_read_only_when_present(self):
        root, config = self.run_dir()
        (root / 'resources').mkdir()
        with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
            args, _ = wrap(['pi'], root, config, {}, root / 'main', self.gateway)
        self.assertIn(f'--ro-bind {root / "resources"} {root / "resources"}', ' '.join(args))

    def test_read_only_mounts_must_be_directories_unrelated_to_the_run(self):
        for bad in (lambda root: root / 'main', lambda root: self.base, lambda root: self.base / 'missing'):
            root, config = self.run_dir()
            config['isolation']['readonly_paths'] = [str(bad(root))]
            with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
                with self.assertRaisesRegex(ValueError, 'unrelated to the run'):
                    wrap(['pi'], root, config, {}, root / 'main', self.gateway)

    def test_gateway_socket_is_required(self):
        root, config = self.run_dir()
        for gateway in ({}, {'url': 'http://127.0.0.1:1/v1', 'socket': '/g.sock'}):
            with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
                with self.assertRaisesRegex(RuntimeError, 'socket is missing'):
                    wrap(['pi'], root, config, {}, root / 'main', gateway)

    def test_tool_mounts_use_package_or_prefix_directories(self):
        root, config = self.run_dir()
        prefix = self.base / 'opt' / 'node'
        (prefix / 'bin').mkdir(parents=True)
        package = self.base / 'lib' / 'node_modules' / 'pi'
        (package / 'dist').mkdir(parents=True)
        (package / 'package.json').write_text('{}')
        found = {'node': prefix / 'bin' / 'node', 'pi': package / 'dist' / 'cli.js', 'git': Path('/usr/bin/git')}
        with patch.object(isolation.shutil, 'which', side_effect=lambda name: str(found[name]) if name in found else None):
            mounts = isolation.tool_mounts(config)
        self.assertIn(prefix, mounts)                     # bin/node -> the installation prefix
        self.assertIn(self.base / 'lib', mounts)          # a package inside node_modules -> the directory holding node_modules
        self.assertNotIn(package, mounts)                 # nested mounts are dropped
        self.assertNotIn(Path('/usr'), mounts)            # system directories are bound separately
        self.assertIn(self.sol_pi, mounts)


class BubblewrapCommandLookup(WrapCase):
    # Regression: a command not found on the supervisor PATH keeps its bare name.
    def test_unresolvable_command_name_is_left_to_the_sandbox_path(self):
        root, config = self.run_dir()
        with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
            args, _ = wrap(['pi', '--print'], root, config, {}, root / 'main', self.gateway)
        self.assertEqual(args[-2:], ['pi', '--print'])

    def test_configured_path_comes_before_the_harness_tools(self):
        root, config = self.run_dir({'environment': {'PATH': '/image/python/bin:/usr/local/bin'}})
        with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
            _, env = wrap([str(self.pi)], root, config, {'PATH': '/supervisor/bin'}, root / 'main', self.gateway)
        self.assertEqual(env['PATH'].split(':')[:2], ['/image/python/bin', '/usr/local/bin'])
        self.assertIn('SWARM_MODEL_HANDOFF_FILE', ENV_NAMES)
        # The team-updates extension reads its inbox path from this; without it, pushes never reach a sandboxed worker.
        self.assertIn('SWARM_INBOX_FILE', ENV_NAMES)

    def test_writable_mounts_are_bound_and_checked(self):
        cache = self.base / 'cargo'
        cache.mkdir()
        root, config = self.run_dir({'writable_paths': [str(cache)]})
        with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
            args, _ = wrap([str(self.pi)], root, config, {}, root / 'main', self.gateway)
        self.assertIn(f'--bind {cache} {cache}', ' '.join(args))
        self.assertNotIn(f'--ro-bind {cache} {cache}', ' '.join(args))
        for bad in (lambda root: root / 'main', lambda root: self.base, lambda root: self.reference, lambda root: self.base / 'missing'):
            root, config = self.run_dir({'writable_paths': [str(bad(root))]})
            with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
                with self.assertRaisesRegex(ValueError, 'Writable mount'):
                    wrap([str(self.pi)], root, config, {}, root / 'main', self.gateway)

    # Regression: a PATH set in [isolation.environment] is kept inside the sandbox.
    def test_configured_environment_path_is_kept(self):
        root, config = self.run_dir({'environment': {'PATH': '/opt/toolchain/bin'}})
        with patch.object(isolation, 'available', return_value=True), patch.object(isolation.shutil, 'which', side_effect=which_bwrap_only):
            _, env = wrap([str(self.pi)], root, config, {'PATH': '/supervisor/bin'}, root / 'main', self.gateway)
        self.assertIn('/opt/toolchain/bin', env['PATH'].split(':'))


class Bridge(unittest.TestCase):
    def setUp(self):
        self.sockets = Path(tempfile.mkdtemp(prefix='swarm-bridge-', dir='/tmp'))
        self.addCleanup(shutil.rmtree, self.sockets, True)
        self.gateway = FakeGatewaySocket(self.sockets)
        self.addCleanup(self.gateway.close)
        self.port = free_port()
        self.client = (f"import urllib.request\n"
                       f"assert urllib.request.urlopen('http://127.0.0.1:{self.port}/v1/responses', timeout=10).read() == b'GATEWAY'\n")

    def test_loopback_port_relays_to_the_gateway_socket(self):
        code = bridge(self.gateway.path, self.port, [sys.executable, '-c', self.client])
        self.assertEqual(code, 0)

    def test_command_exit_status_is_returned(self):
        self.assertEqual(bridge(self.gateway.path, self.port, [sys.executable, '-c', 'raise SystemExit(3)']), 3)

    def test_script_runs_standalone_without_the_package(self):
        env = {k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}
        result = subprocess.run([sys.executable, '-I', str(ISOLATION_SCRIPT), 'bridge', self.gateway.path, str(self.port), '--',
                                 sys.executable, '-c', self.client], capture_output=True, text=True, timeout=60, env=env, cwd='/')
        self.assertEqual(result.returncode, 0, result.stderr)
        bad = subprocess.run([sys.executable, '-I', str(ISOLATION_SCRIPT), 'bridge', self.gateway.path], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn('Expected bridge SOCKET PORT -- COMMAND', bad.stderr)


def bubblewrap_works():
    """bwrap installed and able to create namespaces (CI hosts may restrict unprivileged user namespaces)."""
    if sys.platform != 'linux' or not shutil.which('bwrap'):
        return False
    return subprocess.run(['bwrap', '--ro-bind', '/', '/', '--unshare-all', '--', 'true'], capture_output=True, timeout=30).returncode == 0


@unittest.skipUnless(bubblewrap_works(), 'requires Linux bubblewrap that can create namespaces')
class RealBoundary(unittest.TestCase):
    def test_real_boundary_denies_history_escape_and_host_network(self):
        with tempfile.TemporaryDirectory(prefix='swarm-boundary-') as folder:
            base = Path(folder)
            runtime = base / 'runtime-smoke'
            runtime.mkdir()
            python = '/usr/bin/python3' if Path('/usr/bin/python3').exists() else sys.executable
            root = helpers.make_run(base, {'isolation': {'mode': 'bubblewrap', 'runtime_paths': [str(runtime)], 'python': python},
                                           'runtime': {'pi': {'sol_pi': False}}}, repo=False)
            config = helpers.load_config(root)
            (root / 'main').mkdir()
            (root / 'harness/sol_pi_swarm').mkdir(parents=True)
            shutil.copy2(ISOLATION_SCRIPT, root / 'harness/sol_pi_swarm/isolation.py')
            history = base / 'previous-experiment.txt'
            history.write_text('HISTORY_SECRET')
            (root / 'main/escape').symlink_to(history)
            (root / 'main/current').write_text('CURRENT_RUN')
            (runtime / 'tool.txt').write_text('RUNTIME')
            sockets = Path(tempfile.mkdtemp(prefix='swarm-sock-', dir='/tmp'))
            gateway = FakeGatewaySocket(sockets)
            # The host listener is deliberately reachable only outside the new network namespace.
            host = socket.socket()
            host.bind(('127.0.0.1', 0))
            host.listen()
            host_port = host.getsockname()[1]
            port = free_port()
            code = '''import os,json,socket,subprocess,urllib.request
from pathlib import Path
history=Path(HISTORY)
assert Path('current').read_text()=='CURRENT_RUN'
assert Path(RUNTIME+'/tool.txt').read_text()=='RUNTIME'
for path in [history,Path('escape'),Path('/proc/1/root')/str(history).lstrip('/')]:
 try:path.read_text()
 except (FileNotFoundError,PermissionError):pass
 else:raise AssertionError('Historical path readable: '+str(path))
assert subprocess.run(['/bin/cat',str(history)],capture_output=True).returncode!=0
for path in [Path(RUNTIME+'/new'),Path(HARNESS+'/changed'),Path(RUNJSON)]:
 try:path.write_text('bad')
 except OSError:pass
 else:raise AssertionError('Protected mount writable')
assert 'SSH_AUTH_SOCK' not in os.environ and 'AWS_SECRET_ACCESS_KEY' not in os.environ
try:socket.create_connection(('127.0.0.1',HOST_PORT),timeout=1)
except OSError:pass
else:raise AssertionError('Host network accessible')
assert urllib.request.urlopen('http://127.0.0.1:'+str(PORT)+'/v1/responses').read()==b'GATEWAY'
print(json.dumps({'gateway_works':True}))
'''
            prefix = (f'HISTORY={str(history)!r}\nRUNTIME={str(runtime)!r}\nHARNESS={str(root / "harness")!r}\n'
                      f'RUNJSON={str(root / "run.json")!r}\nHOST_PORT={host_port}\nPORT={port}\n')
            env = {**os.environ, 'AWS_SECRET_ACCESS_KEY': 'FAKE_SENTINEL', 'SSH_AUTH_SOCK': '/tmp/not-visible', 'SWARM_ROOT': str(root)}
            try:
                command, clean = wrap([python, '-c', prefix + code], root, config, env, root / 'main',
                                      {'url': f'http://127.0.0.1:{port}/v1', 'socket': gateway.path})
                result = subprocess.run(command, env=clean, cwd=root / 'main', capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(json.loads(result.stdout)['gateway_works'])
            finally:
                gateway.close()
                host.close()
                shutil.rmtree(sockets, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
