# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Optional scorer: run the user's scoring command on a snapshot of a work line.

A candidate is the committed tree of a work line. Its ID is derived from the git tree hash, so the
same content always has the same ID. Scoring happens in the supervisor (outside any actor
sandbox) through a Unix-socket relay, never in the actor that submitted the candidate: the
supervisor writes the candidate record itself, so a result is kept even if the submitting
command is interrupted.

Scoring command contract: it runs in a fresh copy of the candidate with a time limit. The last
non-empty line of stdout is either a number (the score) or a JSON object
{"score": number, "valid": bool, "summary": text, "feedback": text}. A non-zero exit status or an
unreadable last line makes the candidate invalid. Summary and feedback are kept whole: the scorer
decides what the agents see. Only when the scorer prints no feedback does the candidate get the
tail of its output instead.
"""
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .util import is_secret_name, read_json, socket_dir

SOCKET = 'score.sock'
OUTPUT_LIMIT = 4 * 1024 * 1024
OUTPUT_TAIL = 4000   # characters of scorer output kept as feedback when the scorer gives none
TEMPORARY_FAILURE = 75   # scorer exit status for "could not measure now; try again" (EX_TEMPFAIL)


def candidate_id(tree):
    return hashlib.sha256(b'tree:' + tree.encode()).hexdigest()


def objective(result, direction):
    """Lower is better. None for an invalid result or one without a score."""
    if not result or not result.get('correct') or result.get('score') is None:
        return None
    return -result['score'] if direction == 'maximize' else result['score']


def improves(candidate, reference, direction):
    """A valid candidate improves on an invalid or unscored reference, or on a worse score."""
    mine = objective(candidate, direction)
    if mine is None:
        return False
    theirs = objective(reference, direction)
    return theirs is None or mine < theirs


def summary(result):
    if not result:
        return 'no result'
    if not result.get('correct'):
        return 'invalid: ' + str(result.get('reason') or 'scorer rejected the candidate')[:200]
    return f"score {result.get('score')}" + (f" ({result['summary']})" if result.get('summary') else '')


def parse_output(stdout, returncode):
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if returncode != 0:
        return {'correct': False, 'score': None, 'reason': f'scoring command exited with status {returncode}'}
    if not lines:
        return {'correct': False, 'score': None, 'reason': 'scoring command printed nothing'}
    last = lines[-1]
    try:
        value = json.loads(last)
    except ValueError:
        return {'correct': False, 'score': None, 'reason': 'last output line is neither a number nor JSON: ' + last[:200]}
    if isinstance(value, bool):
        return {'correct': False, 'score': None, 'reason': 'score must be a number'}
    if isinstance(value, (int, float)):
        value = {'score': value}
    if not isinstance(value, dict):
        return {'correct': False, 'score': None, 'reason': 'last output line must be a number or a JSON object'}
    score = value.get('score')
    valid = value.get('valid', True)
    if score is not None and (isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score)):
        return {'correct': False, 'score': None, 'reason': 'score must be a finite number'}
    result = {'correct': bool(valid) and score is not None, 'score': score}
    if score is None:
        result['reason'] = 'no score reported'
    elif not valid:
        result['reason'] = str(value.get('reason') or 'scorer marked the candidate invalid')[:500]
    for key in ('summary', 'feedback'):
        if value.get(key) is not None:
            result[key] = str(value[key])
    return result


def materialize(lines_repo, tree, target, template=None):
    """Write a tree into an empty directory, plus untracked inputs (dependencies) from the template."""
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    # A private index and checkout-index write every file of the tree. `git archive` would honour
    # export-ignore / export-subst in .gitattributes and silently drop or rewrite files (often tests/).
    with tempfile.TemporaryDirectory(prefix='swarm-index-') as scratch:
        env = {**os.environ, 'GIT_INDEX_FILE': os.path.join(scratch, 'index')}
        for args in (['read-tree', tree], ['checkout-index', '--all', '--force', f'--prefix={target.resolve()}/']):
            done = subprocess.run(['git', *args], cwd=lines_repo, env=env, capture_output=True, timeout=600)
            if done.returncode:
                raise RuntimeError(f'git {args[0]} failed: ' + done.stderr.decode(errors='replace')[:300])
    if template is not None:
        from .lines import seed_untracked
        seed_untracked(template, target, tracked=set())


def run_command(command, cwd, timeout, log_path, env=None):
    """Run a shell command in its own process group; kill the whole group on timeout."""
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    with log_path.open('wb') as log:
        process = subprocess.Popen(['/bin/sh', '-c', command], cwd=cwd, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        output = bytearray()

        def drain():
            for chunk in iter(lambda: process.stdout.read(65536), b''):
                log.write(chunk)
                if len(output) < OUTPUT_LIMIT:
                    output.extend(chunk[:OUTPUT_LIMIT - len(output)])

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        timed_out = False
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(process.pid, sig)
                except ProcessLookupError:
                    break
                try:
                    process.wait(timeout=5)
                    break
                except subprocess.TimeoutExpired:
                    continue
        if not timed_out:
            # The command has exited; background processes it left in its group would outlive the run.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        reader.join(timeout=10)
        process.stdout.close()
    return {'returncode': process.returncode, 'timed_out': timed_out, 'seconds': round(time.time() - started, 1),
            'output': output.decode(errors='replace')}


def command_env(root):
    """A plain environment for user commands: no model credentials, no swarm identity."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('SWARM_') and not is_secret_name(k)}
    env['SOL_PI_SWARM_RUN'] = str(root)
    return env


