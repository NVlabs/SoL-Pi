# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""The interface between the harness and an agent runtime (the CLI that runs one actor turn).

The harness never imports runtime internals. A runtime adapter turns a turn request into a
command line, writes the runtime's own configuration files, and reads the runtime's JSON event
stream back into a few generic facts: did the model answer, did it fail, is a tool or a context
compaction in progress, which model and thinking level were used.
"""
import json
from pathlib import Path

TOKEN_ENV = 'SWARM_MODEL_TOKEN'


def records(path):
    """JSON lines of a file; unreadable lines are skipped."""
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(errors='replace').splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


class Runtime:
    name = 'runtime'

    def __init__(self, config):
        self.config = config

    # Setup ------------------------------------------------------------------------------------

    def version(self):
        """The runtime's version string, recorded in the run's provenance; never enforced."""
        raise NotImplementedError

    def prepare(self, root):
        """Write the runtime's configuration into the run (no model calls)."""

    def bind_gateway(self, root, url):
        """Point the runtime's model endpoints at the run's gateway."""

    def environment(self, root, env):
        """Environment variables the runtime needs (configuration directories, telemetry off)."""
        return env

    # Turns ------------------------------------------------------------------------------------

    def coordinator_command(self, root, session, prompt, resume_id=None):
        """(argv, stdin text or None) for one coordinator turn."""
        raise NotImplementedError

    def worker_command(self, root, session, prompt, model, thinking, tools=None):
        raise NotImplementedError

    # Event stream -----------------------------------------------------------------------------

    def classify(self, row):
        """'success', 'failure' or None for one event of the turn's JSON stream."""
        return None

    def error_text(self, row):
        return ''

    def marker(self, line):
        """'tool_start', 'tool_end', 'compaction_start', 'compaction_end' or None, from a raw line."""
        return None

    def terminal_error(self, log):
        """The model error a turn ended with, or None."""
        return None

    def had_success(self, log):
        return False

    def session_id(self, log):
        """A resumable session ID from a turn log (runtimes that resume by ID)."""
        return None
