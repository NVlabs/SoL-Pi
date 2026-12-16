# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Team updates pushed to a working worker between its model calls (team.push_updates).

Without this, a worker sees what its teammates learned only when it claims its next task: reports enter shared
evidence when a task ends and the coordinator's summary and findings have to be pulled. While a worker invocation
runs, the supervisor polls this inbox every PUSH_SECONDS. New items since the invocation started are appended to
control/inbox/<worker>.json with increasing sequence numbers: notes addressed to the worker, a new team best,
findings and scored candidates of other workers, other workers' task reports, and a new coordinator summary. The
worker's Pi extension (pi_extensions/worker-inbox.mjs) appends the items it has not delivered yet to the result of the
worker's next finished tool call, so they reach its next model call and stay in the session. Items are bounded previews; the full
records stay one command away (evidence, findings, source, summary).
"""
import json
from pathlib import Path

from .util import read_json, write_json

PUSH_SECONDS = 30
KEEP_ITEMS = 40
NOTE_CHARS, CLAIM_CHARS, REPORT_CHARS, SUMMARY_CHARS = 600, 400, 400, 1500


def _short(text, limit):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


class Inbox:
    def __init__(self, run, worker, generation, path, store=None):
        self.run, self.worker, self.generation = run, worker, generation
        self.store = store or run.store()
        self.clock = self.store.clock
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        start = self.clock()
        summary = read_json(run.root / 'control' / 'global-summary.json', {}) or {}
        best = read_json(run.root / 'control' / 'best.json', {}) or {}
        self.cursor = {'findings': start, 'evidence': start, 'summary': summary.get('updated'), 'best': best.get('version')}
        self.items, self.seq, self.checked = [], 0, start

    def poll(self):
        now = self.clock()
        if now - self.checked < PUSH_SECONDS:
            return []
        self.checked = now
        new = self.collect()
        if new:
            for text in new:
                self.seq += 1
                self.items.append({'seq': self.seq, 'created': now, 'text': text})
            self.items = self.items[-KEEP_ITEMS:]
            write_json(self.path, {'generation': self.generation, 'worker': self.worker, 'items': self.items})
            self.run.event('team_updates_pushed', worker=self.worker, generation=self.generation, items=len(new), seq=self.seq)
        return new

    def collect(self):
        out = []
        root, store = self.run.root, self.store
        with store.db() as c:
            notes = c.execute("SELECT id, data FROM deliveries WHERE recipient=? AND kind='note' AND seen IS NULL ORDER BY id",
                              (self.worker,)).fetchall()
            for row in notes:
                c.execute('UPDATE deliveries SET seen=? WHERE id=?', (self.clock(), row['id']))
            findings = c.execute('SELECT * FROM findings WHERE owner!=? AND created>? ORDER BY created',
                                 (self.worker, self.cursor['findings'])).fetchall()
            findings = [f for f in findings if store._visible(c, self.worker, f)]
            reports = [] if store.config['team'].get('shared_evidence', 'team') == 'own' else c.execute(
                'SELECT * FROM shared_evidence WHERE owner!=? AND created>? ORDER BY created', (self.worker, self.cursor['evidence'])).fetchall()
            for row in reports:
                c.execute('INSERT INTO evidence_use(actor,task,evidence,action,created) VALUES(?,?,?,?,?)',
                          (self.worker, None, row['id'], 'pushed', self.clock()))
        if findings:
            self.cursor['findings'] = findings[-1]['created']
        if reports:
            self.cursor['evidence'] = reports[-1]['created']
        for row in notes:
            data = json.loads(row['data'])
            out.append(f"Note from {data.get('worker')}: {_short(data.get('note'), NOTE_CHARS)}")
        best = read_json(root / 'control' / 'best.json', {}) or {}
        if best.get('version') is not None and best.get('version') != self.cursor['best']:
            self.cursor['best'] = best.get('version')
            score = best.get('score', (best.get('evaluation') or {}).get('score'))
            out.append(f"Team best is now version {best.get('version')} (line {best.get('line')}, by {best.get('worker')}"
                       + (f', score {score}' if score is not None else '') + f"): {_short(best.get('note'), 200)}")
        scored = []
        for f in findings:
            data = json.loads(f['data'])
            if data.get('mechanism') == 'unclassified':
                artifact = self._artifact(data.get('candidate'))
                result = f"score {data.get('score')}" if data.get('correct') else 'invalid'
                scored.append(f"{data.get('owner')} line {artifact.get('line')}: {result} ({_short(artifact.get('note'), 120)})")
            else:
                out.append(f"Finding by {data.get('owner')} [{data.get('mechanism')}; {data.get('outcome')}; score {data.get('score')} vs "
                           f"baseline {data.get('baseline_score')}]: {_short(data.get('claim'), CLAIM_CHARS)} Conditions: "
                           f"{_short(data.get('conditions'), 200)} (findings --query to search)")
        if scored:
            shown = scored[-8:]
            out.append('Scored candidates of teammates: ' + '; '.join(shown)
                       + (f' (+{len(scored) - len(shown)} earlier)' if len(scored) > len(shown) else ''))
        for row in reports:
            report = (json.loads(row['data']).get('report') or {})
            attached = ' [evaluation output attached]' if report.get('result_output') else ''
            out.append(f"Report by {row['owner']} on {row['task']} ({report.get('outcome')}){attached}: {_short(report.get('note'), REPORT_CHARS)} "
                       f"(evidence --id {row['id']} unfolds it)")
        summary = read_json(root / 'control' / 'global-summary.json', {}) or {}
        if summary.get('updated') and summary.get('updated') != self.cursor['summary']:
            self.cursor['summary'] = summary.get('updated')
            out.append(f"Coordinator summary updated: {_short(summary.get('summary'), SUMMARY_CHARS)} (summary shows it in full)")
        return out

    def _artifact(self, cid):
        try:
            return self.store.artifact(cid) if cid else {}
        except (ValueError, OSError):
            return {}

    def close(self):
        self.path.unlink(missing_ok=True)