def _git(repo, *args):
    return subprocess.run(['git', *args], cwd=repo, capture_output=True, timeout=120)


INTERPRETERS = re.compile(r'^(python[0-9.]*|bash|sh|zsh|node|ruby|perl|Rscript|julia)$')


def command_script(command):
    """The project file a command runs: `./score.sh` -> score.sh, `python3 -u score.py data.txt` -> score.py.
    Later arguments are not included; they are often the agents' own output."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    while tokens and '=' in tokens[0] and not tokens[0].startswith(('-', '/', '.')):
        tokens = tokens[1:]                     # VAR=value prefixes
    if not tokens:
        return None
    program = tokens[0]
    if INTERPRETERS.match(Path(program).name):
        for token in tokens[1:]:
            if token in ('-m', '-c', '-e', '--eval'):
                return None                     # a module or inline code, not a file
            if not token.startswith('-'):
                return token.removeprefix('./')
        return None
    return program.removeprefix('./')


def protected_paths(repo, config, base):
    """task.protected, plus the script the check and scoring commands run when the imported project tracks it."""
    paths = list(config['task'].get('protected') or [])
    commands = [(config['task'].get('check') or {}).get('command'), (config.get('evaluation') or {}).get('command')]
    for command in filter(None, commands):
        path = command_script(command)
        if (path and path not in paths and not path.startswith('/') and '..' not in Path(path).parts
                and _git(repo, 'cat-file', '-e', f'{base}:{path}').returncode == 0):
            paths.append(path)
    return paths


def protected_changes(root, config, tree, repo=None):
    """(base commit, protected paths, the protected paths `tree` changes relative to the imported project).

    The check and the scorer must judge the agents' work with the project's own rules: a candidate that edits the
    scorer, its data or the tests could otherwise pass or win by changing how it is measured."""
    base = ((read_json(Path(root) / 'versions.json', {}) or {}).get('versions') or [{}])[0].get('commit')
    repo = Path(repo or Path(root) / 'lines' / 'trunk')
    if not base or not repo.is_dir():
        return None, [], []           # before version 0 is recorded, i.e. scoring the imported project itself
    paths = protected_paths(repo, config, base)
    if not paths:
        return base, [], []
    diff = _git(repo, 'diff', '--name-only', '-z', '--no-renames', base, tree, '--', *[':(literal)' + p for p in paths])
    if diff.returncode:
        raise RuntimeError('git diff of protected files failed: ' + diff.stderr.decode(errors='replace')[:300])
    return base, paths, [p for p in diff.stdout.decode(errors='surrogateescape').split('\0') if p]


def protected_refusal(changed, log_path):
    text = ('This tree changes files the check and the scorer depend on (task.protected, or the script a command '
            'runs): ' + ', '.join(changed[:20]) + (' ...' if len(changed) > 20 else '') +
            '. Restore them to the project\'s version; they were not run.')
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    Path(log_path).write_text(text + '\n')
    return text


def score_tree(root, config, tree, folder):
    """Materialize and score one tree; returns the evaluation record."""
    evaluation = config['evaluation']
    folder = Path(folder)
    base, paths, changed = protected_changes(root, config, tree)
    if changed:
        text = protected_refusal(changed, folder / 'output.log')
        return {'correct': False, 'score': None, 'reason': 'changes protected files', 'feedback': text,
                'protected_changed': changed, 'protected': {'base': base, 'paths': paths}, 'direction': evaluation['direction'],
                'seconds': 0, 'result_path': str(folder / 'output.log'), 'source_sha256': candidate_id(tree)}
    with tempfile.TemporaryDirectory(prefix='score-', dir=root / 'tmp') as work:
        materialize(root / 'lines' / 'trunk', tree, work, root / 'worker-template')
        ran = run_command(evaluation['command'], work, evaluation['timeout'], folder / 'output.log', command_env(root))
    if ran['timed_out']:
        result = {'correct': False, 'score': None, 'reason': f"scoring command exceeded {evaluation['timeout']} s"}
    elif ran['returncode'] == TEMPORARY_FAILURE:
        # The scorer could not reach what it measures with (e.g. a remote judge): not a verdict on the candidate.
        result = {'correct': False, 'score': None, 'reason': 'scorer temporarily unavailable', 'temporary': True}
    else:
        result = parse_output(ran['output'], ran['returncode'])
    tail = ran['output'][-OUTPUT_TAIL:]
    result.setdefault('feedback', tail)
    result.update(direction=evaluation['direction'], seconds=ran['seconds'], result_path=str(folder / 'output.log'),
                  source_sha256=candidate_id(tree))
    if paths:
        result['protected'] = {'base': base, 'paths': paths}
    return result


class ScoreRelay:
    """Supervisor-side service: actors submit work lines over a Unix socket; scoring is bounded."""

    def __init__(self, run):
        self.run = run
        self.slots = threading.BoundedSemaphore(run.config['evaluation']['parallel'])
        self.path = socket_dir(run.root) / SOCKET
        relay = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    request = json.loads(self.rfile.readline(1024 * 1024))
                    reply = relay.handle(request)
                except Exception as error:
                    reply = {'ok': False, 'error': f'{type(error).__name__}: {error}'[:1000]}
                try:
                    self.wfile.write((json.dumps(reply) + '\n').encode())
                except OSError:
                    pass  # the submitter went away; the candidate record is already written

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

        self.path.unlink(missing_ok=True)
        self.server = Server(str(self.path), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.path.unlink(missing_ok=True)

    def handle(self, request):
        if request.get('op') != 'submit':
            raise ValueError('Unknown relay operation')
        return {'ok': True, 'result': self.run.record_submission(request, self.slots)}


def relay_submit(root, request, timeout):
    path = socket_dir(root) / SOCKET
    if not path.exists():
        raise RuntimeError('The scoring service is not running')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(str(path))
        connection.sendall((json.dumps(request) + '\n').encode())
        data = b''
        while not data.endswith(b'\n'):
            chunk = connection.recv(65536)
            if not chunk:
                break
            data += chunk
    reply = json.loads(data or b'{}')
    if not reply.get('ok'):
        raise RuntimeError(reply.get('error') or 'scoring service returned no result')
    return reply['result']


def check_tree(root, config, tree, log_path):
    """Run the task's check command on a tree. ok is True when there is no check and no protected file changed."""
    check = config['task'].get('check')
    base, paths, changed = protected_changes(root, config, tree)
    if changed:
        text = protected_refusal(changed, log_path)
        return {'ok': False, 'command': (check or {}).get('command'), 'returncode': None, 'timed_out': False, 'seconds': 0,
                'output_tail': text, 'log': str(log_path), 'protected_changed': changed}
    if not check:
        return {'ok': True, 'skipped': True}
    with tempfile.TemporaryDirectory(prefix='check-', dir=Path(root) / 'tmp') as work:
        materialize(Path(root) / 'lines' / 'trunk', tree, work, Path(root) / 'worker-template')
        ran = run_command(check['command'], work, check['timeout'], log_path, command_env(root))
    ok = ran['returncode'] == 0 and not ran['timed_out']
    return {'ok': ok, 'command': check['command'], 'returncode': ran['returncode'], 'timed_out': ran['timed_out'],
            'seconds': ran['seconds'], 'output_tail': ran['output'][-2000:], 'log': str(log_path)}


def clear_tmp(root):
    shutil.rmtree(Path(root) / 'tmp', ignore_errors=True)
    (Path(root) / 'tmp').mkdir(exist_ok=True)
