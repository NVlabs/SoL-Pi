# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Read-only live dashboard on 127.0.0.1. Observing never acknowledges feedback or changes state."""
import json
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .util import read_json

HTML = Path(__file__).with_name('dashboard.html')


def _read(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def _task(row):
    if not row:
        return None
    data = json.loads(row['data'])
    result = json.loads(row['result']) if row['result'] else None
    return {'id': row['id'], 'worker': row['worker'], 'group': row['gid'], 'state': row['state'], 'goal': data.get('goal', ''),
            'line': data.get('line'), 'model': data.get('model'), 'created': row['created'], 'started': data.get('started_at'),
            'checkpoint': data.get('checkpoint_at'), 'result': result}


def operations(root, health, now=None):
    """Team, tasks, feedback pressure, evidence use and recent events from the shared database."""
    root, now = Path(root), now or time.time()
    path = root / 'control' / 'research.sqlite'
    empty = {'workers': [], 'groups': [], 'counts': {}, 'tasks': {}, 'events': [], 'reports': [], 'evidence': {}, 'feedback': {}, 'available': False}
    if not path.exists():
        return empty
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as c:
            c.row_factory = sqlite3.Row
            c.execute('PRAGMA query_only=ON')
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'tasks' not in tables:
                return empty
            members = [dict(r) for r in c.execute('SELECT * FROM team_workers ORDER BY seq')]
            groups = [dict(r) for r in c.execute('SELECT * FROM team_groups ORDER BY id')]
            active = {r['worker']: _task(r) for r in c.execute("SELECT * FROM tasks WHERE state='leased'")}
            pending = {r['worker']: _task(r) for r in c.execute("SELECT * FROM tasks WHERE state='pending'")}
            latest = {r['worker']: _task(r) for r in c.execute('SELECT * FROM tasks WHERE rowid IN (SELECT max(rowid) FROM tasks WHERE result IS NOT NULL GROUP BY worker)')}
            counts = dict(c.execute('SELECT state,count(*) FROM tasks GROUP BY state'))
            pressure, feedback = {}, {}
            if 'feedback' in tables:
                rows = list(c.execute('SELECT worker,count(*) total,sum(delivered IS NULL) undelivered,sum(attention=1 AND resolved IS NULL) decisions,'
                                      'min(CASE WHEN attention=1 AND resolved IS NULL THEN created END) oldest FROM feedback GROUP BY worker'))
                pressure = {r['worker']: dict(r) for r in rows}
                feedback = {'total': sum(r['total'] for r in rows), 'undelivered': sum(r['undelivered'] or 0 for r in rows),
                            'decisions': sum(r['decisions'] or 0 for r in rows),
                            'oldest_decision_seconds': max([now - r['oldest'] for r in rows if r['oldest'] is not None] or [0])}
            stamp = health.get('time')
            try:
                observed = datetime.fromisoformat(stamp).timestamp() if isinstance(stamp, str) else None
            except ValueError:
                observed = None
            fresh = observed is not None and now - observed < 20
            lines = _read(root / 'control' / 'lines.json', {'members': {}}).get('members', {})
            workers = []
            for member in members:
                wid = member['id']
                current, following, p = active.get(wid), pending.get(wid), pressure.get(wid, {})
                telemetry = _read(root / 'control' / 'workers' / f'{wid}.json', {})
                running = wid in health.get('live', {}) if fresh else None
                reason = 'decision pending' if p.get('decisions') else 'reports undelivered' if (p.get('undelivered') or 0) >= 2 else None
                status = member['state']
                if status == 'ready':
                    status = ('running' if running and current else 'starting' if current else 'finishing' if member.get('generation')
                              else 'blocked' if reason else 'queued' if following else 'idle')
                workers.append({'id': wid, 'group': member['gid'], 'lifecycle': member['state'], 'status': status, 'line': lines.get(wid),
                                'active': current, 'next': following, 'latest': latest.get(wid), 'blocked_reason': reason,
                                'last_error': telemetry.get('last_error'), 'turn': telemetry.get('turn', 0)})
            events = [{'seq': r['seq'], 'kind': r['kind'], 'time': r['created'], 'data': json.loads(r['data'])}
                      for r in c.execute("SELECT * FROM events WHERE kind NOT IN ('direct_evidence_source_access') ORDER BY seq DESC LIMIT 60")]
            reports = [_task(r) for r in c.execute('SELECT * FROM tasks WHERE result IS NOT NULL ORDER BY rowid DESC LIMIT 30')]
            evidence = {'entries': 0, 'unfolds': 0, 'citations': 0, 'cross_worker_citations': 0}
            if 'shared_evidence' in tables:
                evidence['entries'] = c.execute('SELECT count(*) FROM shared_evidence').fetchone()[0]
                uses = dict(c.execute('SELECT action,count(*) FROM evidence_use GROUP BY action'))
                evidence.update(unfolds=uses.get('unfold', 0), citations=uses.get('cited', 0))
                evidence['cross_worker_citations'] = c.execute("SELECT count(*) FROM evidence_use u JOIN shared_evidence e ON e.id=u.evidence WHERE u.action='cited' AND u.actor!=e.owner").fetchone()[0]
        return {'workers': workers, 'groups': groups, 'counts': dict(Counter(w['status'] for w in workers)), 'tasks': counts,
                'events': events, 'reports': reports, 'evidence': evidence, 'feedback': feedback, 'available': True, 'health_fresh': fresh}
    except (sqlite3.Error, ValueError, KeyError):
        return {**empty, 'read_error': 'Snapshot unavailable; retrying. No state was changed.'}


def coordinator_messages(root, limit=5):
    """The coordinator's latest text answers (Pi or Codex event streams)."""
    messages = []
    for log in sorted((Path(root) / 'logs').glob('main-turn*.jsonl'))[-2:]:
        with log.open('rb') as handle:
            handle.seek(max(0, log.stat().st_size - 250000))
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                item = row.get('item', {})
                if row.get('type') == 'item.completed' and item.get('type') == 'agent_message':
                    messages.append(item.get('text', '')[:3500])
                message = row.get('message', {})
                if row.get('type') == 'message_end' and message.get('role') == 'assistant':
                    text = ''.join(c.get('text', '') for c in message.get('content', []) if c.get('type') == 'text').strip()
                    if text:
                        messages.append(text[:3500])
    return messages[-limit:]


def snapshot(root):
    root = Path(root)
    config = _read(root / 'run.json', {})
    state = _read(root / 'state.json', {'status': 'preparing'})
    health = _read(root / 'health.json', {})
    elapsed = state.get('actual_elapsed_seconds') if state.get('status') not in ('running', 'preparing') else max(0, time.time() - state.get('start_epoch', time.time()))
    public = {k: config.get(k) for k in ('id', 'label', 'duration_seconds', 'project')}
    public.update(mode=config.get('team', {}).get('mode'), max_workers=config.get('team', {}).get('max_workers'),
                  scored=config.get('evaluation') is not None, direction=(config.get('evaluation') or {}).get('direction'),
                  coordinator=config.get('coordinator'), worker=config.get('worker'),
                  sol_pi=config.get('runtimes', {}).get('pi', {}).get('sol_pi'), isolation=config.get('isolation', {}).get('mode'))
    candidates = []
    for path in (root / 'candidates').glob('*/candidate.json'):
        c = _read(path, {})
        if c:
            e = c.get('evaluation', {})
            candidates.append({'id': c['id'], 'worker': c['worker'], 'line': c.get('line'), 'elapsed_seconds': c.get('elapsed_seconds'),
                               'note': c.get('note', '')[:600], 'correct': e.get('correct'), 'score': e.get('score'), 'reason': e.get('reason')})
    return {'run': public, 'state': state, 'elapsed_seconds': elapsed, 'health': health, 'versions': _read(root / 'versions.json', {}),
            'candidates': sorted(candidates, key=lambda c: c['elapsed_seconds'] or 0), 'operations': operations(root, health),
            'lines': _read(root / 'control' / 'lines.json', {}), 'usage': _read(root / 'control' / 'usage-status.json', {}),
            'summary': _read(root / 'control' / 'global-summary.json', {}), 'coordinator_messages': coordinator_messages(root),
            'audit': read_json(root / 'FINAL_AUDIT.json'), 'updated_at': time.time()}


def serve(root, port):
    """Start the dashboard in a daemon thread; a busy port falls back to any free port."""
    root = Path(root)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split('?')[0]
            if path == '/api/status':
                body, kind = json.dumps(snapshot(root)).encode(), 'application/json'
            elif path in ('/', '/index.html'):
                body, kind = HTML.read_bytes(), 'text/html; charset=utf-8'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    try:
        server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    except OSError:
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
