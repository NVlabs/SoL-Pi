# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Compact controller output for the coordinator (observe) and for workers (work).

Every controller response stays in the agent's context and is re-read from the prompt cache on
each later model call. In the EdgeBench runs observe output was 76% of the coordinator context;
`work` alone was over half of the harness text in worker contexts. These views keep every ID,
score, state and timer an agent acts on and replace repeated long text with retrieval pointers:
inspect(task) returns a full report, source(candidate) a full record, evidence --id an entry.
"""
from pathlib import Path

SUMMARY_LIMIT = 200
RESULT_HEAD, RESULT_TAIL = 2000, 6000           # attached evaluation output kept in a report (head and tail)
FILES_LIMIT = 20
NOTE_PREVIEW = 300
BEST_NOTE_PREVIEW = 160
GOAL_PREVIEW = 300
EVALUATION_SUMMARY = 300
EVALUATION_KEEP = ('correct', 'score', 'reason')


def _int(value):
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value


def best(point):
    if not point:
        return point
    keep = ('version', 'candidate', 'line', 'commit', 'worker', 'score', 'correct', 'summary', 'elapsed_seconds')
    out = {k: point[k] for k in keep if point.get(k) is not None}
    if 'commit' in out:
        out['commit'] = out['commit'][:12]
    if 'elapsed_seconds' in out:
        out['elapsed_seconds'] = _int(out['elapsed_seconds'])
    out['note'] = (point.get('note') or '')[:BEST_NOTE_PREVIEW]
    return out


def worker_line(w):
    """One worker as text: 'w03 g1 ready active t12 (1609s of 2400s left) next t15'."""
    parts = [w['worker']]
    if w.get('group') is not None:
        parts.append(f"g{w['group']}")
    if w.get('lifecycle'):
        parts.append(w['lifecycle'])
    active, pending = w.get('active'), w.get('next')
    if active:
        parts.append(f"active {active['id']}" + (f" [{active['model']}]" if active.get('model') else '')
                     + f" ({max(0, int(active.get('checkpoint_in_seconds') or 0))}s of {active.get('seconds')}s left)")
    if pending:
        parts.append(f"next {pending['id']}" + (f" [{pending['model']}]" if pending.get('model') else '') + f" ({pending.get('seconds')}s)")
    return ' '.join(parts)


def board(summary):
    """observe result: state the coordinator acts on, long text replaced by retrieval pointers."""
    out = {k: _int(summary[k]) for k in ('elapsed_seconds', 'remaining_seconds') if k in summary}
    out.update({k: summary[k] for k in ('status', 'candidate_count') if k in summary})
    out['best'] = best(summary.get('best'))
    if summary.get('global_summary'):
        out['global_summary_updated'] = summary['global_summary'].get('updated')
    if 'unaccepted_improvements' in summary:
        out['unaccepted_improvements'] = [{k: x.get(k) for k in ('id', 'worker', 'score')} | {'note': (x.get('note') or '')[:160]}
                                          for x in summary['unaccepted_improvements']]
    usage = summary.get('usage')
    if usage:
        out['usage'] = {k: usage.get(k) for k in ('settled_usd',)}
        if usage.get('provider_errors'):
            out['usage']['provider_errors'] = usage['provider_errors']
    research = summary.get('research') or {}
    team = research.get('team')
    if team:
        out['team'] = {k: team.get(k) for k in ('capacity', 'max_concurrent_workers', 'allocated_workers', 'available_worker_slots',
                                                 'available_invocation_slots', 'idle_ready_workers')}
        out['team']['groups'] = [{'id': g.get('id'), 'name': g.get('name'), 'state': g.get('state')} for g in team.get('groups', [])]
        released = [w['id'] for w in team.get('workers', []) if w.get('state') == 'released']
        if released:
            out['team']['released_workers'] = released
    shown = [w for w in research.get('workers', []) if not team or w.get('lifecycle') != 'released']
    out['workers'] = [worker_line(w) for w in shown if w.get('active') or w.get('next')]
    idle = [w['worker'] + (f" ({w['lifecycle']})" if w.get('lifecycle') not in (None, 'ready') else '') for w in shown if not (w.get('active') or w.get('next'))]
    if idle:
        out['workers_without_task'] = ' '.join(idle)
    if 'unreviewed_total' in research:
        out['unreviewed_total'] = research['unreviewed_total']
    return out


def entry(item, result):
    """One feedback notification/decision without the repeated goal; the full report stays in inspect."""
    out = {k: item[k] for k in ('receipt', 'task', 'worker', 'outcome', 'needs_decision', 'candidate')}
    if item.get('model'):
        out['model'] = item['model']
    if result.get('summary'):
        out['summary'] = result['summary']
    out['note'] = item['note'][:NOTE_PREVIEW]
    if len(result.get('note') or '') > NOTE_PREVIEW:
        out['note_truncated'] = True
    if result.get('files'):
        out['files'] = result['files']
    if item.get('evaluation'):
        out['evaluation'] = {k: v for k, v in item['evaluation'].items() if k in ('correct', 'score')}
    return out


def packet(full, results):
    """Feedback packet; `results` maps task id to its stored result (for summary and files)."""
    out = {'notifications': [entry(x, results.get(x['task'], {})) for x in full['notifications']],
           'decisions': [entry(x, results.get(x['task'], {})) for x in full['decisions']],
           'counts': full['counts']}
    for key in ('paused_workers', 'oldest_decision_seconds'):
        if full.get(key):
            out[key] = _int(full[key])
    return out


def report_fields(summary, files):
    """Validate the worker's optional one-line summary and changed-file index."""
    fields = {}
    if summary is not None:
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError('summary must be non-empty text')
        summary = summary.strip()
        if len(summary) > SUMMARY_LIMIT:            # cut, do not refuse the report: details belong in the note
            summary = summary[:SUMMARY_LIMIT - 1] + '…'
        fields['summary'] = summary
    if files is not None:
        if not isinstance(files, list) or not all(isinstance(f, str) and f.strip() for f in files):
            raise ValueError('files must be a list of paths')
        if len(files) > FILES_LIMIT:
            raise ValueError(f'at most {FILES_LIMIT} files; list the ones the coordinator may need to read')
        cleaned = []
        for name in files:
            name = name.strip()
            if name.startswith('/') or '..' in name.split('/'):
                raise ValueError('files are paths relative to your work line')
            cleaned.append(name[:200])
        if cleaned:
            fields['files'] = cleaned
    return fields


