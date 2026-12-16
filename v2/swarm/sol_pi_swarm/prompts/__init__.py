# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Coordinator and worker prompts.

The texts follow the prompts used in the EdgeBench runs (team protocol with compact output and
long waits). Only the parts that described a specific benchmark are generated from the
task configuration, in two variants: with a scorer (submit / promote) and without one (accept).
"""
import hashlib
import json
import os
from pathlib import Path

from .. import task_models

HERE = Path(__file__).parent
LONG_WAIT_MAX = 600
WATCH_MAX, WATCH_SETTLE_SECONDS = 8, 30   # as in coordinator_tools (observe's watch option)
MARKER = 'SWARM_DYNAMIC_TEAM_V1'


def _read(name):
    return (HERE / name).read_text()


def _controllers(root, config):
    """The two controller commands, run by the harness's own Python (never whatever python3 is on PATH)."""
    python = config.get('harness_python') or 'python3'
    return f'{python} {root}/harness/swarm.py', f'{python} {root}/harness/coordinator_cli.py'


def available(text):
    return {'availability': 'available', 'description': text}


def team_contract(config):
    scored = config.get('evaluation') is not None
    own = config['team'].get('shared_evidence', 'team') == 'own'
    return _read('team_contract.md').format(
        report_access=('Workers can retrieve only their own original reports; the coordinator reads all reports' if own else
                       'Workers can retrieve original reports and the code snapshot each one points to, and adopt a snapshot into their own work line'
                       + (', and read scored candidates directly' if scored else '')),
        attention='Candidate, blocked, checkpoint and explicitly escalated' if scored else 'Blocked, checkpoint and explicitly escalated',
        version_action='promotion of a candidate' if scored else 'version acceptance',
        protected=(', the scorer' if scored else '') + protected_files(config))


def protected_files(config):
    paths = config['task'].get('protected') or []
    if not paths:
        return ''
    return (', the protected files (' + ', '.join(paths[:20]) + (', ...' if len(paths) > 20 else '')
            + '; a check or score of a tree that changes them is refused)')


def evidence_contract(root, config, coordinator=False):
    worker = _controllers(root, config)[0]
    scored = config.get('evaluation') is not None
    if config['team'].get('shared_evidence', 'team') == 'own':
        if coordinator:
            return ('SHARED EVIDENCE (own reports only in this run): task reports enter run-global immutable evidence state, and you read all of '
                    'them. Workers read only their own reports: no worker can search, unfold, cite or receive a teammate\'s report. When a '
                    'worker needs what a teammate found, put it in that worker\'s assignment yourself. Author statements are attributed reports, '
                    'NOT independently verified conclusions.')
        return (f'EVIDENCE (own reports only in this run): your task reports enter run-global immutable evidence state that the coordinator '
                f'reads. You can read only your own reports: {worker} evidence --query TEXT searches them and evidence --id e-tNN unfolds one. '
                f'Teammates\' reports are not available to you; the coordinator passes on what you need in your assignments. When one of your '
                f'own earlier reports actually informs a result, report --used-evidence e-tNN and explain the use; citations require unfolding '
                f'during the current task. Task assignment and version recording authority otherwise remain unchanged.')
    source = (' source --candidate ID can access reported scored candidates without coordinator publication.' if scored else '')
    return (f'SHARED EVIDENCE V8: Task reports automatically enter run-global immutable evidence state, before coordinator review, each with the '
            f'reporter\'s code snapshot (its work line committed at report time). All groups can directly read it using {worker} evidence --query TEXT; '
            f'evidence --id e-tNN unfolds the exact report, assignment, snapshot{" and scored candidate if present" if scored else ""}. work includes bounded '
            f'latest previews with each reporter\'s one-line summary and snapshot. Previews may truncate qualifications: unfold before relying on them. '
            f'{worker} source --evidence e-tNN shows what that snapshot changed (add --file PATH to read a file at that commit); {worker} adopt --evidence '
            f'e-tNN [--files a,b] brings the snapshot, or only those files, into your own work line after backing your line up. Both work without '
            f'coordinator publication; reading evidence does NOT require adopting it.{source} Adopt when a teammate\'s snapshot carries something your '
            f'task needs, not on every new report. '
            f'Author statements are attributed reports, NOT independently verified conclusions; only referenced scorer fields have scorer support. '
            f'Preserve scope and uncertainty. Preserve independent work when useful. A preview marked result_attached carries a teammate\'s full '
            f'evaluation output: unfold it before repeating that measurement or choosing what to fix next. When evidence actually informs a result, '
            f'report --used-evidence e-tNN,e-tMM and explain the specific use in your note; citations require unfolding during the current task. '
            f'Do not add citations merely to inflate metrics. Main need not paraphrase or approve a report for peers to use its evidence. '
            f'Task assignment and version recording authority otherwise remain unchanged.')


