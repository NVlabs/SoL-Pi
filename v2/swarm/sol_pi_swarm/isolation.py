# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Actor boundary. Mode "none" runs actors as plain subprocesses; "bubblewrap" (Linux) runs each
actor in fresh namespaces with explicit mounts and a model-only network bridge.

In both modes the supervisor and the credential-bearing gateway stay outside, and actors receive
only a short-lived gateway token. Bubblewrap additionally denies the host filesystem outside the
current run and the network; it is not actor-to-actor isolation inside the deliberately shared run.

This file has no package imports: inside the sandbox it also runs as the network bridge script.
"""
import selectors
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import urlparse

SYSTEM_DIRS = ('/usr', '/bin', '/sbin', '/lib', '/lib64')
SYSTEM_FILES = ('/etc/ld.so.cache', '/etc/localtime', '/etc/passwd', '/etc/group', '/etc/nsswitch.conf', '/etc/hosts')
ENV_NAMES = {'PYTHONDONTWRITEBYTECODE', 'PATH', 'TMPDIR', 'XDG_CACHE_HOME', 'CODEX_HOME', 'PI_CODING_AGENT_DIR', 'PI_TELEMETRY',
             'OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'LANG', 'LC_ALL',
             'SWARM_ROOT', 'SWARM_ROLE', 'SWARM_WORKER', 'SWARM_TASK_ID', 'SWARM_ACTOR_GENERATION', 'SWARM_MODEL_TOKEN',
             'SWARM_LINE', 'SWARM_COORDINATOR_OBSERVE_LIMIT', 'SWARM_MODEL_HANDOFF_FILE', 'SWARM_INBOX_FILE'}
BOUNDARY = 'linux-namespaces-v1'


def available():
    return sys.platform == 'linux' and shutil.which('bwrap') is not None


def _system(path):
    return any(path == Path(d) or Path(d) in path.parents for d in SYSTEM_DIRS)


def _python(config):
    return config.get('harness_python') or config['isolation'].get('python') or sys.executable


def _tools(config):
    """Real paths of the executables actors run (symlinks resolved; their targets must be mounted)."""
    found = []
    names = [config['runtimes']['pi']['executable'], 'node', 'git', _python(config)]
    if config['coordinator'].get('runtime') == 'codex' and config['runtimes'].get('codex', {}).get('executable'):
        names.append(config['runtimes']['codex']['executable'])
    for name in names:
        path = shutil.which(name)
        if path:
            found.append(Path(path).resolve())
    return found


def tool_mounts(config):
    """Read-only directories that hold the tools actors run: Pi, Node, Python, git and SoL-Pi."""
    mounts = set()
    for real in _tools(config):
        if _system(real):
            continue
        if 'node_modules' in real.parts:
            # npm hoists a package's dependencies into the outermost node_modules: mount its parent.
            index = real.parts.index('node_modules')
            mounts.add(Path(*real.parts[:index]))
        else:
            mounts.add(real.parents[1])
    if config['runtimes']['pi']['sol_pi'] and config['runtimes']['pi'].get('sol_pi_path'):
        mounts.add(Path(config['runtimes']['pi']['sol_pi_path']).resolve())
    for raw in config['isolation'].get('runtime_paths', []) + config['isolation'].get('readonly_paths', []):
        mounts.add(Path(raw).resolve())
    # Drop mounts nested inside another mount.
    return sorted(m for m in mounts if not any(o != m and m.is_relative_to(o) for o in mounts))


def sandbox_path(config, path):
    """PATH inside the sandbox. A PATH set in isolation.environment (e.g. a task image's own toolchain) comes
    first, so actors run the project's interpreters; otherwise the tools' real bin directories come first.
    The harness always starts its own tools (Pi, node, the controllers' Python) by absolute path."""
    tools = [str(real.parent) for real in _tools(config)]
    configured = [p for p in (config['isolation'].get('environment', {}).get('PATH') or '').split(':') if p]
    rest = [p for p in (path or '').split(':') if p]
    return ':'.join(dict.fromkeys((configured + tools + rest if configured else tools + rest) + ['/usr/bin', '/bin']))


def wrap(command, root, config, env, cwd, gateway):
    """Return (argv, env) for one actor process."""
    root, cwd = Path(root).resolve(), Path(cwd).resolve()
    if not cwd.is_relative_to(root):
        raise ValueError('Actor working directory must be inside the run')
    if config['isolation']['mode'] == 'none':
        return command, env
    if not available():
        raise RuntimeError('isolation.mode = "bubblewrap" needs Linux with bwrap installed')
    sockets = Path(gateway.get('socket', '')).resolve().parent
    if not gateway.get('socket') or sockets == Path('/') or not sockets.name:
        raise RuntimeError('The model gateway socket is missing')
    readonly = []
    home = Path.home().resolve()
    for path in tool_mounts(config):
        if not path.is_dir() or path == Path('/') or root.is_relative_to(path) or path.is_relative_to(root):
            raise ValueError(f'Read-only mount {path} must be a directory unrelated to the run')
        if home.is_relative_to(path):
            # A tool installed directly under ~ (e.g. ~/bin/node) would mount the whole home, key files included.
            raise ValueError(f'Read-only mount {path} would expose your home directory to the agents; install the tool in its own '
                             'directory (for example ~/.local/share/<tool>) or list that directory in isolation.runtime_paths')
        readonly.append(path)
    shared_network = config['isolation'].get('share_network', False)
    home = root / 'isolated-home'
    home.mkdir(exist_ok=True)
    clean = {k: v for k, v in env.items() if k in ENV_NAMES}
    clean.update(config['isolation'].get('environment', {}))
    clean.update(HOME=str(home), USER='swarm', LOGNAME='swarm', NO_PROXY='*', no_proxy='*', PATH=sandbox_path(config, clean.get('PATH')))
    if shared_network:
        clean.update(NO_PROXY='localhost,127.0.0.1,::1', no_proxy='localhost,127.0.0.1,::1')
    args = [shutil.which('bwrap'), '--unshare-all', '--die-with-parent', '--new-session', '--cap-drop', 'ALL', '--clearenv']
    if shared_network:
        args += ['--share-net']
    for path in SYSTEM_DIRS:
        if Path(path).exists():
            args += ['--ro-bind', path, path]
    for path in SYSTEM_FILES + (('/etc/resolv.conf',) if shared_network else ()):
        if Path(path).exists():
            args += ['--ro-bind', path, path]
    args += ['--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--dir', '/home', '--dir', '/run']
    for path in readonly:
        args += ['--ro-bind', str(path), str(path)]
    for raw in config['isolation'].get('writable_paths', []):
        # e.g. a toolchain cache the project's build must write to (CARGO_HOME); outside the run and the read-only mounts.
        path = Path(raw).resolve()
        if (not path.is_dir() or path == Path('/') or root.is_relative_to(path) or path.is_relative_to(root)
                or any(path.is_relative_to(m) or m.is_relative_to(path) for m in readonly)):
            raise ValueError(f'Writable mount {path} must be a directory unrelated to the run and to the read-only mounts')
        args += ['--bind', str(path), str(path)]
    # The run's socket directory (gateway and scorer) lives under /tmp, which is otherwise a fresh tmpfs.
    args += ['--bind', str(sockets), str(sockets)]
    args += ['--bind', str(root), str(root), '--ro-bind', str(root / 'harness'), str(root / 'harness'),
             '--ro-bind', str(root / 'run.json'), str(root / 'run.json')]
    if (root / 'resources').is_dir():
        args += ['--ro-bind', str(root / 'resources'), str(root / 'resources')]
    args += ['--chdir', str(cwd)]
    # The command itself may be a symlink (e.g. node_modules/.bin/pi) whose directory is not mounted.
    found = shutil.which(command[0])
    if found:
        command = [str(Path(found).resolve()), *command[1:]]
    for key, value in clean.items():
        args += ['--setenv', key, value]
    if shared_network:
        # The gateway's loopback port is directly reachable; a bridge would collide with it.
        return args + ['--', *command], clean
    args += ['--', _python(config), str(root / 'harness' / 'sol_pi_swarm' / 'isolation.py'), 'bridge', gateway['socket'],
             str(urlparse(gateway['url']).port), '--', *command]
    return args, clean


class Proxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def bridge(path, port, command):
    """Inside the sandbox: relay loopback TCP on the gateway's port to the gateway's Unix socket."""
    class Relay(socketserver.BaseRequestHandler):
        def handle(self):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as upstream:
                upstream.connect(path)
                with selectors.DefaultSelector() as poll:
                    poll.register(self.request, selectors.EVENT_READ, upstream)
                    poll.register(upstream, selectors.EVENT_READ, self.request)
                    while True:
                        ready = poll.select(timeout=190)
                        if not ready:
                            return
                        for key, _ in ready:
                            data = key.fileobj.recv(65536)
                            if not data:
                                return
                            key.data.sendall(data)
    server = Proxy(('127.0.0.1', port), Relay)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        return subprocess.call(command)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == '__main__':
    if len(sys.argv) < 6 or sys.argv[1] != 'bridge' or sys.argv[4] != '--':
        raise SystemExit('Expected bridge SOCKET PORT -- COMMAND')
    raise SystemExit(bridge(sys.argv[2], int(sys.argv[3]), sys.argv[5:]))
