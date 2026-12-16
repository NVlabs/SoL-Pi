# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Read the layered TOML configuration and resolve it into one run configuration.

Layers, later ones win: built-in defaults < user config (~/.config/sol-pi-swarm/config.toml)
< the project's swarm.toml < command-line overrides. The result is written once to the run
directory as run.json and never changes during the run; every other module reads only that.
"""
import copy
import os
import re
import tomllib
from pathlib import Path

from .util import parse_duration

DEFAULTS = Path(__file__).with_name('defaults') / 'config.toml'
APIS = ('openai-responses', 'anthropic-messages')
THINKING = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
MODEL_JUDGE = 'model-judge'   # gateway actor of worker.model_handoff judgments
NAME = re.compile(r'^[a-z][a-z0-9_-]{0,39}$')


def user_config_path():
    base = os.environ.get('SOL_PI_SWARM_CONFIG')
    if base:
        return Path(base).expanduser()
    return Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'sol-pi-swarm' / 'config.toml'


def load_toml(path):
    with open(path, 'rb') as handle:
        return tomllib.load(handle)


def merge(base, override):
    """Recursive dict merge; lists and scalars are replaced, never concatenated."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def expand(path):
    return str(Path(os.path.expandvars(str(path))).expanduser())


# Sections a project's swarm.toml may not set: where model requests and keys go, which programs run as the agents,
# and the sandbox. Otherwise `run` or even `doctor` in a cloned repository could send the user's key to another host
# or run a program of the repository's choosing.
USER_ONLY = ('providers', 'runtime', 'isolation')


def project_file_config(project):
    """A project's swarm.toml ({} when absent), refused when it sets a section only the user config may set."""
    path = Path(project) / 'swarm.toml'
    if not path.is_file():
        return {}
    data = load_toml(path)
    blocked = [section for section in USER_ONLY if section in data]
    if blocked:
        raise ValueError(f"{path} sets [{'], ['.join(blocked)}]; provider endpoints and keys, agent runtimes and isolation "
                         f'come only from your user config ({user_config_path()}) or command-line flags')
    return data


def layered(project_config=None, overrides=None, user_config=None):
    data = load_toml(DEFAULTS)
    user = Path(user_config) if user_config else user_config_path()
    if user.is_file():
        data = merge(data, load_toml(user))
    if project_config:
        data = merge(data, project_config)
    if overrides:
        data = merge(data, overrides)
    return data


def _model(name, entry, providers):
    for key in ('provider', 'id', 'api', 'context_window', 'max_output_tokens'):
        if key not in entry:
            raise ValueError(f'models.{name} needs {key}')
    if entry['provider'] not in providers:
        raise ValueError(f'models.{name}: unknown provider {entry["provider"]!r}')
    if entry['api'] not in APIS:
        raise ValueError(f'models.{name}.api must be one of {", ".join(APIS)}')
    for key in ('context_window', 'max_output_tokens'):
        if type(entry[key]) is not int or entry[key] <= 0:
            raise ValueError(f'models.{name}.{key} must be a positive integer')
    levels = entry.get('thinking_levels', {})
    if not isinstance(levels, dict) or any(k not in THINKING for k in levels):
        raise ValueError(f'models.{name}.thinking_levels uses levels {", ".join(THINKING)}')
    price = entry.get('price')
    if price is not None:
        for key in ('input', 'output'):
            if not isinstance(price.get(key), (int, float)) or isinstance(price.get(key), bool) or price[key] < 0:
                raise ValueError(f'models.{name}.price.{key} must be a non-negative number')
    for tier in entry.get('price_tiers', []):
        if type(tier.get('input_tokens_above')) is not int:
            raise ValueError(f'models.{name}.price_tiers entries need input_tokens_above')
    return {'key': name, **entry}


def _role(data, role, models):
    section = data.get(role, {})
    model = section.get('model')
    if model not in models:
        raise ValueError(f'{role}.model {model!r} is not defined under [models]')
    thinking = section.get('thinking', 'high')
    if thinking not in THINKING:
        raise ValueError(f'{role}.thinking must be one of {", ".join(THINKING)}')
    return {'runtime': section.get('runtime', 'pi'), 'model': model, 'thinking': thinking}


