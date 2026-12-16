# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Coordinator controller: `python3 RUN/harness/coordinator_cli.py OPERATION [--json OBJ | --file PATH]`.

Fixed-schema operations through the coordinator's existing shell tool. A report counts as
delivered only after stdout is flushed; the last response is kept for the next turn's prompt.
"""
import argparse
import json
import os
import sys
from pathlib import Path

from .coordinator_tools import Adapter, tools_for
from .run import Run
from .util import write_json

HEADER = 'SWARM FEEDBACK V6 — delivery is not semantic approval\n'


def main(argv=None):
    run = Run(os.environ['SWARM_ROOT'])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=[t['name'] for t in tools_for(run.config)])
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--file')
    group.add_argument('--json', default='{}')
    args = parser.parse_args(argv)
    run.require_coordinator()
    if args.file:
        path = Path(args.file).resolve()
        if run.root not in path.parents:
            raise ValueError('Operation file must be inside this run')
        params = json.loads(path.read_text())
    else:
        params = json.loads(args.json)
    with run.lock('coordinator-cli'):
        adapter = Adapter(run)
        response = adapter.call(args.operation, params)
        write_json(run.root / 'control' / 'coordinator-last-response.json', response)
        sys.stdout.write(HEADER)
        sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(',', ':')) + '\n')
        sys.stdout.flush()
        if adapter.slots:
            adapter.slots.feedback.confirm([x['receipt'] for x in response['feedback']['notifications']])
        run.event('feedback_emitted', operation=args.operation, reports=len(response['feedback']['notifications']),
                  pending_decisions=response['feedback'].get('counts', {}).get('pending_decisions', 0))
    return 0 if response['ok'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
