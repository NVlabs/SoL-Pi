# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Optional per-task choice of model, tools and context (the sub-agent tuple <I, C, T, M>).

Enabled when team.task_models lists more than the default worker model. Then every dispatch entry
may also set `model` (a key from that list), `tools` (a subset of the worker tools) and `context`
(curated evidence for this task); team.task_model_fields narrows that set. Without it, dispatch rejects
those fields. team.task_models_session = "shared" keeps one native session per worker across models (the
model is switched in place, as worker.model_handoff does); "separate" gives each model its own session.
"""
TOOL_UNIVERSE = ('read', 'bash', 'edit', 'write')
CONTEXT_LIMIT = 4000
DISPATCH_FIELDS = ('context', 'tools', 'model')


def enabled(config):
    return len(config['team']['task_models']) > 1


def fields(config):
    return tuple(config['team'].get('task_model_fields') or DISPATCH_FIELDS)


def model_pool(config):
    """Model key -> thinking level, default worker model first."""
    pool = {}
    for key in config['team']['task_models']:
        pool[key] = config['models'][key].get('thinking') or config['worker']['thinking']
    pool[config['worker']['model']] = config['worker']['thinking']
    return pool


def validate_entry(config, item):
    """Normalize the optional tuple fields of one dispatch entry; raise on invalid values."""
    fields = {}
    if 'context' in item:
        context = item['context']
        if not isinstance(context, str):
            raise ValueError('context must be text')
        if len(context) > CONTEXT_LIMIT:
            raise ValueError(f'context exceeds {CONTEXT_LIMIT} characters; keep only task-relevant evidence')
        if context.strip():
            fields['context'] = context
    if 'tools' in item:
        tools = item['tools']
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            raise ValueError('tools must be a list of tool names')
        unknown = set(tools) - set(TOOL_UNIVERSE)
        if unknown:
            raise ValueError('Unknown tools: ' + ', '.join(sorted(unknown)) + '; choose from ' + ', '.join(TOOL_UNIVERSE))
        selected = [t for t in TOOL_UNIVERSE if t in tools]
        if not selected:
            raise ValueError('A worker needs at least one tool')
        if set(selected) != set(TOOL_UNIVERSE):
            fields['tools'] = selected
    if 'model' in item:
        if item['model'] not in model_pool(config):
            raise ValueError('model must be one of: ' + ', '.join(model_pool(config)))
        if item['model'] != config['worker']['model']:
            fields['model'] = item['model']
    return fields


def launch(config, task):
    """(model key, thinking, tools or None, session suffix) for one worker invocation."""
    key = (task or {}).get('model') or config['worker']['model']
    thinking = model_pool(config)[key] if enabled(config) else config['worker']['thinking']
    tools = (task or {}).get('tools')
    # Separate native sessions per model so one session never switches provider, unless the run shares one.
    shared = config['team'].get('task_models_session') == 'shared'
    suffix = '' if shared or key == config['worker']['model'] else '--' + key
    return key, thinking, tools, suffix


def _price_table(config):
    rows = ['| model | id (thinking) | uncached in | cached in | cache write | output |', '|---|---|---:|---:|---:|---:|']
    for key, thinking in model_pool(config).items():
        price = config['models'][key].get('price') or {}
        cells = [f"${price[k]}" if k in price else '?' for k in ('input', 'cache_read', 'cache_write', 'output')]
        rows.append(f"| {key} | {config['models'][key]['id']} ({thinking}) | " + ' | '.join(cells) + ' |')
    return '\n'.join(rows) + '\n(USD per million tokens, comparison rates.)'


def coordinator_contract(config):
    default = config['worker']['model']
    choices = ' or '.join(f'"{m}"' for m in model_pool(config))
    allowed = fields(config)
    if allowed == ('model',):
        lines = ['PER-TASK MODEL (enabled for this run): every dispatch entry may set "model" for that worker invocation.']
    else:
        names = {'context': 'Context', 'tools': 'Tools', 'model': 'Model'}
        lines = ['SUB-AGENT TUPLE (enabled for this run): every dispatch entry defines a worker invocation as <Instruction, '
                 + ', '.join(names[f] for f in DISPATCH_FIELDS if f in allowed) + '>.',
                 '- goal (Instruction): the objective and its success criterion.']
    if 'context' in allowed:
        lines.append(f'- context (optional, <= {CONTEXT_LIMIT} chars): only task-relevant evidence the worker needs, e.g. "WORKED: ... / FAILED (avoid): ... / OPEN: ...". Curate; do not paste whole histories.')
    if 'tools' in allowed:
        lines.append(f'- tools (optional): a subset of {list(TOOL_UNIVERSE)}. Omit for the full set. Restrict only when it helps the task.')
    if 'model' in allowed:
        lines.append(f'- model (optional): {choices} (default "{default}"). Use the cheaper model for routine implementation, tuning and measurement; '
                     'choose a stronger one for hard reasoning, difficult debugging or critical integration where its quality is worth the cost.')
        if config['team'].get('task_models_session') == 'shared':
            lines.append('  The worker keeps its own session across models: the chosen model continues with everything the worker did before.')
        handoff = config['worker'].get('model_handoff')
        if handoff:
            lines.append(f'  During a task the runtime may also move a worker to "{handoff["to"]}" once the remaining work is routine. '
                         'observe shows each active task\'s model and task reports show the models used, e.g. "sol" or "sol→luna@20" '
                         '(moved after 20 model calls).')
        lines.append(_price_table(config))
    lines.append('Choose these per task from the evidence; there is no required mix.')
    return '\n'.join(lines)


WORKER_MODEL_CONTRACT = 'PER-TASK MODEL: the coordinator chose the model for this task; it continues your own session and work.'
WORKER_CONTRACT = """SUB-AGENT TUPLE: `work` may include `context` from the coordinator (curated evidence from earlier attempts: what worked, what failed, what is open). Read it before starting and follow it unless your own measurements contradict it; say so in your report if they do. Your tool set and model for this task were chosen by the coordinator."""


def worker_contract(config):
    return WORKER_MODEL_CONTRACT if fields(config) == ('model',) else WORKER_CONTRACT
