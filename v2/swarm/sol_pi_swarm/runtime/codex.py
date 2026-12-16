# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Codex CLI runtime adapter (optional coordinator runtime, feature `codex_coordinator`).

Codex runs one `codex exec` per coordinator turn and resumes the same thread by ID. Its model
traffic goes to the run's gateway as a custom Responses provider, so only openai-responses
models can drive it. The coordinator policy is passed as developer instructions.
"""
import json
import subprocess
from pathlib import Path

from ..util import read_json
from .base import TOKEN_ENV, Runtime, records


class Codex(Runtime):
    name = 'codex'

    @property
    def executable(self):
        return self.config['runtimes']['codex']['executable']

    def version(self):
        try:
            return subprocess.run([self.executable, '--version'], capture_output=True, text=True, timeout=30).stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None

    def prepare(self, root):
        (Path(root) / 'codex-home').mkdir(exist_ok=True)

    def environment(self, root, env):
        env = dict(env)
        env['CODEX_HOME'] = str(Path(root) / 'codex-home')
        return env

    def provider_args(self, root):
        gateway = read_json(Path(root) / 'control' / 'gateway.json', {})
        model = self.config['models'][self.config['coordinator']['model']]
        values = {'model_provider': 'swarm',
                  'model_providers.swarm.name': 'SoL-Pi Swarm gateway',
                  'model_providers.swarm.base_url': gateway.get('url', ''),
                  'model_providers.swarm.wire_api': 'responses',
                  'model_providers.swarm.env_key': TOKEN_ENV,
                  'model_providers.swarm.requires_openai_auth': False,
                  'model_providers.swarm.supports_websockets': False,
                  'model_supports_reasoning_summaries': True,
                  'model_context_window': model['context_window'],
                  'web_search': 'disabled',
                  # Compact native context proactively; this is context maintenance, not a spend limit.
                  'model_auto_compact_token_limit': self.config['runtimes']['codex']['auto_compact_tokens']}
        return [part for key, value in values.items() for part in ('-c', key + '=' + json.dumps(value))]

    def coordinator_command(self, root, session, prompt, resume_id=None):
        root = Path(root)
        model = self.config['models'][self.config['coordinator']['model']]
        policy = (root / 'control' / 'coordinator-policy.md').read_text()
        args = [self.executable, 'exec', '--ignore-user-config', '--skip-git-repo-check', '-m', model['id'],
                '-c', 'model_reasoning_effort=' + json.dumps(self.config['coordinator']['thinking']),
                '--disable', 'multi_agent', '--disable', 'memories', '--disable', 'plugins',
                '-c', 'sandbox_mode="workspace-write"', '--add-dir', str(root), '--json',
                '-c', 'developer_instructions=' + json.dumps(policy, ensure_ascii=False), *self.provider_args(root)]
        args += ['resume', resume_id, '-'] if resume_id else ['-']
        return args, prompt

    def classify(self, row):
        kind = row.get('type')
        if kind in ('error', 'turn.failed'):
            return 'failure'
        if kind == 'turn.completed' or (kind == 'item.completed' and row.get('item', {}).get('type') in ('agent_message', 'command_execution')):
            return 'success'
        return None

    def error_text(self, row):
        return str(row.get('message') or row.get('error') or '')[:1000]

    def marker(self, line):
        try:
            row = json.loads(line)
        except ValueError:
            return None
        if row.get('item', {}).get('type') == 'command_execution':
            return {'item.started': 'tool_start', 'item.completed': 'tool_end'}.get(row.get('type'))
        return None

    def terminal_error(self, log):
        last = None
        for row in records(log):
            if row.get('type') in ('error', 'turn.failed'):
                last = str(row.get('message') or row.get('error') or row)[:1000]
            elif row.get('type') == 'turn.completed':
                last = None
        return last

    def had_success(self, log):
        return any(r.get('type') == 'item.completed' and r.get('item', {}).get('type') == 'agent_message' for r in records(log))

    def session_id(self, log):
        for row in records(log):
            if row.get('type') == 'thread.started':
                return row.get('thread_id')
        return None
