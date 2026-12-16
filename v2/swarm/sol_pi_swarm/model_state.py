# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Which model each worker task runs on, for the coordinator's view (control/task-models.json).

Written by the supervisor: the model a task starts on (the worker default or the coordinator's per-task choice)
and, with worker.model_handoff, each switch during the task (down to the cheaper model, or up again on escalation).
Shown in observe and in task reports as e.g. "sol", "sol→luna@20" (switched after 20 calls on sol) or
"sol→luna@20→sol@12". Only runs that choose models per task or hand off mid-task show it, so other runs see exactly
what they saw before.
"""
import threading
from pathlib import Path

from .util import read_json, write_json

_LOCK = threading.Lock()


def visible(config):
    return len(config['team']['task_models']) > 1 or bool(config['worker'].get('model_handoff'))


def _path(root):
    return Path(root) / 'control' / 'task-models.json'


def load(root):
    return read_json(_path(root), {}) or {}


def _update(root, task, values):
    with _LOCK:
        state = load(root)
        state.setdefault(task, {}).update(values)
        write_json(_path(root), state)


def record_start(root, task, worker, model):
    _update(root, task, {'worker': worker, 'start': model})


def record_switch(root, task, model, calls):
    with _LOCK:
        state = load(root)
        state.setdefault(task, {}).setdefault('switches', []).append({'to': model, 'after_calls': calls})
        write_json(_path(root), state)


def describe(entry):
    if not entry or not entry.get('start'):
        return None
    return entry['start'] + ''.join(f"→{s['to']}@{s['after_calls']}" for s in entry.get('switches', []))