def compact_contract(config):
    scored = config.get('evaluation') is not None
    return ('COMPACT CONTROLLER OUTPUT (enabled for this run): observe and every feedback packet are shortened. Each busy worker is one line with its '
            'active/next task IDs and seconds left (the goal you wrote is omitted); workers_without_task lists the rest; notes are cut to a preview; '
            'the best version shows its summary without long scorer feedback; IDs, scores, states and timers are complete. Each report carries the '
            "worker's one-line `summary` and, when given, `files` (absolute paths of what the worker changed; read them directly when you need the content). "
            'inspect --json {"task":"t23"} returns the full assignment and report'
            + ('; source --json {"candidate":"ID"} returns the full candidate record and scorer feedback' if scored else '')
            + '. Retrieve only when a decision depends on the detail. Read feedback on every response. Resolve consequential decisions before '
            'replenishing the affected worker. Ordinary reports require no approval, but use their evidence in future assignments.')


def lines_contract(root, config):
    scored = config.get('evaluation') is not None
    limit = config['team']['shared_line_limit']
    check = ' If the task has a check command, merge runs it on the result; a failed check also leaves the target unchanged.' if config['task'].get('check') else ''
    record = ('and submit it (submit --line NAME)' if scored else 'and record it as a delivered version (accept)')
    final = ('- Promotion accepts any scored candidate, including one you submitted yourself.' if scored
             else '- accept takes any line, including trunk after your own changes.')
    return (f'TEAM PROTOCOL V6 (work lines). Code lives in git work lines under {root}/lines/; trunk starts from the project as imported.\n'
            f'- You may edit, build and test code yourself in your own line (trunk by default), {record}. Do it yourself when that is faster than explaining it; '
            'delegate when work can run in parallel or needs an independent attempt.\n'
            '- Each dispatch entry may set "line": omit it to keep the worker\'s current line (new workers start on their own branch), give an existing line '
            'name to share it (edits are immediately visible to everyone on it), or "new:NAME" to cut a fresh branch from "source_line" (default trunk) for a '
            f'mutually exclusive approach. At most {limit} actors share one line; a full line refuses the join.\n'
            '- merge --json {"source":"NAME","target":"trunk"} integrates a line with git. A conflict returns the conflicting files and leaves the target '
            f'unchanged; resolve it in the source line and merge again.{check}\n'
            "- Shared lines need ownership: say in each goal which files or modules the worker owns. Use branches for anything that may break others' builds.\n"
            + final)


WORKER_LINES = ('TEAM PROTOCOL V6 (work lines). Your working directory is the work line given by `work` (field line, directory); it is a git checkout. '
                'If others share your line, their edits appear immediately: change only what your goal says you own, rebuild before trusting a failure in '
                "shared code, and never reset or rewrite others' files. The supervisor commits your line when a task ends.{submit} To bring another line's "
                'results in, ask the coordinator to merge, or report what should be merged.')
REPORT_INDEX = ('REPORT INDEX (enabled for this run): with report, add --summary "one line, <= 200 chars: outcome and key number" and --files path1,path2 '
                'listing the line-relative files you changed or produced that matter for the next decision (at most 20). The coordinator sees the summary and '
                'the file list first and reads the full note or files only when needed, so put the result and the measurement in the summary. '
                'When you ran an evaluation (the task\'s own evaluation tool, tests or a benchmark), save its full output in your work line and attach it with '
                '--result PATH: teammates read the measured details (which cases fail, per-metric numbers) by unfolding your report.')