def _model_handoff(section, worker, models):
    """worker.model_handoff: once a task reaches a milestone, a judge model may hand its rest to a cheaper model."""
    if not section or not section.get('enabled'):
        return None
    target = section.get('to', 'luna')
    judge = section.get('judge', target)
    downgrade = section.get('downgrade', True)
    upgrade_to = section.get('upgrade_to')
    if type(downgrade) is not bool:
        raise ValueError('worker.model_handoff.downgrade must be true or false')
    for field, key in (('to', target), ('judge', judge), *((('upgrade_to', upgrade_to),) if upgrade_to is not None else ())):
        if key not in models:
            raise ValueError(f'worker.model_handoff.{field}: {key!r} is not defined under [models]')
    if downgrade and target == worker['model']:
        raise ValueError('worker.model_handoff.to must differ from worker.model '
                         '(set worker.model_handoff.enabled = false to run without handoff)')
    if downgrade and models[target]['api'] != models[worker['model']]['api']:
        raise ValueError(f"worker.model_handoff.to must use the worker model's api ({models[worker['model']]['api']}): the switch keeps "
                         'one native session (choose another `to` model or set worker.model_handoff.enabled = false)')
    if not downgrade and upgrade_to is None:
        raise ValueError('worker.model_handoff needs downgrade = true or an upgrade_to model')
    if upgrade_to is not None and (upgrade_to == target or models[upgrade_to]['api'] != models[worker['model']]['api']):
        raise ValueError('worker.model_handoff.upgrade_to must differ from `to` and use the worker model\'s api (one native session)')
    thinking = section.get('thinking', worker['thinking'])
    judge_thinking = section.get('judge_thinking', 'high')
    upgrade_thinking = section.get('upgrade_thinking', worker['thinking'])
    for field, value in (('thinking', thinking), ('judge_thinking', judge_thinking), ('upgrade_thinking', upgrade_thinking)):
        if value not in THINKING:
            raise ValueError(f'worker.model_handoff.{field} must be one of {", ".join(THINKING)}')
    if 'start' in section:
        raise ValueError('worker.model_handoff.start was removed: the judge reads the trajectory from min_calls on, '
                         'whether or not the task has a scorer')
    min_calls, every_calls = section.get('min_calls', 10), section.get('every_calls', 10)
    if type(min_calls) is not int or min_calls < 0:
        raise ValueError('worker.model_handoff.min_calls must be a non-negative integer')
    if type(every_calls) is not int or every_calls < 1:
        raise ValueError('worker.model_handoff.every_calls must be a positive integer')
    return {'to': target, 'thinking': thinking, 'judge': judge, 'judge_thinking': judge_thinking,
            'min_calls': min_calls, 'every_calls': every_calls, 'downgrade': downgrade, 'upgrade_to': upgrade_to,
            'upgrade_thinking': upgrade_thinking}


