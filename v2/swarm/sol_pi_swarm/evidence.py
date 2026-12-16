# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Task-independent, provenance-checked shared evidence. No semantic truth claims.

Every task report enters this store as it is reported, before the coordinator reviews it.
Scored fields are checked against the candidate record. Author statements are stored verbatim
and attributed, never upgraded to verified conclusions. Readers get bounded previews and can
unfold the exact report.
"""
import hashlib
import json

from .util import packed


class EvidenceState:
    def __init__(self, store):
        self.store = store
        with store.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS shared_evidence(id TEXT PRIMARY KEY, task TEXT UNIQUE, owner TEXT, data TEXT, digest TEXT, created REAL)')
            c.execute('CREATE TABLE IF NOT EXISTS evidence_use(seq INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT, task TEXT, evidence TEXT, action TEXT, created REAL)')

    def admit(self, c, row, result):
        # The caller owns the report transaction: report and evidence become visible together.
        assignment = json.loads(row['data'])
        candidate = result.get('candidate')
        artifact = self.store.artifact(candidate) if candidate else None
        if artifact and result.get('evaluation') != artifact['evaluation']:
            raise ValueError('Report evaluation does not match the candidate record')
        backing = {'task': row['id'], 'owner': row['worker'], 'generation': row['generation'],
                   'assignment': assignment, 'report': {k: v for k, v in result.items() if k != 'review'},
                   'artifact': artifact, 'scope': 'This task, its stated baseline, and recorded evaluation only.',
                   'verification': {'provenance': 'controller_authenticated_task_report',
                                    'artifact': 'record_checked' if artifact else 'none',
                                    'author_statement': 'verbatim_attributed_unverified',
                                    'causal_claims_verified': False}}
        raw = packed(backing)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        eid = 'e-' + row['id']
        previous = c.execute('SELECT digest FROM shared_evidence WHERE id=?', (eid,)).fetchone()
        if previous and previous[0] != digest:
            raise ValueError('Evidence is immutable')
        c.execute('INSERT OR IGNORE INTO shared_evidence VALUES(?,?,?,?,?,?)', (eid, row['id'], row['worker'], raw, digest, self.store.clock()))
        self.store._event(c, 'evidence_admitted', evidence=eid, task=row['id'], owner=row['worker'], candidate=candidate)
        return eid

    def _checked(self, row):
        if hashlib.sha256(row['data'].encode()).hexdigest() != row['digest']:
            raise ValueError('Evidence digest mismatch')
        data = json.loads(row['data'])
        if data['artifact']:
            current = self.store.artifact(data['artifact']['id'])
            if current['evaluation'] != data['artifact']['evaluation']:
                raise ValueError('Evidence artifact changed')
        return data

    def own_only(self, actor):
        """With team.shared_evidence = "own" a worker reads only its own reports; the coordinator reads all."""
        return actor != 'main' and self.store.config['team'].get('shared_evidence', 'team') == 'own'

    def read(self, actor, query='', eid=None, limit=8):
        self.store.actor(actor)
        own = self.own_only(actor)
        if not isinstance(query, str) or len(query) > 500:
            raise ValueError('Query too large')
        if type(limit) != int or not 1 <= limit <= 16:
            raise ValueError('Limit must be 1..16')
        with self.store.db() as c:
            active = c.execute("SELECT id FROM tasks WHERE worker=? AND state='leased'", (actor,)).fetchone()
            task = active[0] if active else None
            mine, args = (' AND owner=?', (actor,)) if own else ('', ())
            if eid:
                rows = c.execute('SELECT * FROM shared_evidence WHERE id=?' + mine, (eid, *args)).fetchall()
                if not rows:
                    raise ValueError('Unknown evidence ID' + (' (this run shares no reports between workers; you read only your own)' if own else ''))
            else:
                rows = c.execute('SELECT * FROM shared_evidence WHERE instr(lower(data),lower(?))>0' + mine + ' ORDER BY created DESC,id DESC LIMIT ?',
                                 (query, *args, limit)).fetchall()
            items = []
            for row in rows:
                d = self._checked(row)
                report = d['report']
                item = {'id': row['id'], 'owner': row['owner'], 'task': row['task'], 'digest': row['digest'],
                        'baseline': d['assignment'].get('baseline'), 'candidate': report.get('candidate'),
                        'evaluation': report.get('evaluation'), 'outcome': report['outcome'], 'verification': d['verification']}
                if eid:
                    item['backing'] = d
                else:
                    item.update(author_statement_preview=report['note'][:300], preview_truncated=len(report['note']) > 300,
                                unfold='evidence --id ' + row['id'])
                    if report.get('summary'):
                        item['summary'] = report['summary']
                    if report.get('snapshot'):
                        item['snapshot'] = report['snapshot']
                    if report.get('result_output'):
                        out = report['result_output']
                        item['result_attached'] = {'path': out['path'], 'bytes': out['bytes'], 'read_with': 'evidence --id ' + row['id']}
                items.append(item)
                c.execute('INSERT INTO evidence_use(actor,task,evidence,action,created) VALUES(?,?,?,?,?)',
                          (actor, task, row['id'], 'unfold' if eid else 'preview', self.store.clock()))
        return {'entries': items, 'scope': ('Your own reports only: this run shares no reports between workers.' if own
                                            else 'All groups in this run; no coordinator relay needed.'),
                'rule': 'Previews may omit qualifications. Unfold before relying on a statement. Author statements are not independently verified facts. Reading does not adopt code or approve conclusions.'}

    def snapshot(self, actor, eid, action):
        """The code snapshot (line, commit) a report points to, for `source` or `adopt`; same visibility as reading the report."""
        self.store.actor(actor)
        with self.store.db() as c:
            mine, args = (' AND owner=?', (actor,)) if self.own_only(actor) else ('', ())
            row = c.execute('SELECT * FROM shared_evidence WHERE id=?' + mine, (eid, *args)).fetchone()
            if not row:
                raise ValueError('Unknown evidence ID')
            d = self._checked(row)
            snap = d['report'].get('snapshot')
            if not snap:
                raise ValueError(f'{eid} has no code snapshot (its author had no work line when reporting)')
            active = c.execute("SELECT id FROM tasks WHERE worker=? AND state='leased'", (actor,)).fetchone()
            c.execute('INSERT INTO evidence_use(actor,task,evidence,action,created) VALUES(?,?,?,?,?)',
                      (actor, active[0] if active else None, eid, action, self.store.clock()))
            return {**snap, 'owner': row['owner']}

    def cite(self, c, actor, task, ids):
        if not isinstance(ids, list) or len(ids) > 8 or len(ids) != len(set(ids)):
            raise ValueError('Use up to 8 distinct evidence IDs')
        for eid in ids:
            row = c.execute('SELECT * FROM shared_evidence WHERE id=?', (eid,)).fetchone()
            if not row:
                raise ValueError('Unknown cited evidence')
            self._checked(row)
            if not c.execute("SELECT 1 FROM evidence_use WHERE actor=? AND task=? AND evidence=? AND action='unfold'", (actor, task, eid)).fetchone():
                raise ValueError('Unfold evidence during this task before citing it')
            c.execute('INSERT INTO evidence_use(actor,task,evidence,action,created) VALUES(?,?,?,?,?)', (actor, task, eid, 'cited', self.store.clock()))

    def permits(self, actor, candidate):
        self.store.actor(actor)
        with self.store.db() as c:
            rows = c.execute('SELECT * FROM shared_evidence WHERE data LIKE ?', ('%' + candidate + '%',)).fetchall()
            for row in rows:
                if self.own_only(actor) and row['owner'] != actor:
                    continue
                d = self._checked(row)
                if d['report'].get('candidate') == candidate:
                    self.store._event(c, 'direct_evidence_source_access', actor=actor, evidence=row['id'], candidate=candidate)
                    return True
        return False