def resolve_files(directory, files):
    """Line-relative report paths as absolute paths the coordinator can read."""
    return [str(Path(directory) / name) for name in files]


# ---- worker `work` view -----------------------------------------------------------------------

def evaluation(ev):
    if not isinstance(ev, dict):
        return ev
    out = {k: ev[k] for k in EVALUATION_KEEP if ev.get(k) is not None}
    if ev.get('summary'):
        out['summary'] = str(ev['summary'])[:EVALUATION_SUMMARY]
    return out


def evidence(view, seen):
    """Shared-evidence entries: new ones with compact evaluations, already-shown ones by ID only."""
    fresh, known = [], []
    for item in view.get('entries', []):
        if item['id'] in seen:
            known.append(item['id'])
        else:
            fresh.append({**item, 'evaluation': evaluation(item.get('evaluation'))})
    out = {'entries': fresh, 'rule': view.get('rule')}
    if known:
        out['already_shown'] = known
        out['unfold'] = 'evidence --id ID returns any entry in full'
    return out


def task(item, first):
    """The active task: full goal on its first `work`, then a preview with a pointer to the full text."""
    if not item or first:
        return item
    goal = item.get('goal') or ''
    out = {k: v for k, v in item.items() if k != 'goal'}
    out['goal_preview'] = goal[:GOAL_PREVIEW]
    if len(goal) > GOAL_PREVIEW:
        out['goal_truncated'] = True
        out['full_goal'] = f"board --task {item['id']}"
    return out


def work_header(fields):
    """The elapsed/remaining/status/best header of `work`, with long scorer feedback dropped."""
    out = dict(fields)
    if out.get('best'):
        out['best'] = best(out['best'])
    return out


def result_output(directory, path):
    """Read an evaluation output the worker saved in its work line (report --result PATH), bounded to its head and tail."""
    if directory is None:
        raise ValueError('report --result needs a work line')
    base = Path(directory).resolve()
    target = (base / path).resolve() if not str(path).startswith('/') else Path(path).resolve()
    if target != base and base not in target.parents:
        raise ValueError('--result must be a file inside your work line')
    if not target.is_file():
        raise ValueError(f'--result {path}: no such file in your work line')
    text = target.read_text(errors='replace')
    cut = len(text) > RESULT_HEAD + RESULT_TAIL
    kept = text[:RESULT_HEAD] + '\n[... cut ...]\n' + text[-RESULT_TAIL:] if cut else text
    return {'path': str(target.relative_to(base)), 'bytes': len(text.encode()), 'truncated': cut, 'text': kept}