COMPACT_WORK = ('COMPACT WORK OUTPUT (enabled for this run): `work` shows your task goal in full the first time and a preview afterwards; `board --task ID` '
                'returns the full task. Shared evidence you have already been shown is listed by ID under already_shown; `evidence --id ID` unfolds any entry. '
                'The best version omits long scorer feedback. Read large files in ranges with offset and limit after locating the relevant lines with rg or grep.')
V6_FEEDBACK = ('V6 feedback: ordinary measured negative reports are retained without requiring coordinator approval. If you need a decision, found reusable '
               'non-leading evidence, contradictory evidence, or want a cross-group combination, add --needs-decision to report and state the precise question. '
               '{attention} reports always require a decision. Do not fabricate candidates or mark blocked as ordinary negative. Read `summary` at task '
               'boundaries.')


def guidance(config):
    """How to size the team. The task's own guidance replaces the default."""
    if config['task'].get('guidance'):
        return config['task']['guidance']
    scoring = ' and by scoring runs' if config.get('evaluation') else ''
    return (f'The machine has {os.cpu_count()} CPUs shared by all workers{scoring}. Use parallel workers for distinct, independent hypotheses or separable '
            'parts of the work, and keep the team small enough that builds and tests do not starve each other. Capacity is an upper bound, not a target. '
            'The research window is fixed; monetary and token spending are not constrained.')


def evaluation_text(config):
    evaluation = config.get('evaluation')
    if evaluation:
        return (f"Every submission, by you or by any worker, is scored by the task scorer (`{evaluation['command']}`, direction: {evaluation['direction']}) "
                'and counts: any scored candidate can be promoted. Workers submit their own work lines whenever they have something worth scoring; do not '
                'reserve the scorer for yourself, ration submissions or ask workers to hold them back. Scoring runs in a fresh copy of the submitted work '
                f"line; up to {evaluation['parallel']} run at once and further submissions wait in a queue automatically. Each has a time limit of "
                f"{evaluation['timeout']} s; most finish sooner. Promotion records a candidate on its existing score (no re-run) as the next delivered "
                'version. Version 0 is the project as imported, with its own score.')
    check = config['task'].get('check')
    return ('There is no scorer. Judge progress from evidence: tests, builds, measurements and code review. accept records a work line\'s current commit '
            'as the next delivered version' + (f" after the check command (`{check['command']}`) passes" if check else '') +
            '. Record a version whenever the delivered result improves, not only at the end; the last recorded version is the result of the run.')


def task_brief(root, config):
    scored = config.get('evaluation') is not None
    statement = f'{root}/TASK.md'
    brief = {
        'objective': f'Complete the task described in {statement} as well as possible within the research window. The project is in the work lines under {root}/lines/ (trunk is the shared integration line).',
        'deliverables': ['A version of the project that the task scorer rates highly, recorded with promote' if scored
                         else 'A version of the project that completes the task, recorded with accept'],
        'acceptance_criteria': (['Better scorer result; formal acceptance only through promote, which records an already-scored candidate']
                                if scored else ["The task statement's requirements are met; formal acceptance only through accept"
                                                + (', which runs the check command first' if config['task'].get('check') else '')])
                               + ['Respect the supervisor time limit; verify the resulting artifact. Filling worker capacity is not an acceptance criterion.'],
        'constraints': ['The coordinator decides how the work is organized and owns integration and the final result; workers carry out the assignments they receive',
                        *(['Only the task scorer scores candidates; never fabricate or self-grade scores'] if scored else []),
                        'Respect the task statement and its rules'],
        'inputs': [statement],
        'bootstrap': ('Read the task and runtime contract. Before substantial execution, decide how to organize the work: what you do yourself and what '
                      'you delegate. Remain the active coordination center throughout the research window: act on feedback, unblock workers, adapt assignments '
                      'and expand useful parallel work. Use only short event-aware controller waits when nothing is actionable; never shell sleeps. Read '
                      'controller responses unfiltered. Adapt organization using your judgment and the evidence. ' + guidance(config)),
    }
    if config['team']['mode'] == 'single':
        brief['constraints'] = ['You work alone; there are no workers', *brief['constraints'][1:]]
        brief['bootstrap'] = 'Read the task and the runtime contract, form an approach, then implement, verify and record versions yourself until the deadline.'
    return brief


