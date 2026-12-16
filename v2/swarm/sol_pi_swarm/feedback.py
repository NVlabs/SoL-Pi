# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Report delivery to the coordinator. Durable delivery is not semantic approval."""
import json

from . import compact, model_state


class Feedback:
    def __init__(self, store):
        self.store = store
        with store.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS feedback (seq INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT UNIQUE, worker TEXT, created REAL, attention INTEGER, delivered REAL, resolved REAL)')

    @staticmethod
    def record(c, task, worker, result):
        attention = bool(result.get('candidate') or result.get('needs_decision') or result['outcome'] in ('blocked', 'checkpoint'))
        c.execute('INSERT OR IGNORE INTO feedback(task,worker,created,attention) VALUES(?,?,?,?)',
                  (task, worker, result['reported_at'], int(attention)))

    def blocked(self, c, worker):
        # Per-worker bound. Other workers keep using independent authorized work.
        undelivered = c.execute('SELECT count(*) FROM feedback WHERE worker=? AND delivered IS NULL', (worker,)).fetchone()[0]
        decisions = c.execute('SELECT count(*) FROM feedback WHERE worker=? AND attention=1 AND resolved IS NULL', (worker,)).fetchone()[0]
        return undelivered >= 2 or decisions >= 1

    def confirm(self, ids):
        # Runtime receipt only; never fills result.review or validates a claim.
        with self.store.db() as c:
            for seq in ids:
                c.execute('UPDATE feedback SET delivered=COALESCE(delivered,?) WHERE seq=?', (self.store.clock(), seq))

    def packet(self, limit=12):
        with self.store.db() as c:
            rows = c.execute('SELECT f.*,t.data,t.result FROM feedback f JOIN tasks t ON t.id=f.task WHERE f.delivered IS NULL ORDER BY f.seq LIMIT ?', (limit,)).fetchall()
            decisions = c.execute('SELECT f.*,t.data,t.result FROM feedback f JOIN tasks t ON t.id=f.task WHERE f.attention=1 AND f.resolved IS NULL ORDER BY f.created LIMIT ?', (limit,)).fetchall()
            stats = dict(c.execute('SELECT count(*) total, sum(delivered IS NULL) undelivered, sum(attention=1 AND resolved IS NULL) pending_decisions FROM feedback').fetchone())
            oldest = c.execute('SELECT min(created) FROM feedback WHERE attention=1 AND resolved IS NULL').fetchone()[0]
            roster = [r[0] for r in c.execute("SELECT id FROM team_workers WHERE state!='released'")]
            paused = [wid for wid in roster if self.blocked(c, wid)]
        models = model_state.load(self.store.root) if model_state.visible(self.store.config) else None

        def entry(row):
            result, data = json.loads(row['result']), json.loads(row['data'])
            return {'receipt': row['seq'], 'task': row['task'], 'worker': row['worker'],
                    'outcome': result['outcome'], 'needs_decision': bool(row['attention']),
                    'baseline': data.get('baseline'), 'goal': data['goal'][:240],
                    'note': result['note'][:600], 'note_truncated': len(result['note']) > 600,
                    'full_report': 'inspect(task=' + row['task'] + ')', 'candidate': result.get('candidate'),
                    'evaluation': {k: v for k, v in (result.get('evaluation') or {}).items() if k in ('correct', 'score', 'source_sha256')},
                    **({'model': model_state.describe(models.get(row['task'])) or data.get('model') or self.store.config['worker']['model']}
                       if models is not None else {})}

        full = {'notifications': [entry(r) for r in rows], 'decisions': [entry(r) for r in decisions],
                'counts': {k: v or 0 for k, v in stats.items()}, 'paused_workers': paused,
                'oldest_decision_seconds': max(0, self.store.clock() - oldest) if oldest else 0}
        return compact.packet(full, {r['task']: json.loads(r['result']) for r in list(rows) + list(decisions)})

    def history(self, query='', after=0, limit=12):
        if not isinstance(query, str) or len(query) > 300:
            raise ValueError('query must be <=300 characters')
        if type(after) != int or after < 0:
            raise ValueError('after must be a nonnegative receipt number')
        with self.store.db() as c:
            rows = c.execute('SELECT f.seq,f.task,f.worker,t.data,t.result FROM feedback f JOIN tasks t ON t.id=f.task WHERE f.seq>? AND (t.result LIKE ? OR t.data LIKE ?) ORDER BY f.seq LIMIT ?',
                             (after, '%' + query + '%', '%' + query + '%', limit)).fetchall()
        return [{'receipt': r['seq'], 'task': r['task'], 'worker': r['worker'], 'assignment': json.loads(r['data']), 'result': json.loads(r['result'])} for r in rows]
