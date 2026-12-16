# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Worker controller: `python3 RUN/harness/swarm.py COMMAND ...`.

Task lifecycle for workers is work / report. Shared evidence, notes and (with a scorer) submit,
source, record and findings complete the set. The coordinator also uses submit to score a line.
"""
import argparse
import json
import os
import signal
import sys
from pathlib import Path

from .run import Run
from .util import read_json

HELP = 'Task lifecycle: work, then report. Run COMMAND --help for flags. No role, lease or acknowledgement commands.'


def parser_for(scored):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('work', help='Your current task, work line, shared evidence previews and peer updates')
    p = sub.add_parser('report', help='Report the current task and end your turn')
    p.add_argument('--outcome', choices=['done', 'negative', 'blocked', 'checkpoint'], required=True)
    p.add_argument('--note', required=True)
    p.add_argument('--task')
    p.add_argument('--needs-decision', action='store_true')
    p.add_argument('--used-evidence', default='')
    p.add_argument('--summary')
    p.add_argument('--files')
    p.add_argument('--result', help='A file in your work line holding the full output of an evaluation you ran; teammates read it by unfolding your report')
    if scored:
        p.add_argument('--candidate')
    p = sub.add_parser('evidence', help='Search or unfold shared evidence')
    p.add_argument('--query', default='')
    p.add_argument('--id')
    p.add_argument('--limit', type=int, default=8)
    p = sub.add_parser('board', help='board --task ID returns a task in full')
    p.add_argument('--task', required=True)
    sub.add_parser('summary', help="The coordinator's published summary")
    p = sub.add_parser('source', help="The code snapshot a shared report points to (--evidence ID [--file PATH])"
                       + (', or a scored candidate record (--candidate ID)' if scored else ''))
    p.add_argument('--evidence')
    p.add_argument('--file')
    if scored:
        p.add_argument('--candidate')
    p = sub.add_parser('adopt', help="Bring a shared report's code snapshot into your own work line (your line is backed up first)")
    p.add_argument('--evidence', required=True)
    p.add_argument('--files', help='Only these paths, comma-separated; default merges the whole snapshot')
    p = sub.add_parser('note', help='Message workers in your group')
    p.add_argument('--text', required=True)
    p.add_argument('--target')
    if scored:
        p = sub.add_parser('submit', help='Score the committed snapshot of a work line')
        p.add_argument('--line')
        p.add_argument('--file', help='A path inside the work line to submit (alternative to --line)')
        p.add_argument('--note', required=True)
        p = sub.add_parser('record', help='Record a reusable scored finding')
        for name in ('candidate', 'baseline', 'mechanism', 'conditions', 'note'):
            p.add_argument('--' + name, required=True)
        p.add_argument('--tags', default='')
        p = sub.add_parser('findings', help='Search scored findings')
        p.add_argument('--query', default='')
        p.add_argument('--after', type=int, default=0)
        p.add_argument('--limit', type=int, default=12)
    return parser


def submit_line(run, actor, args):
    lines = run.lines()
    if args.line:
        line = args.line
    elif args.file:
        line = lines.line_of(Path(args.file))
        if line is None:
            raise ValueError('That path is not inside a work line')
    else:
        line = lines.line_of(Path.cwd()) or (lines.directory(actor).name if lines.directory(actor) else None)
    if line is None:
        raise ValueError('No work line yet; run work first')
    if actor != 'main' and lines.directory(actor) != lines.path(line):
        raise PermissionError('Submit your own work line (' + str(lines.directory(actor)) + ')')
    return line


def execute(run, args):
    actor = run.actor()
    split = lambda text: [x.strip() for x in (text or '').split(',') if x.strip()]  # noqa: E731
    if args.command == 'evidence':
        return run.slots().evidence.read(actor, args.query, args.id, args.limit)
    if args.command == 'board':
        return run.slots().get(actor, args.task)
    if args.command == 'summary':
        return read_json(run.root / 'control' / 'global-summary.json', {})
    if args.command == 'source':
        if getattr(args, 'candidate', None):
            return run.store().source(actor, args.candidate)
        if not args.evidence:
            raise ValueError('source needs --evidence ID' + (' or --candidate ID' if run.scored else ''))
        return run.slots().source_evidence(actor, args.evidence, args.file)
    if args.command == 'findings':
        return run.store().search(actor, args.query, args.after, args.limit)
    if not run.running():
        raise RuntimeError('Run is not running')
    if args.command == 'work':
        if actor == 'main':
            raise ValueError('The coordinator uses coordinator_cli.py observe')
        return run.work_view(actor)
    if args.command == 'report':
        files = split(args.files) if args.files is not None else None
        return run.slots().report(actor, args.task or os.environ.get('SWARM_TASK_ID'), os.environ.get('SWARM_ACTOR_GENERATION', ''),
                                  args.outcome, args.note, getattr(args, 'candidate', None), args.needs_decision,
                                  split(args.used_evidence), args.summary, files, args.result)
    if args.command == 'adopt':
        return run.slots().adopt_evidence(actor, args.evidence, split(args.files) or None)
    if args.command == 'note':
        return run.store().note(actor, args.text, args.target)
    if args.command == 'submit':
        return run.submit(actor, submit_line(run, actor, args), args.note, timeout=max(60, run.remaining() + 120))
    if args.command == 'record':
        return run.store().discover(actor, {'candidate': args.candidate, 'baseline': args.baseline, 'mechanism': args.mechanism,
                                            'tags': split(args.tags), 'conditions': args.conditions, 'claim': args.note})
    raise ValueError('Unknown command')


def main(argv=None):
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    run = Run(os.environ['SWARM_ROOT'])
    args = parser_for(run.scored).parse_args(argv)
    try:
        result = execute(run, args)
    except (ValueError, KeyError, PermissionError, RuntimeError, OSError) as error:
        print(json.dumps({'ok': False, 'error': str(error), 'help': HELP}))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