def runtime_contract(root, config):
    worker, coordinator = _controllers(root, config)
    scored = config.get('evaluation') is not None
    single = config['team']['mode'] == 'single'
    duration = config['duration_seconds']
    bindings = {
        'observe': available(f'Run the controller with positional operation observe (optional --json {{"wait_seconds":{LONG_WAIT_MAX}}}). Output is a human-readable '
                             'header plus typed JSON. Read feedback.notifications and feedback.decisions on EVERY response, including error responses. Do not '
                             'pipe/filter/parse with jq or Python. Runtime owns delivery receipts. inspect --json {"task":"t23"} retrieves the full report; '
                             'inspect --json {"query":"condition","after":0} searches all retained reports. A delivered report is NOT approved or understood automatically.'),
        'delegate': available('Write a local JSON file {"tasks":[{"worker":"w00","goal":"question; evidence; next decision","seconds":360}]} then run dispatch '
                              f'--file FILE.{" Optional baseline (a candidate ID) per entry." if scored else ""} Up to 40 independent entries; inspect failed count. '
                              'One active/next slot per worker. Two undelivered reports or one unresolved decision block only that worker\'s next start. Do not fill '
                              'seats without a useful independent task. cancel --json {"task":"t23","reason":"..."} revokes exact work. Task seconds may be any '
                              'positive integer up to the run budget; the supervisor clamps the invocation to the global deadline. Under team protocol v6 each entry '
                              'may set "line" (existing name to share, "new:NAME" to branch) and "source_line".'),
        'retrieve': available('Use coordinator_cli.py inspect --json {"task":"t23"} for a full task/result, inspect --json {"query":"condition","after":0} for '
                              'retained reports' + (f', and source --json {{"candidate":"ID"}} for a scored candidate. Optional scored finding search uses the separate '
                                                    f'worker/evidence CLI: {worker} findings --query TEXT' if scored else '') + '. Do not read other runs.'),
        'record': available('Write {"decisions":[{"task":"t23","decision":"followup","note":"reason and next action"}]} and run resolve --file FILE. Each entry '
                            f'succeeds/fails independently. {"Candidates, blocked" if scored else "Blocked"}/checkpoint and explicit escalations need decisions. '
                            'Ordinary negatives need no review but must inform new assignments. Defer needs a revisit condition. Followup needs dispatch. publish '
                            '--file FILE accepts {"summary":"current direction; conditional failures; implications"}.'),
        'validate': available(f'Anyone, including you, submits a work line with {worker} submit --line NAME --note TEXT (the line\'s committed snapshot is scored). '
                              'Inspect worker scoring receipts; promotion accepts any scored candidate.' if scored else
                              'There is no scorer. Validate with the project\'s own tests, builds and measurements, run by you or delegated to workers. Worker '
                              'reports are claims; inspect the evidence (files, outputs) before relying on them.'),
        'accept': available('source --json {"candidate":"ID"} returns the scored candidate record; promote --json {"candidate":"ID","note":"why legitimate"} '
                            'records a candidate that beats the current best as the next delivered version. resolve.accept is NOT promotion. Worker scoring '
                            'commands stay on swarm.py; do not edit the version history yourself.' if scored else
                            'accept --json {"line":"trunk","note":"what this version delivers"} records the line\'s current commit as the next delivered version'
                            + (' after the check command passes' if config['task'].get('check') else '') +
                            '. resolve.accept only records your decision on a report; it is NOT version acceptance. Do not edit the version history yourself.'),
        'wait': available(f'observe --json {{"wait_seconds":{LONG_WAIT_MAX}}} blocks until something needs you: a new report, a pending decision, or a worker '
                          f'that has newly become idle. It returns at once when any of these exists, and after {LONG_WAIT_MAX} s at most. Use it whenever '
                          'nothing consequential is actionable, instead of short repeated waits. Run it as a command of its own: chained with other '
                          'commands it is cut at the short shell bound. If you started a background job yourself, add "watch":[PID or result file, ...] '
                          f'(up to {WATCH_MAX}) and the wait also ends when that process exits or that file has changed and then stayed unchanged for '
                          f'{WATCH_SETTLE_SECONDS} s; the response shows the end of each watched file. Process outstanding decisions first. Return a short '
                          'coordinator handoff at coherent boundaries; the same session resumes until deadline.'),
        'team': available('team --json {"action":"create_group","request_id":"your-unique-id","name":"your chosen name"}; create_worker accepts optional group '
                          'ID. move accepts worker and group (null for ungrouped); close_group accepts group. handoff, stop, release accept worker and reason; '
                          'resume accepts worker. Each mutation requires a unique request_id; reuse it only for an exact retry. Returned IDs are authoritative. '
                          'observe includes lifecycle state, groups, tasks and resource limits. No workers exist initially. Use stopped workers with resume or '
                          'create new workers after release.'),
        'merge': available('merge --json {"source":"NAME","target":"trunk"}; lines --json {} lists lines and members; close_line --json {"line":"NAME"} closes an empty line.'),
    }
    contract = {
        'run_id': config['id'], 'workers': [], 'groups': [],
        'budget_and_stop_rule': (f'{duration} research wall-clock seconds. No monetary or token-spend cap; usage/cost are recorded only. Use the available time '
                                 'for useful work, done yourself or delegated, reconsidering opportunities after milestones; passing performance gates alone does not end the '
                                 'research window. Team capacity is an upper bound, not a target.'),
        'state_location': f'{root}/control/research.sqlite via controller; no direct database writes',
        'authorized_actions': ['Plan, propose improvement methods, delegate and assess evidence', 'Read current-run artifacts; write coordination notes',
                               'Create, regroup, hand off, stop, resume and release workers through team operations within capacity',
                               'Edit, build, test and ' + ('submit' if scored else 'accept') + ' code in your own work line; merge work lines'],
        'controller': coordinator,
        'shared_task_contract': team_contract(config),
        'bindings': bindings,
        'instruction_audit_marker': MARKER,
        'transport': 'Local coordinator CLI; research model traffic uses the run-local admission gateway.',
        'shared_evidence_contract': evidence_contract(root, config, coordinator=True),
        'compact_output_contract': compact_contract(config),
        'dynamic_swarm': True,
        'capacity': {'workers': config['team']['max_workers'], 'concurrent_workers': config['team']['max_concurrent']},
        'team_protocol_contract': lines_contract(root, config),
        'coordinator_long_wait': f'Idle observe waits are event-driven up to {LONG_WAIT_MAX} s; each wake-up costs a full context read, so prefer one long wait over repeated short polls.',
        'parallelism_guidance': guidance(config),
        'team_organization': ('Organize the work by its structure (see "Choosing how to organize the work" in your policy). Create, group, assign and '
                              'release workers only for useful work; capacity is an upper bound, not a target.'),
        'evaluation': evaluation_text(config),
    }
    if task_models.enabled(config):
        contract['subagent_tuple_contract'] = task_models.coordinator_contract(config)
        names = [f'"{f}"' for f in task_models.fields(config)]
        listed = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]
        bindings['delegate']['description'] += f' Each entry may also set {listed} (see subagent_tuple_contract).'
    if config['task'].get('skills'):
        contract['skills'] = skills_text(root, config)
    if single:
        for name in ('team', 'merge', 'delegate', 'record'):
            bindings.pop(name)
        bindings['observe'] = available('observe --json {} returns elapsed and remaining time, the current best version and recent events.')
        bindings['wait'] = available('There is nothing to wait for; keep working until the deadline.')
        bindings['validate']['description'] = bindings['validate']['description'].replace('Anyone, including you, submits', 'Submit')
        for key in ('shared_task_contract', 'shared_evidence_contract', 'compact_output_contract', 'team_protocol_contract', 'coordinator_long_wait',
                    'parallelism_guidance', 'team_organization', 'capacity', 'subagent_tuple_contract'):
            contract.pop(key, None)
        contract['authorized_actions'] = ['Read, edit, build and test the project in your work line (trunk)',
                                          ('Submit candidates and promote improvements' if scored else 'Record delivered versions with accept')]
        contract['dynamic_swarm'] = False
    return contract


