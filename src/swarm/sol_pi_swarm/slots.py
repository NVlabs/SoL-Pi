# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""One active and one next task per worker; explicit, bounded result handoff.

Uses the run's transactional store, not another service, queue or agent layer. There is no
semantic planner, worker-role budget, model-maintained lease or message acknowledgement.
"""
import json

from . import compact, model_state, task_models
from .evidence import EvidenceState
from .feedback import Feedback
from .lines import Lines
from .team import Team
from .util import bounded, packed

TERMINAL = {'done', 'negative', 'blocked', 'checkpoint', 'cancelled', 'superseded'}


class Slots:
    def __init__(self, store):
        self.store = store
        self.config = store.config
        self.clock = store.clock
        with store.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS work_views(worker TEXT, task TEXT, created REAL, PRIMARY KEY(worker,task))')
        self.feedback = Feedback(store)
        self.evidence = EvidenceState(store)
        self.team = Team(store)
        self.lines = Lines(store.root, self.config)

    def assign(self, actor, worker, goal, baseline=None, seconds=None, findings=None, context=None, tools=None, model=None, line=None, source_line=None):
        if actor != 'main':
            raise PermissionError('Only coordinator assigns tasks')
        group = self.store.actor(worker)
        if group is None:
            raise ValueError('Assign to a worker')
        goal = bounded(goal, 'task contract', 3000)
        maximum = self.config['duration_seconds']
        seconds = maximum if seconds is None else seconds
        if type(seconds) is not int or not 1 <= seconds <= maximum:
            raise ValueError(f'Task allowance is 1..{maximum} seconds')
        if baseline is not None:
            if not self.config.get('evaluation'):
                raise ValueError('baseline names a scored candidate; this run has no scorer')
            self.store.artifact(baseline)
        findings = findings or []
        if not isinstance(findings, list) or len(findings) > 4:
            raise ValueError('At most four input finding references')
        data = {'target': worker, 'group': group, 'kind': 'work', 'goal': goal, 'baseline': baseline,
                'seconds': seconds, 'findings': findings, 'issuer': 'main'}
        # Optional fields stay absent unless used, so plain records keep one shape.
        data.update({k: v for k, v in (('context', context), ('tools', tools), ('model', model)) if v})
        data.update({k: v for k, v in (('line', line), ('source_line', source_line)) if v})
        with self.store.db() as c:
            self.team.ready(c, worker)
            row = self.team.row(c, worker)
            group = row['gid'] if row['gid'] is not None else -row['seq']
            data['group'] = group
            for fid in findings:
                finding = c.execute('SELECT * FROM findings WHERE id=?', (fid,)).fetchone()
                if not finding:
                    raise ValueError('Unknown finding ' + str(fid))
            pending = c.execute("SELECT * FROM tasks WHERE worker=? AND state='pending'", (worker,)).fetchone()
            if pending and json.loads(pending['data']) == data:
                return {'id': pending['id'], 'state': 'pending', 'duplicate': True, **data}
            if pending:
                c.execute("UPDATE tasks SET state='superseded',result=? WHERE id=?",
                          (packed({'note': 'Replaced by newer coordinator assignment', 'review': {'decision': 'replaced'}}), pending['id']))
                self.store._event(c, 'task_superseded', task=pending['id'], worker=worker)
            tid = 't' + str(c.execute('SELECT COALESCE(MAX(rowid),0)+1 FROM tasks').fetchone()[0])
            c.execute("INSERT INTO tasks(id,gid,kind,baseline,data,state,priority,created,worker) VALUES(?,?,?,?,?,'pending',0,?,?)",
                      (tid, group, 'work', baseline, packed(data), self.clock(), worker))
            self.store._event(c, 'task_requested', task=tid, worker=worker, issuer=actor)
        return {'id': tid, 'state': 'pending', **data}

    def start(self, worker, generation, deadline_epoch):
        self.store.actor(worker)
        with self.store.db() as c:
            if self.feedback.blocked(c, worker):
                return None
            if c.execute("SELECT 1 FROM tasks WHERE worker=? AND state='leased'", (worker,)).fetchone():
                raise RuntimeError('Previous invocation must hand off before starting another task')
            row = c.execute("SELECT * FROM tasks WHERE worker=? AND state='pending'", (worker,)).fetchone()
            if not row:
                return None
            if not self.team.claim(c, worker, generation):
                return None
            data = json.loads(row['data'])
            now = self.clock()
            if deadline_epoch <= now:
                c.execute('UPDATE team_workers SET generation=NULL WHERE id=?', (worker,))
                self.store._event(c, 'invocation_released', worker=worker, generation=generation, state='ready')
                return None
            data.update(started_at=now, checkpoint_at=min(now + data['seconds'], deadline_epoch),
                        deadline_at=min(now + data['seconds'] + 60, deadline_epoch))
            c.execute("UPDATE tasks SET state='leased',data=?,generation=?,expires=?,attempts=attempts+1 WHERE id=?",
                      (packed(data), generation, data['deadline_at'], row['id']))
            for fid in data['findings']:
                f = c.execute('SELECT * FROM findings WHERE id=?', (fid,)).fetchone()
                self.store._deliver(c, worker, 'finding', fid, {'id': fid, **json.loads(f['data'])})
            self.store._event(c, 'task_claimed', task=row['id'], worker=worker)
            return {'id': row['id'], **data}

    def current(self, worker):
        with self.store.db() as c:
            row = c.execute("SELECT * FROM tasks WHERE worker=? AND state='leased'", (worker,)).fetchone()
            updates = c.execute('SELECT * FROM deliveries WHERE recipient=? AND seen IS NULL ORDER BY id LIMIT 8', (worker,)).fetchall()
            for item in updates:
                c.execute('UPDATE deliveries SET seen=? WHERE id=?', (self.clock(), item['id']))
        task = {'id': row['id'], **json.loads(row['data'])} if row else None
        if task:
            task['seconds_to_checkpoint'] = max(0, task['checkpoint_at'] - self.clock())
        line = None
        directory = self.lines.directory(worker)
        if directory is not None:
            mine = next((x for x in self.lines.overview()['lines'] if x['name'] == directory.name), None)
            line = {'line': directory.name, 'directory': str(directory),
                    'shared_with': [m for m in (mine or {}).get('members', []) if m != worker]}
        with self.store.db() as c:
            seen = {r[0] for r in c.execute("SELECT DISTINCT evidence FROM evidence_use WHERE actor=? AND action IN ('preview','unfold')", (worker,))}
            first = bool(task) and c.execute('INSERT OR IGNORE INTO work_views VALUES(?,?,?)', (worker, task['id'], self.clock())).rowcount == 1
        shared = compact.evidence(self.evidence.read(worker), seen)
        task = compact.task(task, first)
        return {'shared_evidence': shared, **({'work_line': line} if line else {}), 'task': task,
                'peer_updates': [{'kind': u['kind'], 'data': json.loads(u['data'])} for u in updates],
                'instruction': 'Report this task before its checkpoint, then end this model turn. No new task is claimed here.'}

    def state(self, task_id):
        with self.store.db() as c:
            row = c.execute('SELECT state FROM tasks WHERE id=?', (task_id,)).fetchone()
        return row[0] if row else None

    def get(self, actor, task_id):
        group = self.store.actor(actor)
        with self.store.db() as c:
            row = c.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not row:
            raise ValueError('Unknown task')
        if actor != 'main' and row['worker'] != actor and row['gid'] != group:
            raise PermissionError('Task belongs to another group')
        return {'id': row['id'], 'worker': row['worker'], 'state': row['state'],
                'assignment': json.loads(row['data']), 'result': json.loads(row['result']) if row['result'] else None}

    def report(self, worker, task_id, generation, outcome, note, candidate=None, needs_decision=False, used_evidence=None, summary=None, files=None,
               result=None):
        if outcome not in {'done', 'negative', 'blocked', 'checkpoint'}:
            raise ValueError('Invalid outcome')
        note = bounded(note, 'result and next decision', 1600)
        index = compact.report_fields(summary, files)
        attached = compact.result_output(self.lines.directory(worker), result) if result else None
        if index.get('files'):
            directory = self.lines.directory(worker)
            if directory is not None:
                index['files'] = compact.resolve_files(directory, index['files'])
        if candidate and not self.config.get('evaluation'):
            raise ValueError('This run has no scorer; report without a candidate')
        # Reports can be analytical; candidate evidence is optional, never fabricated.
        evidence = self.store.source(worker, candidate) if candidate else None
        result = {'outcome': outcome, 'note': note, 'candidate': candidate,
                  'evaluation': evidence['evaluation'] if evidence else None, 'review': None, 'reported_at': self.clock()}
        if type(needs_decision) != bool:
            raise ValueError('needs_decision must be boolean')
        result['needs_decision'] = needs_decision
        result.update(index)
        result['used_evidence'] = used_evidence or []
        if attached is not None:
            result['result_output'] = attached
        snapshot = self._snapshot(worker, f'{worker} reports {task_id}')
        if snapshot:
            result['snapshot'] = snapshot
        with self.store.db() as c:
            row = c.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row or row['worker'] != worker or row['generation'] != generation:
                raise PermissionError('Report does not belong to this worker invocation')
            if row['state'] != 'leased':
                previous = json.loads(row['result']) if row['result'] else {}
                if row['state'] == outcome and all(previous.get(k) == result.get(k) for k in ('outcome', 'note', 'candidate', 'needs_decision')):
                    return {'id': task_id, 'state': row['state'], 'duplicate': True}
                raise PermissionError('Task is no longer active; stale report cannot change it')
            self.evidence.cite(c, worker, task_id, used_evidence or [])
            self.evidence.admit(c, row, result)
            c.execute('UPDATE tasks SET state=?,result=? WHERE id=?', (outcome, packed(result), task_id))
            self.feedback.record(c, task_id, worker, result)
            self.store._event(c, 'task_finished', task=task_id, worker=worker, outcome=outcome)
        return {'id': task_id, 'state': outcome, 'result': result, 'next_action': 'End your model turn now; supervisor will dispatch the next assignment.'}

    def _snapshot(self, worker, message):
        """Commit and pin the reporting worker's line so the report points to the exact code it describes."""
        directory = self.lines.directory(worker)
        if directory is None:
            return None
        try:
            point = self.lines.snapshot(directory.name, message)
        except (RuntimeError, ValueError, OSError):
            return None
        return {'line': point['line'], 'commit': point['commit']}

    def source_evidence(self, worker, eid, path=None):
        snap = self.evidence.snapshot(worker, eid, 'source')
        if path:
            return {'evidence': eid, 'owner': snap['owner'], **self.lines.file_at(snap['commit'], path)}
        return {'evidence': eid, 'owner': snap['owner'], 'line': snap['line'], **self.lines.snapshot_changes(snap['commit']),
                'read_a_file': f'source --evidence {eid} --file PATH', 'adopt': f'adopt --evidence {eid} [--files a,b]'}

    def adopt_evidence(self, worker, eid, files=None):
        snap = self.evidence.snapshot(worker, eid, 'adopted')
        return {'evidence': eid, 'owner': snap['owner'], **self.lines.adopt(worker, snap['commit'], files, label=f'{eid} ({snap["owner"]})')}

    def checkpoint(self, worker, task_id, generation, note):
        """Supervisor fallback after the exact invocation exits; never calls a model."""
        with self.store.db() as c:
            row = c.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row or row['worker'] != worker or row['generation'] != generation or row['state'] != 'leased':
                return
            data = json.loads(row['data'])
            result = {'outcome': 'checkpoint', 'note': note[:1600], 'candidate': None, 'evaluation': None,
                      'review': None, 'reported_at': self.clock(), 'automatic': True,
                      'baseline': data.get('baseline'), 'work_preserved': True}
            snapshot = self._snapshot(worker, f'{worker} checkpoint {task_id}')
            if snapshot:
                result['snapshot'] = snapshot
            self.evidence.admit(c, row, result)
            c.execute("UPDATE tasks SET state='checkpoint',result=? WHERE id=?", (packed(result), task_id))
            self.feedback.record(c, task_id, worker, result)
            self.store._event(c, 'task_checkpoint', task=task_id, worker=worker)

    def cancel(self, actor, task_id, reason):
        if actor != 'main':
            raise PermissionError('Only coordinator cancels tasks')
        reason = bounded(reason, 'cancellation reason', 1000)
        with self.store.db() as c:
            row = c.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row:
                raise ValueError('Unknown task')
            if row['state'] not in ('pending', 'leased'):
                return {'id': task_id, 'state': row['state'], 'unchanged': True}
            result = {'outcome': 'cancelled', 'note': reason, 'review': {'decision': 'cancelled', 'actor': 'main'}, 'reported_at': self.clock()}
            c.execute("UPDATE tasks SET state='cancelled',result=? WHERE id=?", (packed(result), task_id))
            self.store._event(c, 'task_cancelled', task=task_id, worker=row['worker'], reason=reason)
        return {'id': task_id, 'state': 'cancelled', 'effect': 'Supervisor will stop only this task invocation; files and submitted candidates remain.'}

    def review(self, actor, task_id, decision, note):
        if actor != 'main':
            raise PermissionError('Only coordinator reviews results')
        if decision not in ('accept', 'followup', 'defer', 'reject'):
            raise ValueError('Invalid review decision')
        note = bounded(note, 'disposition and next action', 1000)
        with self.store.db() as c:
            row = c.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row or row['state'] not in TERMINAL or not row['result']:
                raise ValueError('Task has no terminal report')
            result = json.loads(row['result'])
            review = {'decision': decision, 'note': note, 'at': self.clock()}
            if result.get('review'):
                return {'id': task_id, 'review': result['review'], 'unchanged': True}
            result['review'] = review
            c.execute('UPDATE tasks SET result=? WHERE id=?', (packed(result), task_id))
            c.execute('UPDATE feedback SET resolved=? WHERE task=?', (self.clock(), task_id))
            self.store._event(c, 'result_reviewed', task=task_id, decision=decision)
        return {'id': task_id, 'review': review, 'note': 'Follow-up requires dispatch; accepting a report does not record a new version.'}

    def board(self):
        with self.store.db() as c:
            rows = list(c.execute('SELECT * FROM tasks ORDER BY created,id'))
        now = self.clock()
        workers, reports = [], []
        models = model_state.load(self.store.root) if model_state.visible(self.config) else None
        snapshot = self.team.snapshot()
        for member in snapshot['workers']:
            wid = member['id']
            owned = [r for r in rows if r['worker'] == wid]

            def item(row):
                data = json.loads(row['data'])
                out = {'id': row['id'], 'goal': data['goal'][:260], 'baseline': row['baseline'],
                       'age_seconds': now - row['created'], 'checkpoint_in_seconds': data.get('checkpoint_at', now) - now,
                       'seconds': data['seconds']}
                if models is not None:
                    out['model'] = model_state.describe(models.get(row['id'])) or data.get('model') or self.config['worker']['model']
                return out
            current = [r for r in owned if r['state'] == 'leased']
            pending = [r for r in owned if r['state'] == 'pending']
            workers.append({'worker': wid, 'group': member['gid'], 'lifecycle': member['state'],
                            'active': item(current[0]) if current else None, 'next': item(pending[0]) if pending else None})
            for row in owned:
                if row['state'] in TERMINAL and row['result']:
                    result = json.loads(row['result'])
                    if not result.get('review') and (result.get('candidate') or result.get('needs_decision') or result.get('outcome') in ('blocked', 'checkpoint')):
                        reports.append({'task': row['id'], 'worker': wid, 'state': row['state'],
                                        'goal': json.loads(row['data'])['goal'][:180], **result})
        reports.sort(key=lambda r: r.get('reported_at', 0))
        return {'team': snapshot, 'workers': workers, 'unreviewed_results': reports[:16], 'unreviewed_total': len(reports),
                'feedback': self.feedback.packet(),
                'rule': 'At most one active and one next task per worker. New dispatch replaces only the pending slot. Cancel explicitly stops active work.'}


def dispatch_fields(config):
    """Fields a dispatch entry may carry in this run."""
    fields = {'worker', 'goal', 'seconds', 'line', 'source_line'}
    if config.get('evaluation'):
        fields.add('baseline')
    if task_models.enabled(config):
        fields |= set(task_models.fields(config))
    return fields
