# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""The run context shared by the supervisor, the worker controller and the coordinator tools.

A run directory holds everything of one run: run.json (the resolved configuration), the task
statement, the harness copy, main/ (the delivered versions), lines/ (work lines), the shared
database, sessions, logs and results. Only versions recorded here count as results:

- with a scorer, `promote` records a scored candidate that beats the current best;
- without a scorer, `accept` records a work line's commit (after the task's check, if any).

Both run inside the supervisor (the coordinator only queues the request), so agents cannot write
the version history themselves.
"""
import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import compact, scoring
from .lines import TRUNK, Lines, git
from .util import bounded, file_lock, now, read_json, write_json

PROMOTION_WAIT_SECONDS = 115


class Run:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.config = json.loads((self.root / 'run.json').read_text())
        self.stop = threading.Event()
        self._store = None

    # ---- configuration -------------------------------------------------------------------------

    @property
    def scored(self):
        return self.config.get('evaluation') is not None

    @property
    def direction(self):
        return self.config['evaluation']['direction'] if self.scored else None

    @property
    def single(self):
        return self.config['team']['mode'] == 'single'

    # ---- state and time ------------------------------------------------------------------------

    def state(self):
        return read_json(self.root / 'state.json', {})

    def running(self):
        s = self.state()
        return s.get('status') == 'running' and time.time() < s.get('deadline_epoch', 0) and not self.stop.is_set()

    def elapsed(self):
        s = self.state()
        if s.get('status') not in ('running', None) and 'actual_elapsed_seconds' in s:
            return s['actual_elapsed_seconds']
        return max(0, time.time() - s.get('start_epoch', time.time()))

    def remaining(self):
        return max(0, self.state().get('deadline_epoch', time.time()) - time.time())

    def lock(self, name):
        return file_lock(self.root / 'control' / f'{name}.lock')

    def event(self, kind, **data):
        with self.lock('events'):
            with (self.root / 'events.jsonl').open('a') as handle:
                handle.write(json.dumps({'time': now(), 'type': kind, **data}, ensure_ascii=False) + '\n')

    # ---- shared state --------------------------------------------------------------------------

    def store(self):
        from .store import Store
        return Store(self.root, self.config)

    def slots(self):
        from .slots import Slots
        return Slots(self.store())

    def lines(self):
        return Lines(self.root, self.config)

    def actor(self):
        """The calling actor from the supervisor-provided environment, checked against its role."""
        wid = os.environ.get('SWARM_WORKER', 'main')
        role = os.environ.get('SWARM_ROLE')
        if role != ('coordinator' if wid == 'main' else 'worker'):
            raise PermissionError('Actor and role do not match')
        if wid != 'main':
            self.store().actor(wid)
        return wid

    def require_coordinator(self):
        if os.environ.get('SWARM_ROLE') != 'coordinator':
            raise PermissionError('Only the coordinator may do this')

    def best(self):
        return read_json(self.root / 'control' / 'best.json', {}) or {}

    def versions(self):
        return read_json(self.root / 'versions.json', {'versions': []})

    def candidates(self):
        return [read_json(p) for p in (self.root / 'candidates').glob('*/candidate.json')]

    # ---- board views ---------------------------------------------------------------------------

    def board(self, actor):
        best = self.best()
        shared = read_json(self.root / 'control' / 'global-summary.json', {'summary': 'No shared summary yet.'})
        summary = {'run': self.config['label'], 'elapsed_seconds': self.elapsed(), 'remaining_seconds': self.remaining(),
                   'status': self.state().get('status'), 'best': best,
                   'global_summary': {'updated': shared.get('updated'), 'retrieve_full_with': 'summary'}}
        if actor == 'main' and self.scored:
            candidates = self.candidates()
            better = [c for c in candidates if scoring.improves(c['evaluation'], best, self.direction)]
            better.sort(key=lambda c: scoring.objective(c['evaluation'], self.direction))
            summary.update(candidate_count=len(candidates), unaccepted_improvements=[
                {'id': c['id'], 'worker': c['worker'], 'score': c['evaluation'].get('score'), 'note': c.get('note', '')[:1000]} for c in better[:8]])
        summary['usage'] = read_json(self.root / 'control' / 'usage-status.json', {})
        if self.single:
            return summary
        research = self.slots().board()
        if actor != 'main':
            # Coordinator delivery state must not leak cross-group reports.
            group = self.store().actor(actor)
            research.pop('feedback', None)
            research['workers'] = [w for w in research['workers'] if w['group'] == group]
            research['unreviewed_results'] = [r for r in research['unreviewed_results'] if self.store().actor(r['worker']) == group
                                              and (self.config['team'].get('shared_evidence', 'team') == 'team' or r['worker'] == actor)]
            research['unreviewed_total'] = len(research['unreviewed_results'])
        summary['research'] = research
        return summary

    def observe_view(self):
        board = self.board('main')
        research = board.get('research') or {}
        research.pop('feedback', None)
        research.pop('unreviewed_results', None)
        out = compact.board(board)
        out['work_lines'] = self.lines().overview()
        return out

    def work_view(self, actor):
        board = self.board(actor)
        header = compact.work_header({k: board[k] for k in ('elapsed_seconds', 'remaining_seconds', 'status', 'best')})
        header.update(self.slots().current(actor))
        return header

    # ---- scored candidates (scorer mode) -------------------------------------------------------

    def submit(self, actor, line, note, timeout):
        """Client side: ask the supervisor's relay to snapshot and score a work line."""
        if not self.scored:
            raise ValueError('This run has no scorer; use accept (coordinator) or report your work')
        if not self.running():
            raise RuntimeError('Run is not running')
        request = {'op': 'submit', 'actor': actor, 'line': line, 'note': bounded(note, 'note', 3000),
                   'generation': os.environ.get('SWARM_ACTOR_GENERATION', '')}
        return scoring.relay_submit(self.root, request, timeout)

    def record_submission(self, request, slots):
        """Supervisor side: snapshot, score (bounded by `slots`) and record one candidate."""
        actor, line = request.get('actor'), request.get('line')
        if actor != 'main':
            self.store().actor(actor)
        lines = self.lines()
        if actor != 'main' and lines.directory(actor) != lines.path(line):
            raise PermissionError('Submit your own work line')
        if not self.running():
            raise RuntimeError('Run is not running')
        snap = lines.snapshot(line, f'{actor}: submit {request.get("note", "")[:80]}')
        cid = scoring.candidate_id(snap['tree'])
        folder = self.root / 'candidates' / cid
        with self.lock(f'candidate-{cid[:16]}'):
            existing = read_json(folder / 'candidate.json')
            if existing:
                return {'duplicate': True, **existing}
            folder.mkdir(parents=True, exist_ok=True)
            comparison = self.best().get('candidate')
            with slots:
                if not self.running():
                    raise RuntimeError('Run ended before scoring')
                self.event('scoring_started', candidate=cid, worker=actor, line=line)
                result = scoring.score_tree(self.root, self.config, snap['tree'], folder)
            if result.get('temporary'):
                # Not a verdict: keep the scorer's log, record nothing, and let the same tree be submitted again.
                kept = self.root / 'evidence' / 'scorer-unavailable' / f"{cid[:16]}-{int(time.time())}.log"
                kept.parent.mkdir(parents=True, exist_ok=True)
                if (folder / 'output.log').exists():
                    shutil.move(str(folder / 'output.log'), kept)
                shutil.rmtree(folder, ignore_errors=True)
                self.event('scoring_unavailable', candidate=cid, worker=actor, line=line, log=str(kept))
                raise RuntimeError('The scorer is temporarily unavailable; this candidate was not recorded. Submit again later.')
            entry = {'id': cid, 'worker': actor, 'generation': request.get('generation') or None, 'line': line,
                     'commit': snap['commit'], 'tree': snap['tree'],
                     'submitted_at': now(), 'elapsed_seconds': self.elapsed(), 'note': request.get('note', '')[:3000],
                     'evaluation': result, 'comparison_baseline': comparison}
            write_json(folder / 'candidate.json', entry)
        self.event('candidate', candidate=cid, worker=actor, line=line, correct=result['correct'], score=result.get('score'))
        if comparison:
            self.store().ingest(actor, cid, comparison)
        return entry

    # ---- versions ------------------------------------------------------------------------------

    def queue_action(self, action, **payload):
        """Coordinator side: the supervisor's version service performs the action and replies."""
        self.require_coordinator()
        if not self.running():
            raise RuntimeError('Run is not running')
        request_id = uuid.uuid4().hex
        folder = self.root / 'control' / 'version-requests'
        folder.mkdir(exist_ok=True)
        write_json(folder / f'{request_id}.json', {'id': request_id, 'action': action, **payload, 'requested_at': now(), 'actor': 'main'})
        self.event('version_requested', request_id=request_id, action=action)
        reply = folder / f'{request_id}.reply.json'
        deadline = min(time.time() + PROMOTION_WAIT_SECONDS, self.state().get('deadline_epoch', time.time()) + 3)
        while time.time() < deadline:
            result = read_json(reply)
            if result is not None:
                return result
            time.sleep(.3)
        return {'accepted': False, 'reason': 'version service still working; check observe before retrying', 'request_id': request_id}

    def _record_version(self, line, commit, tree, worker, note, extra):
        """Write a line commit into main/ as the next delivered version (supervisor only)."""
        repo = self.root / 'main'
        git(self.root / 'lines' / TRUNK, 'update-ref', 'refs/swarm/keep/' + commit, commit)
        git(repo, 'fetch', '-q', str(self.root / 'lines' / TRUNK), 'refs/swarm/keep/' + commit)
        previous = git(repo, 'rev-parse', 'HEAD').stdout.strip()
        git(repo, 'read-tree', '-u', '--reset', 'FETCH_HEAD^{tree}')
        history = self.versions()
        number = len(history['versions'])
        git(repo, 'commit', '-q', '--no-verify', '--allow-empty', '-m', f'swarm version {number}: {note[:100]}')
        main_commit = git(repo, 'rev-parse', 'HEAD').stdout.strip()
        point = {'version': number, 'time': now(), 'elapsed_seconds': self.elapsed(), 'commit': main_commit, 'parent': previous,
                 'line': line, 'source_commit': commit, 'tree': tree, 'worker': worker, 'note': note[:3000], **extra}
        history['versions'].append(point)
        history['best'] = point
        write_json(self.root / 'versions.json', history)
        write_json(self.root / 'control' / 'best.json', point)
        self.event('version_recorded', **{k: v for k, v in point.items() if k not in ('time', 'note')})
        return point

    def promote_direct(self, cid, note):
        """Scorer mode: record a scored candidate that beats the current best."""
        if len(cid) != 64 or any(c not in '0123456789abcdef' for c in cid):
            raise ValueError('Use the full candidate ID')
        entry = read_json(self.root / 'candidates' / cid / 'candidate.json')
        if not entry:
            raise ValueError('Unknown candidate')
        with self.lock('versions'):
            if not self.running() or self.remaining() <= 2:
                return {'accepted': False, 'reason': 'deadline reached before recording'}
            best = self.best()
            if not scoring.improves(entry['evaluation'], best, self.direction):
                return {'accepted': False, 'reason': 'not a scored improvement over the current best',
                        'best_score': best.get('score'), 'candidate_score': entry['evaluation'].get('score')}
            # The candidate's score already comes from the scorer; a second run would only spend time.
            result = entry['evaluation']
            point = self._record_version(entry['line'], entry['commit'], entry['tree'], entry['worker'], note,
                                         {'candidate': cid, 'score': result.get('score'), 'correct': result.get('correct'),
                                          'summary': result.get('summary')})
        self.store().sync_publications()
        return {'accepted': True, **point}

    def accept_direct(self, line, note):
        """No-scorer mode: record a work line's current commit after the task's check passes."""
        note = bounded(note, 'note', 3000)
        lines = self.lines()
        with self.lock('versions'):
            if not self.running() or self.remaining() <= 2:
                return {'accepted': False, 'reason': 'deadline reached before recording'}
            snap = lines.snapshot(line, f'main: accept {note[:80]}')
            if snap['tree'] == self.best().get('tree'):
                return {'accepted': False, 'reason': 'no change since the last recorded version', 'tree': snap['tree']}
            check = scoring.check_tree(self.root, self.config, snap['tree'], self.root / 'evidence' / 'checks' / f"accept-{snap['commit'][:12]}.log")
            if not check['ok']:
                self.event('accept_rejected', line=line, commit=snap['commit'])
                return {'accepted': False, 'reason': 'check failed', 'check': check}
            point = self._record_version(line, snap['commit'], snap['tree'], 'main', note,
                                         {'check': {k: check.get(k) for k in ('ok', 'skipped', 'returncode', 'seconds', 'log')}})
        return {'accepted': True, **point}

    def merge_check(self):
        """The check a merge runs on its result, or None when the task has no check command."""
        if not self.config['task'].get('check'):
            return None
        root, config = self.root, self.config

        def check(tree):
            return scoring.check_tree(root, config, tree, root / 'evidence' / 'checks' / f'merge-{tree[:12]}.log')
        return check

    def record_baseline(self, result=None):
        """The starting point of the version history (version 0)."""
        repo = self.root / 'main'
        commit = git(repo, 'rev-parse', 'HEAD').stdout.strip()
        tree = git(repo, 'rev-parse', 'HEAD^{tree}').stdout.strip()
        point = {'version': 0, 'time': now(), 'elapsed_seconds': 0, 'commit': commit, 'line': None, 'source_commit': commit,
                 'tree': tree, 'worker': 'baseline', 'note': 'Project as imported.'}
        if result is not None:
            cid = scoring.candidate_id(tree)
            point.update(candidate=cid, score=result.get('score'), correct=result.get('correct'), summary=result.get('summary'))
            write_json(self.root / 'control' / 'baseline.json', {'id': cid, 'worker': 'baseline', 'line': TRUNK, 'commit': commit,
                                                                  'tree': tree, 'evaluation': result})
        history = {'mode': 'score' if self.scored else 'accept', 'direction': self.direction, 'versions': [point], 'best': point}
        write_json(self.root / 'versions.json', history)
        write_json(self.root / 'control' / 'best.json', point)
        return point

