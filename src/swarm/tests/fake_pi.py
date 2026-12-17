#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""A stand-in for the `pi` CLI used by the end-to-end tests. No real model is involved.

It accepts Pi's command line, makes one request through the run's gateway (so admission and
metering are exercised), writes Pi-shaped session and event records, and runs the controller
commands a test script assigns to this actor and turn. Script: JSON file named by FAKE_PI_SCRIPT,
{"main": {"1": ["shell command", ...], "*": [...]}, "w00": {...}}; "{root}" is replaced by the
run directory, "{swarm}" and "{coord}" by the two controllers.
"""
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
import uuid
from pathlib import Path


def option(args, name, default=None):
    return args[args.index(name) + 1] if name in args else default


def call_gateway(provider, model):
    models = json.loads((Path(os.environ['PI_CODING_AGENT_DIR']) / 'models.json').read_text())['providers'][provider]
    token = os.environ['SWARM_MODEL_TOKEN']
    if models['api'] == 'anthropic-messages':
        url = models['baseUrl'] + '/v1/messages'
        body = {'model': model, 'max_tokens': 16, 'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'hi', 'cache_control': {'type': 'ephemeral'}}]}]}
    else:
        url = models['baseUrl'] + '/responses'
        body = {'model': model, 'input': 'hi'}
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=30) as response:
        return response.status


def main():
    args = sys.argv[1:]
    if args[:1] == ['--version']:
        print('1.3.0')
        return 0
    provider, model, thinking = option(args, '--provider'), option(args, '--model'), option(args, '--thinking')
    session = Path(option(args, '--session'))
    prompt = args[-1] if args[-1] != '--print' else sys.stdin.read()
    actor = os.environ.get('SWARM_WORKER', 'probe')
    error = None
    try:
        call_gateway(provider, model)
    except Exception as failure:  # the turn ends with a model error, as Pi would report it
        error = f'{type(failure).__name__}: {failure}'
    new = not session.exists()
    with session.open('a') as out:
        if new:
            out.write(json.dumps({'type': 'session', 'id': uuid.uuid4().hex}) + '\n')
            out.write(json.dumps({'type': 'thinking_level_change', 'thinkingLevel': thinking}) + '\n')
        out.write(json.dumps({'type': 'message', 'message': {'role': 'assistant', 'model': model}}) + '\n')
        policy = option(args, '--append-system-prompt')
        if actor == 'main' and policy:
            digest = hashlib.sha256(Path(policy).read_text().encode()).hexdigest()
            messages = json.loads((Path(os.environ['PI_CODING_AGENT_DIR']) / 'models.json').read_text())['providers'][provider]['api'] == 'anthropic-messages'
            out.write(json.dumps({'type': 'custom', 'customType': 'swarm-coordinator-request-v1',
                                  'data': {'model': model, 'thinking': 'adaptive' if messages else None, 'effort': thinking, 'policy_sha256': digest}}) + '\n')
    transcript = []
    if actor != 'probe' and error is None:
        script = json.loads(Path(os.environ['FAKE_PI_SCRIPT']).read_text()).get(actor, {})
        counter = session.with_suffix('.turns')
        turn = int(counter.read_text()) + 1 if counter.exists() else 1
        counter.write_text(str(turn))
        root = os.environ['SWARM_ROOT']
        for command in script.get(str(turn), script.get('*', [])):
            command = command.replace('{swarm}', f'python3 {root}/harness/swarm.py').replace('{coord}', f'python3 {root}/harness/coordinator_cli.py').replace('{root}', root)
            done = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=120)
            transcript.append({'command': command, 'returncode': done.returncode, 'stdout': done.stdout[-3000:], 'stderr': done.stderr[-2000:]})
        with (Path(root) / 'logs' / f'fake-{actor}.jsonl').open('a') as log:
            log.write(json.dumps({'turn': turn, 'transcript': transcript}) + '\n')
    answer = 'SWARM_READY' if 'SWARM_READY' in prompt else 'done'
    message = {'role': 'assistant', 'model': model, 'stopReason': 'error' if error else 'stop',
               'content': [{'type': 'text', 'text': answer}], **({'errorMessage': error} if error else {})}
    print(json.dumps({'type': 'message_end', 'message': message}), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
