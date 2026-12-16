# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""The run's shared database: tasks, team, findings, deliveries, events and evidence.

SQLite transactions coordinate the supervisor and every actor process. This is a cooperative
protocol, not a security boundary against an agent that bypasses the controller. Only run-local
candidate records written by the supervisor can ground a scored finding.
"""
import json
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from .scoring import candidate_id, objective
from .util import bounded, identity, packed, read_json

SCHEMA = '''
CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS findings(id TEXT PRIMARY KEY, owner TEXT, gid INTEGER,
    baseline TEXT, candidate TEXT, mechanism TEXT, outcome TEXT, data TEXT NOT NULL, created REAL);
CREATE TABLE IF NOT EXISTS deliveries(id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient TEXT, kind TEXT, ref TEXT, data TEXT, created REAL,
    state TEXT DEFAULT 'pending', disposition TEXT, acked REAL, seen REAL,
    UNIQUE(recipient,kind,ref));
CREATE INDEX IF NOT EXISTS delivery_inbox ON deliveries(recipient,state,id);
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, gid INTEGER, kind TEXT,
    baseline TEXT, data TEXT, state TEXT DEFAULT 'pending', priority INTEGER,
    created REAL, worker TEXT, token TEXT, expires REAL, attempts INTEGER DEFAULT 0,
    result TEXT, generation TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS publications(id TEXT PRIMARY KEY, created REAL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, data TEXT, created REAL);
CREATE TABLE IF NOT EXISTS team_groups(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS team_workers(seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE, gid INTEGER, state TEXT, generation TEXT, created REAL);
CREATE TABLE IF NOT EXISTS team_requests(key TEXT PRIMARY KEY, request TEXT, response TEXT);
'''


class Store:
    def __init__(self, root, config, clock=time.time):
        self.root = Path(root).resolve()
        self.config = config
        self.clock = clock
        self.path = self.root / 'control' / 'research.sqlite'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError('research database must not be a symlink')
        with self.db() as c:
            c.executescript(SCHEMA)

    @property
    def direction(self):
        evaluation = self.config.get('evaluation')
        return evaluation['direction'] if evaluation else None

    @contextmanager
    def db(self):
        from .sqlite_store import transaction
        with transaction(self.path) as connection:
            yield connection

    def actor(self, actor):
        """None for the coordinator; otherwise the worker's group (or -seq when ungrouped)."""
        if actor == 'main':
            return None
        # Read-only connection avoids recursively acquiring the writer lock.
        with closing(sqlite3.connect(self.path)) as c:
            row = c.execute('SELECT seq,gid FROM team_workers WHERE id=?', (actor,)).fetchone()
        if not row:
            raise PermissionError('unknown research actor')
        return row[1] if row[1] is not None else -row[0]

    def _event(self, c, kind, **data):
        c.execute('INSERT INTO events(kind,data,created) VALUES(?,?,?)', (kind, packed(data), self.clock()))

    def _deliver(self, c, recipient, kind, ref, data):
        self.actor(recipient)
        c.execute('INSERT OR IGNORE INTO deliveries(recipient,kind,ref,data,created) VALUES(?,?,?,?,?)',
                  (recipient, kind, ref, packed(data), self.clock()))

    # ---- scored candidates ----------------------------------------------------------------------

    def artifact(self, cid):
        """A scored candidate (or the scored starting point), checked against its record."""
        if not isinstance(cid, str) or not re.fullmatch(r'[a-f0-9]{64}', cid):
            raise ValueError('candidate must be a full 64-character ID')
        baseline = read_json(self.root / 'control' / 'baseline.json')
        if baseline and baseline.get('id') == cid:
            return baseline
        record = self.root / 'candidates' / cid / 'candidate.json'
        if record.is_symlink() or record.parent.is_symlink():
            raise ValueError('symlink artifacts are forbidden')
        if not record.is_file():
            raise ValueError('candidate has no run-local evaluation')
        data = json.loads(record.read_text())
        if (data.get('id') != cid or data.get('evaluation', {}).get('source_sha256') != cid
                or candidate_id(data.get('tree', '')) != cid):
            raise ValueError('candidate record does not match its ID')
        return data

    def _team_scope(self):
        return self.config['team'].get('knowledge_scope', 'team') == 'team'

    def _visible(self, c, actor, finding):
        if actor == 'main' or self._team_scope() or self.actor(actor) == finding['gid']:
            return True
        return bool(c.execute("SELECT 1 FROM deliveries WHERE recipient=? AND kind='finding' AND ref=?",
                              (actor, finding['id'])).fetchone())

    def sync_publications(self):
        for point in (read_json(self.root / 'versions.json', {}) or {}).get('versions', []):
            cid = point.get('candidate')
            if cid:
                with self.db() as c:
                    c.execute('INSERT OR IGNORE INTO publications VALUES(?,?)', (cid, self.clock()))

    def ingest(self, actor, cid, baseline):
        """Every scored candidate is retained, even when worse than the current best."""
        return self.discover(actor, {'candidate': cid, 'baseline': baseline, 'mechanism': 'unclassified', 'tags': [],
                                     'conditions': 'Scored by the task scorer; baseline is for score comparison, not proven ancestry.',
                                     'claim': 'Candidate snapshot; the submitter states the hypothesis in reports.'})

    def discover(self, actor, payload):
        gid = self.actor(actor)
        candidate, baseline = self.artifact(payload['candidate']), self.artifact(payload['baseline'])
        if actor != 'main' and candidate['worker'] != actor:
            self.source(actor, candidate['id'])
        if gid is None:
            gid = int(payload.get('group', 0))
        mechanism = bounded(payload['mechanism'], 'mechanism', 100)
        tags = payload.get('tags', [])
        if not isinstance(tags, list) or len(tags) > 8 or any(not isinstance(t, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}', t) for t in tags):
            raise ValueError('tags are up to 8 short lowercase labels')
        measured = candidate['evaluation']
        mine, theirs = objective(measured, self.direction), objective(baseline['evaluation'], self.direction)
        if mine is None:
            outcome = 'invalid'
        elif theirs is None:
            outcome = 'improved'
        else:
            outcome = 'improved' if mine < theirs else 'equal' if mine == theirs else 'regressed'
        data = {'owner': actor, 'group': gid, 'baseline': baseline['id'], 'candidate': candidate['id'],
                'mechanism': mechanism, 'tags': sorted(set(tags)),
                'conditions': bounded(payload['conditions'], 'conditions', 1200),
                'claim': bounded(payload['claim'], 'claim', 1600),
                'outcome': outcome, 'correct': bool(measured.get('correct')),
                'score': measured.get('score'), 'baseline_score': baseline['evaluation'].get('score'),
                'direction': self.direction, 'result_path': measured.get('result_path'), 'claims_are_model_reported': True}
        fid = identity(data)
        with self.db() as c:
            for artifact in (candidate, baseline):
                c.execute('INSERT OR IGNORE INTO artifacts VALUES(?,?)', (artifact['id'], packed(artifact)))
            if not c.execute('SELECT 1 FROM findings WHERE id=?', (fid,)).fetchone():
                c.execute('INSERT INTO findings VALUES(?,?,?,?,?,?,?,?,?)',
                          (fid, actor, gid, baseline['id'], candidate['id'], mechanism, outcome, packed(data), self.clock()))
                self._deliver(c, 'main', 'finding', fid, {'id': fid, **data})
                self._event(c, 'discovery', id=fid, owner=actor, outcome=outcome)
        return {'id': fid, **data}

    def search(self, actor, query='', after=0, limit=12):
        self.actor(actor)
        if after < 0 or not 1 <= limit <= 40 or len(query) > 100:
            raise ValueError('invalid search or pagination')
        # Literal substring; visibility is applied before the offset.
        with self.db() as c:
            rows = c.execute('SELECT * FROM findings ORDER BY created,id').fetchall()
            visible = [r for r in rows if self._visible(c, actor, r) and query.casefold() in r['data'].casefold()]
        page = visible[after:after + limit]
        return {'items': [{'id': r['id'], **json.loads(r['data'])} for r in page],
                'next_after': after + len(page), 'has_more': after + len(page) < len(visible)}

    def source(self, actor, cid):
        """Explicit artifact permission: own work, the baseline, published versions or shared evidence."""
        self.actor(actor)
        artifact = self.artifact(cid)
        if actor == 'main' or artifact['worker'] in {actor, 'baseline'}:
            return artifact
        from .evidence import EvidenceState
        if EvidenceState(self).permits(actor, cid):
            return artifact
        self.sync_publications()
        best = read_json(self.root / 'control' / 'best.json', {}) or {}
        if best.get('candidate') == cid:
            return artifact
        with self.db() as c:
            if c.execute('SELECT 1 FROM publications WHERE id=?', (cid,)).fetchone():
                self._event(c, 'published_source_access', actor=actor, candidate=cid)
                return artifact
            rows = c.execute('SELECT * FROM findings WHERE candidate=? OR baseline=?', (cid, cid)).fetchall()
            allowed = any(self._visible(c, actor, r) for r in rows)
            allowed = allowed or bool(c.execute('SELECT 1 FROM tasks WHERE worker=? AND baseline=?', (actor, cid)).fetchone())
        if not allowed:
            raise PermissionError('artifact is not explicitly shared')
        return artifact

    # ---- notes ----------------------------------------------------------------------------------

    def note(self, actor, text, target=None):
        """A message to teammates. Without a target it reaches the sender's group, or the whole active team when the
        sender has no group (ungrouped workers have negative group IDs). With knowledge_scope = "group" notes, targeted
        or not, stay inside the group. The sender never receives its own note."""
        gid = self.actor(actor)
        if gid is None:
            raise PermissionError('The coordinator publishes summaries instead of notes')
        if not self.config['team'].get('worker_notes', True):
            raise PermissionError('Notes between workers are off in this run (team.worker_notes = false); put what you learned in your report')
        text = bounded(text, 'note', 1600)
        with self.db() as c:
            members = [r[0] for r in c.execute("SELECT id FROM team_workers WHERE state!='released'")]
        team_wide = self._team_scope() and gid < 0
        if target:
            if target not in members:
                raise ValueError(f'{target} is not an active worker')
            targets = [target]
        else:
            targets = [w for w in members if w != actor and (team_wide or self.actor(w) == gid)]
        if not self._team_scope() and any(self.actor(w) != gid for w in targets):
            raise PermissionError('direct notes stay inside the group')
        targets = [w for w in targets if w != actor]
        if not targets:
            raise ValueError('No other active worker receives this note')
        ref = identity({'owner': actor, 'text': text, 'targets': targets})
        with self.db() as c:
            for recipient in targets:
                self._deliver(c, recipient, 'note', ref, {'worker': actor, 'target': target, 'note': text})
            self._event(c, 'note', owner=actor, ref=ref)
        return {'id': ref, 'recipients': targets}

    def metrics(self):
        with self.db() as c:
            return {'findings': c.execute('SELECT count(*) FROM findings').fetchone()[0],
                    'outcomes': dict(c.execute('SELECT outcome,count(*) FROM findings GROUP BY outcome').fetchall()),
                    'deliveries': dict(c.execute('SELECT state,count(*) FROM deliveries GROUP BY state').fetchall()),
                    'tasks': [dict(r) for r in c.execute('SELECT kind,state,count(*) AS count FROM tasks GROUP BY kind,state')],
                    'events': dict(c.execute('SELECT kind,count(*) FROM events GROUP BY kind').fetchall())}