def skills_text(root, config):
    paths = ', '.join(f'{root}/resources/{Path(p).name}/SKILL.md' for p in config['task']['skills'])
    return (f'Skills are available to coordinator and workers at {paths}. Read the relevant SKILL.md and use its local references and tools as needed. '
            'A skill is guidance, not evidence that a technique helps this task; it does not override this division of responsibility.')


def coordinator_policy(root, config):
    """The coordinator's system prompt: generic policy plus the trusted runtime contract."""
    policy = _read('single_policy.md' if config['team']['mode'] == 'single' else 'coordinator_policy.md')
    return policy + '\n\n# Trusted Runtime Contract\n\n' + json.dumps(runtime_contract(root, config), ensure_ascii=False, indent=2)


def policy_sha256(root, config):
    policy = _read('single_policy.md' if config['team']['mode'] == 'single' else 'coordinator_policy.md')
    return hashlib.sha256(policy.encode()).hexdigest()


def coordinator_prompt(root, config, turn):
    """The coordinator's user message: the task brief first, then a short wake-up on later turns."""
    if turn == 1:
        return '# Task Brief\n\n' + json.dumps(task_brief(root, config), ensure_ascii=False, indent=2)
    text = ('Resume your coordinator role under the unchanged operating policy and Runtime Contract. '
            'Reconcile authoritative state, consume relevant deltas, and take the next consequential action.\n'
            + json.dumps({'last_decision_cursor': f'coordinator-turn-{turn - 1}',
                          'event_refs': ['Use the authoritative state and evidence to decide what to do next.']}, ensure_ascii=False))
    last = Path(root) / 'control' / 'coordinator-last-response.json'
    if last.exists():
        text += '\nLast emitted feedback (may repeat; delivery is NOT approval):\n' + json.dumps(json.loads(last.read_text())['feedback'])
    return text