def resolve(data, project, statement, run_id, label=None):
    """Validate the merged layers and return the run configuration (run.json)."""
    providers = {}
    for name, entry in data.get('providers', {}).items():
        if not NAME.match(name):
            raise ValueError(f'Provider name {name!r}: lowercase letters, digits, - and _')
        if not entry.get('base_url') or not entry.get('key_file'):
            raise ValueError(f'providers.{name} needs base_url and key_file')
        auth = entry.get('auth', 'bearer')
        if auth not in ('bearer', 'x-api-key'):
            raise ValueError(f'providers.{name}.auth must be bearer or x-api-key')
        providers[name] = {'base_url': entry['base_url'].rstrip('/'), 'key_file': expand(entry['key_file']), 'auth': auth}
    models = {}
    for name, entry in data.get('models', {}).items():
        if not NAME.match(name):
            raise ValueError(f'Model key {name!r}: lowercase letters, digits, - and _')
        models[name] = _model(name, entry, providers)

    features = {k: bool(v) for k, v in data.get('features', {}).items()}
    coordinator = _role(data, 'coordinator', models)
    worker = _role(data, 'worker', models)
    worker['model_handoff'] = _model_handoff(data.get('worker', {}).get('model_handoff'), worker, models)
    reducer = data.get('reducer', {}).get('model', worker['model'])
    if reducer not in models:
        raise ValueError(f'reducer.model {reducer!r} is not defined under [models]')
    if worker['runtime'] != 'pi':
        raise ValueError('worker.runtime must be pi')
    if coordinator['runtime'] not in ('pi', 'codex'):
        raise ValueError('coordinator.runtime must be pi or codex')
    if coordinator['runtime'] == 'codex':
        if not features.get('codex_coordinator'):
            raise ValueError('coordinator.runtime = "codex" needs features.codex_coordinator = true (run install.sh again or edit your config)')
        if models[coordinator['model']]['api'] != 'openai-responses':
            raise ValueError('A Codex coordinator needs an openai-responses model')

    team_section = data.get('team', {})
    mode = team_section.get('mode', 'swarm')
    if mode not in ('swarm', 'single'):
        raise ValueError('team.mode must be swarm or single')
    if mode == 'single' and not features.get('single_mode'):
        raise ValueError('team.mode = "single" needs features.single_mode = true')
    if mode == 'single' and coordinator['runtime'] != 'pi':
        raise ValueError('Single mode runs the Pi runtime')
    max_workers = 0 if mode == 'single' else team_section.get('max_workers', 20)
    max_concurrent = team_section.get('max_concurrent', max_workers)
    if mode == 'swarm' and (type(max_workers) is not int or not 1 <= max_workers <= 1000):
        raise ValueError('team.max_workers must be 1..1000')
    if mode == 'swarm' and (type(max_concurrent) is not int or max_concurrent < 1):
        raise ValueError('team.max_concurrent must be a positive integer')
    max_concurrent = min(max_concurrent, max_workers)
    shared_limit = team_section.get('shared_line_limit', 4)
    if type(shared_limit) is not int or shared_limit < 1:
        raise ValueError('team.shared_line_limit must be a positive integer')
    task_models = []
    if team_section.get('task_models'):
        if not features.get('task_models'):
            raise ValueError('team.task_models needs features.task_models = true')
        task_models = list(team_section['task_models'])
        if worker['model'] not in task_models:
            task_models.insert(0, worker['model'])
        for key in task_models:
            if key not in models:
                raise ValueError(f'team.task_models: {key!r} is not defined under [models]')
            if models[key]['api'] not in APIS:
                raise ValueError(f'team.task_models: {key!r} has an unsupported api')
    task_models_session = team_section.get('task_models_session', 'separate')
    if task_models_session not in ('separate', 'shared'):
        raise ValueError('team.task_models_session must be "separate" or "shared"')
    if task_models_session == 'shared' and len({models[k]['api'] for k in task_models}) > 1:
        raise ValueError('team.task_models_session = "shared" needs task models with one api (one native session)')
    task_model_fields = team_section.get('task_model_fields', ['context', 'tools', 'model'])
    if not isinstance(task_model_fields, list) or not task_model_fields or set(task_model_fields) - {'context', 'tools', 'model'}:
        raise ValueError('team.task_model_fields must list some of "context", "tools", "model"')
    knowledge_scope = team_section.get('knowledge_scope', 'team')
    if knowledge_scope not in ('team', 'group'):
        raise ValueError('team.knowledge_scope must be "team" or "group"')
    push_updates = team_section.get('push_updates', True)
    if not isinstance(push_updates, bool):
        raise ValueError('team.push_updates must be true or false')
    worker_notes = team_section.get('worker_notes', True)
    if not isinstance(worker_notes, bool):
        raise ValueError('team.worker_notes must be true or false')
    shared_evidence = team_section.get('shared_evidence', 'team')
    if shared_evidence not in ('team', 'own'):
        raise ValueError('team.shared_evidence must be "team" or "own"')

    task_section = data.get('task', {})
    duration = parse_duration(task_section.get('time_limit', '2h'))
    check = None
    if task_section.get('check'):
        check = {'command': str(task_section['check']), 'timeout': parse_duration(task_section.get('check_timeout', '10m'))}
    protected = task_section.get('protected', [])
    if not isinstance(protected, list) or not all(isinstance(p, str) and p.strip() for p in protected):
        raise ValueError('task.protected must be a list of paths')
    protected = [p.strip().removeprefix('./').rstrip('/') for p in protected]
    for path in protected:
        if Path(path).is_absolute() or '..' in Path(path).parts or not path:
            raise ValueError(f'task.protected: {path!r} must be a path inside the project')
    evaluation = None
    section = data.get('evaluation')
    if section and section.get('command'):
        direction = section.get('direction', 'maximize')
        if direction not in ('maximize', 'minimize'):
            raise ValueError('evaluation.direction must be maximize or minimize')
        parallel = section.get('parallel', 4)
        if type(parallel) is not int or parallel < 1:
            raise ValueError('evaluation.parallel must be a positive integer')
        evaluation = {'command': str(section['command']), 'direction': direction,
                      'timeout': parse_duration(section.get('timeout', '10m')), 'parallel': parallel}

    pi = data.get('runtime', {}).get('pi', {})
    codex = data.get('runtime', {}).get('codex', {})
    isolation = data.get('isolation', {})
    if isolation.get('mode', 'none') not in ('none', 'bubblewrap'):
        raise ValueError('isolation.mode must be none or bubblewrap')
    ttl = data.get('gateway', {}).get('anthropic_cache_ttl', '1h')
    if ttl not in ('1h', '5m'):
        raise ValueError('gateway.anthropic_cache_ttl must be 1h or 5m')
    port = data.get('dashboard', {}).get('port', 8890)
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError('dashboard.port must be 0..65535')
    skills = [expand(p) for p in task_section.get('skills', [])]

    return {
        'id': run_id,
        'label': label or f'{Path(project).name}: {run_id}',
        'duration_seconds': duration,
        'project': str(Path(project).resolve()),
        'task': {'statement': statement, 'check': check, 'guidance': task_section.get('guidance'), 'skills': skills,
                 'protected': protected},
        'evaluation': evaluation,
        'team': {'mode': mode, 'max_workers': max_workers, 'max_concurrent': max_concurrent,
                 'shared_line_limit': shared_limit, 'task_models': task_models, 'task_models_session': task_models_session,
                 'task_model_fields': [f for f in ('context', 'tools', 'model') if f in task_model_fields],
                 'knowledge_scope': knowledge_scope, 'push_updates': push_updates, 'shared_evidence': shared_evidence,
                 'worker_notes': worker_notes},
        'coordinator': coordinator,
        'worker': worker,
        'reducer': {'model': reducer},
        'models': models,
        'providers': providers,
        'runtimes': {
            'pi': {'executable': expand(pi.get('executable', 'pi')), 'sol_pi': bool(pi.get('sol_pi', True)),
                   'sol_pi_path': expand(pi['sol_pi_path']) if pi.get('sol_pi_path') else None},
            'codex': {'executable': expand(codex.get('executable', 'codex')),
                      'auto_compact_tokens': int(codex.get('auto_compact_tokens', 128000))},
        },
        'isolation': {'mode': isolation.get('mode', 'none'),
                      'share_network': bool(isolation.get('share_network', False)),
                      'runtime_paths': [expand(p) for p in isolation.get('runtime_paths', [])],
                      'readonly_paths': [expand(p) for p in isolation.get('readonly_paths', [])],
                      'writable_paths': [expand(p) for p in isolation.get('writable_paths', [])],
                      'environment': {str(k): str(v) for k, v in isolation.get('environment', {}).items()},
                      'python': expand(isolation['python']) if isolation.get('python') else None},
        'gateway': {'anthropic_cache_ttl': ttl},
        'dashboard': {'port': port},
        'features': features,
    }


def models_for(config, actor):
    """Every model id an actor may call through the gateway."""
    models = config['models']
    handoff = config['worker'].get('model_handoff')
    if actor == 'main':
        keys = {config['coordinator']['model']}
        if config['team']['mode'] == 'single':
            keys.add(config['reducer']['model'])
    elif actor == MODEL_JUDGE:
        keys = {handoff['judge']} if handoff else set()
    else:
        keys = {config['worker']['model'], config['reducer']['model'], *config['team']['task_models']}
        if handoff:
            keys.add(handoff['to'])
            if handoff.get('upgrade_to'):
                keys.add(handoff['upgrade_to'])
    return {models[k]['id'] for k in keys}


def model_by_id(config, model_id):
    for entry in config['models'].values():
        if entry['id'] == model_id:
            return entry
    return None


def scored(config):
    return config.get('evaluation') is not None
