# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Transactional team lifecycle. Organization is coordinator policy, not code.

Released IDs are never recycled. Process ownership is generation fenced and a stop does not
free capacity until the supervisor confirms process termination.
"""
import json

from .util import bounded, packed


class Team:
    def __init__(self, store):
        self.store = store
        self.config = store.config
        self.capacity = self.config['team']['max_workers']
        self.concurrency = self.config['team']['max_concurrent']

    def row(self, c, worker):
        row = c.execute('SELECT * FROM team_workers WHERE id=?', (worker,)).fetchone()
        if not row:
            raise ValueError('Unknown worker')
        return row

    def ready(self, c, worker):
        if self.row(c, worker)['state'] != 'ready':
            raise RuntimeError('Worker is not accepting assignments')

    def group_exists(self, c, group):
        if group is not None and (type(group) is not int or not c.execute(
                "SELECT 1 FROM team_groups WHERE id=? AND state='open'", (group,)).fetchone()):
            raise ValueError('Unknown or closed group')

    def operate(self, actor, action, request_id, **args):
        if actor != 'main':
            raise PermissionError('Only coordinator manages the team')
        bounded(request_id, 'request_id', 128)
        allowed = {'create_group': {'name'}, 'close_group': {'group'},
                   'create_worker': {'group'}, 'move': {'worker', 'group'},
                   'handoff': {'worker', 'reason'}, 'stop': {'worker', 'reason'},
                   'release': {'worker', 'reason'}, 'resume': {'worker'}}
        if action not in allowed or set(args) - allowed[action]:
            raise ValueError('Unknown team operation or field')
        request = packed({'action': action, **args})
        with self.store.db() as c:
            old = c.execute('SELECT * FROM team_requests WHERE key=?', (request_id,)).fetchone()
            if old:
                if old['request'] != request:
                    raise ValueError('request_id already used for another operation')
                return json.loads(old['response'])
            if action == 'create_group':
                name = bounded(args.get('name'), 'group name', 200)
                group = c.execute("INSERT INTO team_groups(name,state) VALUES(?,'open')", (name,)).lastrowid
                result = {'group': group, 'name': name, 'state': 'open'}
            elif action == 'close_group':
                group = args.get('group')
                self.group_exists(c, group)
                if group is None:
                    raise ValueError('A group is required')
                if c.execute("SELECT 1 FROM team_workers WHERE gid=? AND state!='released'", (group,)).fetchone():
                    raise RuntimeError('Move or release members before closing a group')
                c.execute("UPDATE team_groups SET state='closed' WHERE id=?", (group,))
                result = {'group': group, 'state': 'closed'}
            elif action == 'create_worker':
                group = args.get('group')
                self.group_exists(c, group)
                if c.execute("SELECT count(*) FROM team_workers WHERE state!='released'").fetchone()[0] >= self.capacity:
                    raise RuntimeError('Worker capacity reached; release a worker before creating another')
                seq = c.execute("INSERT INTO team_workers(gid,state,created) VALUES(?,'ready',?)", (group, self.store.clock())).lastrowid
                worker = f'w{seq - 1:02d}'
                c.execute('UPDATE team_workers SET id=? WHERE seq=?', (worker, seq))
                result = {'worker': worker, 'group': group, 'state': 'ready'}
            else:
                worker = args['worker']
                row = self.row(c, worker)
                state = row['state']
                if state == 'released':
                    raise RuntimeError('Released workers are immutable; create a new worker')
                if action == 'move':
                    group = args.get('group')
                    self.group_exists(c, group)
                    if row['generation'] or c.execute("SELECT 1 FROM tasks WHERE worker=? AND state IN ('leased','pending')", (worker,)).fetchone():
                        raise RuntimeError('Membership changes require an idle worker; hand off or cancel work first')
                    c.execute('UPDATE team_workers SET gid=? WHERE id=?', (group, worker))
                elif action == 'resume':
                    if state not in ('stopped', 'ready'):
                        raise RuntimeError('Wait for lifecycle acknowledgement before resuming')
                    c.execute("UPDATE team_workers SET state='ready' WHERE id=?", (worker,))
                else:
                    reason = bounded(args.get('reason'), 'lifecycle reason', 1000)
                    if state == 'releasing':
                        raise RuntimeError('Release is already in progress')
                    next_state = {'handoff': 'draining', 'stop': 'stopping', 'release': 'releasing'}[action]
                    # Pending work never silently resumes after a stop/release.
                    for task in c.execute("SELECT id FROM tasks WHERE worker=? AND state='pending'", (worker,)).fetchall():
                        result = {'outcome': 'cancelled', 'note': reason, 'review': {'decision': action}, 'reported_at': self.store.clock()}
                        c.execute("UPDATE tasks SET state='cancelled',result=? WHERE id=?", (packed(result), task['id']))
                        self.store._event(c, 'task_cancelled', task=task['id'], worker=worker, reason=reason)
                    if action == 'handoff':
                        self.store._deliver(c, worker, 'handoff', request_id, {'reason': reason, 'instruction': 'Preserve useful context, report the current task and end this invocation.'})
                    if not row['generation']:
                        next_state = 'released' if action == 'release' else 'stopped'
                    c.execute('UPDATE team_workers SET state=? WHERE id=?', (next_state, worker))
                updated = self.row(c, worker)
                result = {'worker': worker, 'group': updated['gid'], 'state': updated['state']}
            self.store._event(c, 'team_' + action, request_id=request_id, **result)
            c.execute('INSERT INTO team_requests VALUES(?,?,?)', (request_id, request, packed(result)))
        if action == 'release' and result.get('state') == 'released':
            self.leave_lines(result['worker'])
        return result

    def leave_lines(self, worker):
        """A released worker no longer counts toward a line's shared limit and does not keep the line open."""
        from .lines import Lines
        Lines(self.store.root, self.config).leave(worker)

    def claim(self, c, worker, generation):
        row = self.row(c, worker)
        if row['state'] != 'ready' or row['generation']:
            return False
        if c.execute('SELECT count(*) FROM team_workers WHERE generation IS NOT NULL').fetchone()[0] >= self.concurrency:
            return False
        c.execute('UPDATE team_workers SET generation=? WHERE id=?', (generation, worker))
        self.store._event(c, 'invocation_reserved', worker=worker, generation=generation)
        return True

    def acknowledge_exit(self, worker, generation):
        with self.store.db() as c:
            row = self.row(c, worker)
            if row['generation'] != generation:
                return False
            state = {'draining': 'stopped', 'stopping': 'stopped', 'releasing': 'released'}.get(row['state'], row['state'])
            c.execute('UPDATE team_workers SET generation=NULL,state=? WHERE id=?', (state, worker))
            self.store._event(c, 'invocation_released', worker=worker, generation=generation, state=state)
        if state == 'released':
            self.leave_lines(worker)
        return True

    def snapshot(self):
        with self.store.db() as c:
            workers = [dict(r) for r in c.execute('SELECT * FROM team_workers ORDER BY seq')]
            members = sum(w['state'] != 'released' for w in workers)
            reserved = sum(w['generation'] is not None for w in workers)
            return {'capacity': self.capacity, 'max_concurrent_workers': self.concurrency,
                    'allocated_workers': members, 'reserved_invocations': reserved,
                    'available_worker_slots': max(0, self.capacity - members),
                    'available_invocation_slots': max(0, self.concurrency - reserved),
                    'idle_ready_workers': sum(w['state'] == 'ready' and w['generation'] is None for w in workers),
                    'capacity_semantics': 'Local configured limits. Reserved invocations include draining/stopping workers until confirmed exit; this is not provider rate-limit telemetry.',
                    'workers': workers,
                    'groups': [dict(r) for r in c.execute('SELECT * FROM team_groups ORDER BY id')]}

    def state(self, worker):
        with self.store.db() as c:
            return self.row(c, worker)['state']

    def audit(self):
        live, members, peak, peak_members, valid = {}, set(), 0, 0, True
        with self.store.db() as c:
            for row in c.execute('SELECT kind,data FROM events ORDER BY seq'):
                e = json.loads(row['data'])
                wid = e.get('worker')
                if row['kind'] == 'team_create_worker':
                    members.add(wid)
                if row['kind'] in ('team_release', 'invocation_released') and e.get('state') == 'released':
                    members.discard(wid)
                if row['kind'] == 'invocation_reserved':
                    valid &= wid not in live and wid in members
                    live[wid] = e['generation']
                elif row['kind'] == 'invocation_released':
                    valid &= live.get(wid) == e['generation']
                    live.pop(wid, None)
                peak = max(peak, len(live))
                peak_members = max(peak_members, len(members))
            persisted = {r['id']: r['generation'] for r in c.execute('SELECT * FROM team_workers WHERE generation IS NOT NULL')}
            valid &= persisted == live
            provenance = all(json.loads(r['data'])['group'] == r['gid'] for r in c.execute('SELECT gid,data FROM tasks'))
        return {'capacity_history_respected': peak_members <= self.capacity,
                'concurrency_history_respected': valid and peak <= self.concurrency,
                'no_reserved_invocations': not live, 'task_group_provenance_preserved': provenance,
                'peak_workers': peak_members, 'peak_concurrent_workers': peak}

    def recover(self, slots):
        """Only after the old supervisor and its process groups are confirmed dead."""
        with self.store.db() as c:
            rows = c.execute('SELECT id,generation FROM team_workers WHERE generation IS NOT NULL').fetchall()
        for row in rows:
            with self.store.db() as c:
                tasks = c.execute("SELECT id FROM tasks WHERE worker=? AND state='leased'", (row['id'],)).fetchall()
            for task in tasks:
                slots.checkpoint(row['id'], task['id'], row['generation'], 'Supervisor recovered after interruption; inspect preserved session and files.')
            self.acknowledge_exit(row['id'], row['generation'])