def worker_task_block(root, config):
    worker = _controllers(root, config)[0]
    evaluation, check = config.get('evaluation'), config['task'].get('check')
    text = f'TASK: read {root}/TASK.md for the full statement. Work only in your work line (the directory given by work).\n'
    if evaluation:
        text += (f'Evaluate a version with: {worker} submit --note TEXT  (run from your work line). This commits your line and sends its snapshot to the task '
                 f"scorer; inspect correct, score, summary and feedback in the result. Each submission runs the scoring command (`{evaluation['command']}`) "
                 f"in a fresh copy; submit whenever you have a version worth scoring, since every submission counts and extra submissions wait in a "
                 f"queue automatically. Scoring has a time limit of {evaluation['timeout']} s and usually finishes sooner; test locally first when you can.\n")
    else:
        text += ('There is no scorer: verify your work with the project\'s own tests, builds or measurements, and report the evidence (commands and results) '
                 'so the coordinator can decide what to accept.\n')
    if check:
        text += f"The coordinator only records versions that pass the check command `{check['command']}`; run it before you report a result as done.\n"
    text += ('Large input files are shared read-only between work lines; copy one before modifying it. Report through the controller as usual. Never write '
             'outside your work line, contact other services, or alter the harness' + (' or the scorer' if evaluation else '') + '.\n')
    return text


def sharing_text(config):
    """How workers share what they learn (team.worker_notes, team.knowledge_scope, team.push_updates)."""
    if not config['team'].get('worker_notes', True):
        text = ('Notes between workers are off in this run: you cannot message teammates. Put what you learn in your report; the coordinator '
                'passes on what others need.' + (' Findings you record stay inside your group.' if config['team'].get('knowledge_scope', 'team') == 'group'
                                                  else ' Findings you record are visible to the whole team.'))
    elif config['team'].get('knowledge_scope', 'team') == 'group':
        text = 'For peer communication use note --text TEXT [--target same-group-worker]; notes and findings stay inside your group.'
    else:
        text = ('Share with note --text TEXT [--target WORKER]: without a target it reaches your group, or the whole team when you have no group. '
                'Findings you record are visible to the whole team. When you establish something a teammate working on another part would need '
                '(how the evaluation behaves, why a test fails, a constraint or a dead end), share it right away with note or record instead of '
                'holding it for your report.')
    if config['team'].get('push_updates', True):
        text += (' Teammates\' notes, findings, scored candidates and reports, a new team best and coordinator summary updates are pushed to you '
                 'between steps as TEAM UPDATES; use what bears on your task.')
    return text


