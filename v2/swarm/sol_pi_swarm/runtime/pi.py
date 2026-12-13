"""Pi runtime adapter, through Pi's public CLI, settings files and extension API only.

Pi itself is never patched. The coordinator runs with two small extensions shipped here
(pi_extensions/): coordinator-audit.ts records which model, effort and policy each request used,
and coordinator-shell.mjs bounds its shell (no blocking sleeps, no filtered controller output,
a hard time limit). Workers run plain Pi, plus SoL-Pi when it is enabled.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

from ..util import write_json
from .base import TOKEN_ENV, Runtime, records

EXTENSIONS = Path(__file__).with_name('pi_extensions')
COORDINATOR_TOOLS = ['read', 'bash', 'edit', 'write']


def provider_name(model):
    """Pi provider entry for a model: one per (provider, API), e.g. openai-responses, anthropic-messages."""
    return model['provider'] + ('-messages' if model['api'] == 'anthropic-messages' else '-responses')


def pi_model(model):
    entry = {'id': model['id'], 'name': model.get('name', model['key']), 'reasoning': bool(model.get('reasoning', True)),
             'input': model.get('input', ['text']), 'contextWindow': model['context_window'], 'maxTokens': model['max_output_tokens']}
    price = model.get('price')
    if price:
        cost = {'input': price['input'], 'output': price['output'], 'cacheRead': price.get('cache_read', 0), 'cacheWrite': price.get('cache_write', 0)}
        tiers = [{'inputTokensAbove': t['input_tokens_above'], 'input': t.get('input', price['input']), 'output': t.get('output', price['output']),
                  'cacheRead': t.get('cache_read', cost['cacheRead']), 'cacheWrite': t.get('cache_write', cost['cacheWrite'])}
                 for t in model.get('price_tiers', [])]
        if tiers:
            cost['tiers'] = tiers
        entry['cost'] = cost
    if model.get('thinking_levels'):
        # `false` in the config marks a level the model does not support (null for Pi).
        entry['thinkingLevelMap'] = {k: (None if v is False else v) for k, v in model['thinking_levels'].items()}
    if model.get('compat'):
        entry['compat'] = model['compat']
    return entry


class Pi(Runtime):
    name = 'pi'

    @property
    def executable(self):
        return self.config['runtimes']['pi']['executable']

    @property
    def sol_pi(self):
        settings = self.config['runtimes']['pi']
        return settings['sol_pi'] and bool(settings.get('sol_pi_path'))

    def version(self):
        try:
            return subprocess.run([self.executable, '--version'], capture_output=True, text=True, timeout=30).stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None

    def sol_pi_commit(self):
        path = self.config['runtimes']['pi'].get('sol_pi_path')
        if not self.sol_pi:
            return None
        result = subprocess.run(['git', '-C', path, 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=30)
        return result.stdout.strip() or None

    # Setup ------------------------------------------------------------------------------------

    def models_file(self, base_urls=None):
        """pi-agent/models.json for every model an actor of this run may call."""
        config = self.config
        keys = {config['worker']['model'], config['reducer']['model'], *config['team']['task_models']}
        if config['worker'].get('model_handoff'):
            keys.add(config['worker']['model_handoff']['to'])
            if config['worker']['model_handoff'].get('upgrade_to'):
                keys.add(config['worker']['model_handoff']['upgrade_to'])
        if config['coordinator']['runtime'] == 'pi':
            keys.add(config['coordinator']['model'])
        providers = {}
        for key in sorted(keys):
            model = config['models'][key]
            name = provider_name(model)
            if name not in providers:
                messages = model['api'] == 'anthropic-messages'
                base = (base_urls or {}).get('gateway') or config['providers'][model['provider']]['base_url']
                providers[name] = {'baseUrl': base.removesuffix('/v1') if messages else base, 'api': model['api'],
                                   'apiKey': '$' + TOKEN_ENV, 'authHeader': True, 'models': []}
            providers[name]['models'].append(pi_model(model))
        return {'providers': providers}

    def sol_pi_settings(self):
        reducer = self.config['models'][self.config['reducer']['model']]
        return {'version': 1, 'actionFusion': True, 'observationPack': True, 'evidencePreservingReducer': True,
                'evidencePreservingReducerProvider': provider_name(reducer), 'evidencePreservingReducerModel': reducer['id'],
                'onlineContextCompact': True, 'cacheWriteReadRatio': 12.5}

    def prepare_agent_dir(self, root):
        """Pi's own configuration directory for this run (PI_CODING_AGENT_DIR): settings and models."""
        agent_dir = Path(root) / 'pi-agent'
        write_json(agent_dir / 'settings.json', {'quietStartup': True, 'packages': [], 'transport': 'sse',
                                                 'defaultTools': ['read', 'bash', 'edit', 'write']})
        write_json(agent_dir / 'models.json', self.models_file())
        write_json(agent_dir / 'models-store.json', {})

    def prepare(self, root):
        root = Path(root)
        self.prepare_agent_dir(root)
        # Worker project settings, copied into a worker's line directory before each turn.
        project = root / 'pi-project'
        project.mkdir(exist_ok=True)
        receipt = {'sol_pi': False}
        if self.sol_pi:
            env = self.environment(root, dict(os.environ))
            path = self.config['runtimes']['pi']['sol_pi_path']
            result = subprocess.run([self.executable, 'install', path, '--local', '--approve'], cwd=project, env=env,
                                    capture_output=True, text=True, timeout=180)
            if result.returncode:
                raise RuntimeError('pi install of SoL-Pi failed: ' + (result.stderr or result.stdout)[-600:])
            listed = subprocess.run([self.executable, 'list', '--approve'], cwd=project, env=env, capture_output=True, text=True, timeout=60)
            if listed.returncode or path not in listed.stdout:
                raise RuntimeError('pi list does not show SoL-Pi after installation')
            # pi install records a path relative to this directory; these settings are copied into work
            # lines at another depth, so the package reference must be absolute.
            settings_path = project / '.pi' / 'settings.json'
            settings = json.loads(settings_path.read_text())
            settings['packages'] = [str(Path(path).resolve())]
            write_json(settings_path, settings)
            write_json(project / '.pi' / 'sol-pi.json', self.sol_pi_settings())
            receipt = {'sol_pi': True, 'path': path, 'commit': self.sol_pi_commit(), 'package_list': listed.stdout.strip()}
            checker = Path(path) / 'scripts' / 'check-sol-pi-config.mjs'
            if checker.is_file():
                check = subprocess.run(['node', str(checker), '--config', str(project / '.pi' / 'sol-pi.json'), '--require-all-enabled'],
                                       capture_output=True, text=True, timeout=60)
                if check.returncode:
                    raise RuntimeError('SoL-Pi rejected its configuration: ' + (check.stderr or check.stdout)[-600:])
                receipt['configuration_check'] = 'passed'
        else:
            write_json(project / '.pi' / 'settings.json', {'packages': []})
        write_json(root / 'control' / 'pi-project.json', receipt)
        return receipt

    def bind_gateway(self, root, url):
        write_json(Path(root) / 'pi-agent' / 'models.json', self.models_file({'gateway': url}))

    def environment(self, root, env):
        env = dict(env)
        env.update(PI_CODING_AGENT_DIR=str(Path(root) / 'pi-agent'), PI_TELEMETRY='0')
        return env

    def project_settings(self, root, directory):
        """Copy the worker's Pi project settings (SoL-Pi registration) into a line directory."""
        source = Path(root) / 'pi-project' / '.pi'
        if source.is_dir():
            shutil.copytree(source, Path(directory) / '.pi', dirs_exist_ok=True)

    # Turns ------------------------------------------------------------------------------------

    def _model(self, key):
        model = self.config['models'][key]
        return provider_name(model), model['id']

    def skill_args(self, root):
        args = ['--no-skills']
        for skill in self.config['task'].get('skills', []):
            args += ['--skill', str(Path(root) / 'resources' / Path(skill).name / 'SKILL.md')]
        return args

    def coordinator_command(self, root, session, prompt, resume_id=None):
        root = Path(root)
        provider, model = self._model(self.config['coordinator']['model'])
        args = [self.executable, '--offline', '--approve', '--provider', provider, '--model', model,
                '--thinking', self.config['coordinator']['thinking'],
                '--no-extensions', '--extension', str(root / 'harness' / 'sol_pi_swarm' / 'runtime' / 'pi_extensions' / 'coordinator-audit.ts'),
                *self.skill_args(root), '--no-prompt-templates', '--no-context-files',
                '--tools', ','.join(COORDINATOR_TOOLS), '--append-system-prompt', str(root / 'control' / 'coordinator-policy.md'),
                '--session', str(session), '--mode', 'json', '--print']
        return args, prompt

    def single_command(self, root, session, prompt):
        """Single mode: one agent that works like a worker (SoL-Pi included) and holds the controller."""
        root = Path(root)
        provider, model = self._model(self.config['coordinator']['model'])
        args = [self.executable, '--offline', '--approve', '--provider', provider, '--model', model,
                '--thinking', self.config['coordinator']['thinking'], *self.skill_args(root), '--no-prompt-templates', '--no-context-files',
                '--append-system-prompt', str(root / 'control' / 'coordinator-policy.md'),
                '--session', str(session), '--mode', 'json', '--print']
        return args, prompt

    def worker_command(self, root, session, prompt, model, thinking, tools=None):
        provider, model_id = self._model(model)
        # worker.model_handoff: the extension switches this session to the cheaper model when the supervisor orders it.
        extensions = Path(root) / 'harness' / 'sol_pi_swarm' / 'runtime' / 'pi_extensions'
        handoff = ['--extension', str(extensions / 'worker-handoff.mjs')] if self.config['worker'].get('model_handoff') else []
        # team.push_updates: teammates' updates reach the worker between steps (sol_pi_swarm/inbox.py).
        inbox = ['--extension', str(extensions / 'worker-inbox.mjs')] if self.config['team'].get('push_updates', True) else []
        return [self.executable, '--offline', '--approve', '--provider', provider, '--model', model_id, '--thinking', thinking,
                *handoff, *inbox, *self.skill_args(root), '--no-prompt-templates', '--no-context-files', '--session', str(session),
                *(['--tools', ','.join(tools)] if tools else []), '--mode', 'json', '--print', prompt]

    def probe_command(self, root, session, model, thinking, prompt):
        provider, model_id = self._model(model)
        return [self.executable, '--offline', '--approve', '--provider', provider, '--model', model_id, '--thinking', thinking,
                '--no-skills', '--no-prompt-templates', '--no-context-files', '--no-tools', '--no-extensions',
                '--session', str(session), '--mode', 'json', '--print', prompt]

    # Event stream -----------------------------------------------------------------------------

    @staticmethod
    def _assistant(row):
        message = row.get('message', {})
        return message if row.get('type') == 'message_end' and message.get('role') == 'assistant' else None

    def classify(self, row):
        message = self._assistant(row)
        if message is None:
            return None
        if message.get('stopReason') == 'error':
            return 'failure'
        if message.get('stopReason') in ('toolUse', 'stop', 'length'):
            return 'success'
        return None

    def error_text(self, row):
        message = self._assistant(row) or {}
        return str(message.get('errorMessage') or '')

    def marker(self, line):
        # Match the event type only: tool output and model text can contain these words.
        kind = line[:48]
        if kind.startswith(b'{"type":"tool_execution_start"'):
            return 'tool_start'
        if kind.startswith(b'{"type":"tool_execution_end"'):
            return 'tool_end'
        if kind.startswith(b'{"type":"compaction_start"'):
            return 'compaction_start'
        if kind.startswith(b'{"type":"compaction_end"'):
            return 'compaction_end'
        return None

    def terminal_error(self, log):
        last = None
        for row in records(log):
            message = self._assistant(row)
            if message is not None:
                last = message.get('errorMessage', 'Model returned an error') if message.get('stopReason') == 'error' else None
        return last

    def had_success(self, log):
        return any(self.classify(row) == 'success' for row in records(log))

    @staticmethod
    def final_answer(log):
        messages = [r['message'] for r in records(log) if r.get('type') == 'message_end' and r.get('message', {}).get('role') == 'assistant']
        last = messages[-1] if messages else {}
        text = ''.join(c.get('text', '') for c in last.get('content', []) if c.get('type') == 'text')
        return last, text

    @staticmethod
    def session_audit(path):
        """Models, thinking levels and coordinator receipts recorded in a Pi session file."""
        rows = records(path)
        return {'session_ids': [r['id'] for r in rows if r.get('type') == 'session'],
                'models': sorted({r['message'].get('model') for r in rows if r.get('type') == 'message' and r.get('message', {}).get('role') == 'assistant'} - {None}),
                'efforts': sorted({r.get('thinkingLevel') for r in rows if r.get('type') == 'thinking_level_change'} - {None}),
                'requests': [r.get('data', {}) for r in rows if r.get('customType') == 'swarm-coordinator-request-v1'],
                'shell_receipts': [r.get('data', {}) for r in rows if r.get('customType') == 'swarm-coordinator-shell-v1'],
                'compactions': sum(r.get('type') == 'compaction' for r in rows)}


def models_json(config, url=None):
    return json.dumps(Pi(config).models_file({'gateway': url} if url else None), indent=2)