def worker_prompt(root, config, wid, turn, model=None, thinking=None):
    worker = _controllers(root, config)[0]
    scored = config.get('evaluation') is not None
    sol_pi = config['runtimes']['pi']['sol_pi']
    model = model or config['models'][config['worker']['model']]['id']
    thinking = thinking or config['worker']['thinking']
    extra = worker_task_block(root, config) + '\n'
    if config['task'].get('skills'):
        extra += skills_text(root, config) + '\n'
    extra += 'Read work between experiments for lifecycle requests; a handoff asks you to preserve context, report and end this invocation.\n'
    extra += V6_FEEDBACK.format(attention='Candidates, blocked and checkpoint' if scored else 'Blocked and checkpoint') + '\n'
    extra += evidence_contract(root, config) + '\n'
    if task_models.enabled(config):
        extra += task_models.worker_contract(config) + '\n'
    extra += REPORT_INDEX + '\n' + COMPACT_WORK + '\n'
    extra += WORKER_LINES.format(submit=' submit scores your line\'s current snapshot.' if scored else '') + '\n'
    extra += team_contract(config) + '\n'
    extra += f'Authoritative lifecycle contract: {root}/control/team-contract.md\n'
    if turn > 1:
        return extra + (f'Resume as {wid} under the unchanged task and shared team contract. The supervisor has assigned a NEW task identity; your previous '
                        f'task is history, not permission to keep working on it. FIRST run {worker} work. Follow its exact goal, baseline, inputs and '
                        'checkpoint time. Preserve useful notes and artifacts, but do not silently continue an old objective.\n'
                        f'Use the same controller to {"submit scored candidates and " if scored else ""}report --outcome done|negative|blocked|checkpoint '
                        f'--note "evidence; limits; next decision"{" [--candidate ID]" if scored else ""}. Report before the task checkpoint and END THIS TURN '
                        'immediately after reporting. Analytical work may report without a candidate. No manual claims, leases, role budgets, digests or '
                        'acknowledgements. Do not create extra model agents, alter protected files, use historical solutions, or change proxy/auth/model/effort. '
                        f'Read {root}/control/team-contract.md if the agreement is no longer clear. Turn {turn}.')
    runtime = f'{"SoL-Pi" if sol_pi else "Pi"}/{model} {thinking}'
    prompt = extra + (f'You are {wid}, one of the authorized {runtime} workers, with membership shown by work/observe. Do not launch additional agents or '
                      'change model, effort, proxy or credentials.\n'
                      f'Controller: {worker}\n'
                      'Your assignment is already started by the supervisor. FIRST run work. Use its exact baseline, goal and remaining checkpoint time; do '
                      'not pursue an unrelated broad rewrite. If returning to an existing native session, prior unfinished tasks are history, not permission '
                      'to continue them.\n'
                      f'report --outcome done|negative|blocked|checkpoint --note "evidence; limitations; next decision"{" [--candidate ID]" if scored else ""} '
                      'returns your current task. Task identity comes from the supervisor; do not invent IDs or renew leases. After report, give a one-line '
                      'handoff and END THIS TURN; the supervisor handles later assignments.\n')
    if scored:
        prompt += ('For scored reusable findings, optionally use record --candidate ID --baseline ID --mechanism TEXT --conditions TEXT --note TEXT '
                   '[--tags label1,label2]. ')
    prompt += sharing_text(config) + (' No steward/digest/ack duties. Analytical results may be reported without a candidate; distinguish measured '
                                        'facts from suggestions.\n')
    if scored:
        prompt += 'source --candidate ID retrieves authorized scored candidates. '
    prompt += ('Do not browse sibling work lines. ' + ('Use SoL-Pi mechanisms naturally, not to inflate counts. ' if sol_pi else '') + f'Turn {turn}.')
    return prompt


def single_prompt(root, config, turn):
    if turn > 1:
        return ('Continue the task under the unchanged policy and Runtime Contract. Check observe for the remaining time, then keep working. '
                'Record a version whenever the delivered result improves. Turn ' + str(turn) + '.')
    return '# Task Brief\n\n' + json.dumps(task_brief(root, config), ensure_ascii=False, indent=2)
