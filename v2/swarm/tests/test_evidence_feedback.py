# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Shared evidence (evidence.py) and report feedback v6 (feedback.py), including the coordinator CLI delivery receipts."""
import concurrent.futures
import io
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import helpers
from sol_pi_swarm import coordinator_cli, prompts
from sol_pi_swarm.coordinator_tools import Adapter
from sol_pi_swarm.run import Run


class Evidence(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 8}, 'evaluation': {'command': 'true'}}
    clock_start = 1000.0

    def setUp(self):
        super().setUp()
        self.base = helpers.fake_baseline(self.root)
        self.workers(8)

    def publish(self, worker='w00', note='Only under baseline A: observed a failed test; wider conclusion unverified'):
        t = self.assign(worker, baseline=self.base)
        self.start(worker, 'g' + worker)
        self.slots.report(worker, t['id'], 'g' + worker, 'negative', note)
        return 'e-' + t['id']

    def test_cross_group_before_coordinator_review(self):
        eid = self.publish()
        item = self.slots.evidence.read('w04', eid=eid)['entries'][0]
        self.assertEqual(item['owner'], 'w00')
        self.assertFalse(item['verification']['causal_claims_verified'])
        self.assertEqual(item['verification']['author_statement'], 'verbatim_attributed_unverified')
        self.assertIsNone(self.slots.get('main', item['task'])['result']['review'])

    def test_unfolded_citation_and_no_automatic_adoption(self):
        eid = self.publish()
        t = self.assign('w04', baseline=self.base)
        self.start('w04', 'g4')
        with self.assertRaisesRegex(ValueError, 'Unfold evidence'):
            self.slots.report('w04', t['id'], 'g4', 'negative', 'Use shared evidence', used_evidence=[eid])
        self.assertEqual(self.slots.state(t['id']), 'leased')
        self.slots.evidence.read('w04', eid=eid)
        self.slots.report('w04', t['id'], 'g4', 'negative', 'Scoped repeat avoided using prior observation', used_evidence=[eid])
        self.assertEqual(self.slots.get('main', t['id'])['assignment']['baseline'], self.base)
        with self.store.db() as c:
            actions = [r[0] for r in c.execute("SELECT action FROM evidence_use WHERE actor='w04' ORDER BY seq")]
        self.assertEqual(actions, ['unfold', 'cited'])

    def test_citation_limits(self):
        t = self.assign('w04', baseline=self.base)
        self.start('w04', 'g4')
        for ids in (['e-t1', 'e-t1'], [f'e-t{i}' for i in range(9)], 'e-t1', ['e-missing']):
            with self.assertRaises(ValueError, msg=ids):
                self.slots.report('w04', t['id'], 'g4', 'negative', 'x', used_evidence=ids)

    def test_digest_tamper_rejected(self):
        eid = self.publish()
        with self.store.db() as c:
            c.execute("UPDATE shared_evidence SET data='{}' WHERE id=?", (eid,))
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.slots.evidence.read('w04', eid=eid)

    def test_full_qualification_survives_preview(self):
        note = 'a' * 350 + ' ONLY on the stated baseline'
        self.publish(note=note)
        x = self.slots.evidence.read('w04')['entries'][0]
        self.assertTrue(x['preview_truncated'])
        self.assertEqual(len(x['author_statement_preview']), 300)
        self.assertEqual(self.slots.evidence.read('w04', eid=x['id'])['entries'][0]['backing']['report']['note'], note)

    def test_query_and_limits(self):
        self.publish(note='kernel tiling slower')
        self.publish('w01', note='cache warmup faster')
        self.assertEqual([x['owner'] for x in self.slots.evidence.read('w04', query='TILING')['entries']], ['w00'])
        self.assertEqual(len(self.slots.evidence.read('w04', limit=1)['entries']), 1)
        for kwargs in ({'limit': 0}, {'limit': 17}, {'query': 'q' * 501}):
            with self.assertRaises(ValueError):
                self.slots.evidence.read('w04', **kwargs)
        with self.assertRaisesRegex(ValueError, 'Unknown evidence'):
            self.slots.evidence.read('w04', eid='e-t99')
        with self.assertRaises(PermissionError):
            self.slots.evidence.read('w99')

    def test_rejected_generation_does_not_publish(self):
        t = self.assign('w00', baseline=self.base)
        self.start('w00', 'g')
        with self.assertRaises(PermissionError):
            self.slots.report('w00', t['id'], 'wrong', 'negative', 'Stale')
        self.assertEqual(self.slots.evidence.read('w04')['entries'], [])

    def test_report_without_candidate_does_not_invent_validation(self):
        eid = self.publish()
        x = self.slots.evidence.read('w04', eid=eid)['entries'][0]
        self.assertIsNone(x['evaluation'])
        self.assertEqual(x['verification']['artifact'], 'none')

    def test_automatic_checkpoint_is_evidence_too(self):
        t = self.assign('w00', baseline=self.base)
        self.start('w00', 'g')
        self.slots.checkpoint('w00', t['id'], 'g', 'Invocation ended; files kept')
        x = self.slots.evidence.read('w04', eid='e-' + t['id'])['entries'][0]
        self.assertEqual(x['outcome'], 'checkpoint')
        self.assertTrue(x['backing']['report']['automatic'])
        # A checkpoint for another generation is ignored.
        self.slots.checkpoint('w00', t['id'], 'other', 'ignored')
        self.assertEqual(self.slots.get('main', t['id'])['result']['note'], 'Invocation ended; files kept')

    def test_cross_group_unpromoted_artifact_access(self):
        candidate = helpers.fake_candidate(self.root, 'w00', 160000, label='nonleader')
        with self.assertRaises(PermissionError):
            self.store.source('w04', candidate)
        t = self.assign('w00', baseline=self.base)
        self.start('w00', 'g')
        self.slots.report('w00', t['id'], 'g', 'done', 'Measured regression; useful component remains a hypothesis', candidate)
        self.assertEqual(self.store.source('w04', candidate)['id'], candidate)
        with self.store.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM publications').fetchone()[0], 0)
        x = self.slots.evidence.read('w04', eid='e-' + t['id'])['entries'][0]
        self.assertEqual(x['verification']['artifact'], 'record_checked')
        self.assertEqual(x['evaluation']['score'], 160000)

    def test_changed_candidate_record_invalidates_evidence(self):
        candidate = helpers.fake_candidate(self.root, 'w00', 5, label='x')
        t = self.assign('w00', baseline=self.base)
        self.start('w00', 'g')
        self.slots.report('w00', t['id'], 'g', 'done', 'Scored', candidate)
        record = self.root / 'candidates' / candidate / 'candidate.json'
        data = json.loads(record.read_text())
        data['evaluation']['score'] = 999
        record.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'artifact changed'):
            self.slots.evidence.read('w04', eid='e-' + t['id'])

    def test_baseline_and_published_versions_are_readable_by_everyone(self):
        self.assertEqual(self.store.source('w03', self.base)['worker'], 'baseline')
        candidate = helpers.fake_candidate(self.root, 'w00', 7, label='best')
        with self.assertRaises(PermissionError):
            self.store.source('w03', candidate)
        helpers.write_json(self.root / 'versions.json', {'versions': [{'version': 1, 'candidate': candidate}]})
        self.assertEqual(self.store.source('w03', candidate)['id'], candidate)
        with self.assertRaisesRegex(ValueError, '64-character'):
            self.store.source('w03', 'abc')


class Findings(helpers.RunCase):
    """Scored findings (store.discover / search): outcomes against the baseline and group visibility."""
    PROJECT = {'team': {'max_workers': 4}, 'evaluation': {'command': 'true', 'direction': 'minimize'}}
    clock_start = 1000.0

    def setUp(self):
        super().setUp()
        self.base = helpers.fake_baseline(self.root, score=100, direction='minimize')
        g1 = self.op('create_group', name='a')['group']
        g2 = self.op('create_group', name='b')['group']
        self.a, self.b = self.worker(g1), self.worker(g1)
        self.c = self.worker(g2)

    def discover(self, actor, score, mechanism='cache', **extra):
        cid = helpers.fake_candidate(self.root, actor, score, label=mechanism, direction='minimize')
        payload = {'candidate': cid, 'baseline': self.base, 'mechanism': mechanism, 'tags': ['cache'],
                   'conditions': 'Fixed workload; compare on this precise baseline only.',
                   'claim': 'Measured local component hypothesis, not universal causality.', **extra}
        return self.store.discover(actor, payload)

    def test_outcomes_follow_the_direction(self):
        self.assertEqual(self.discover(self.a, 80)['outcome'], 'improved')
        self.assertEqual(self.discover(self.a, 120, 'slow')['outcome'], 'regressed')
        self.assertEqual(self.discover(self.a, 100, 'same')['outcome'], 'equal')
        self.assertEqual(self.store.metrics()['outcomes'], {'improved': 1, 'regressed': 1, 'equal': 1})

    def test_findings_are_visible_to_the_team_and_to_the_coordinator(self):
        # team.knowledge_scope = "team" (default); tests/test_inbox.py covers "group".
        finding = self.discover(self.a, 80)
        self.assertEqual([x['id'] for x in self.store.search(self.b)['items']], [finding['id']])
        self.assertEqual([x['id'] for x in self.store.search(self.c)['items']], [finding['id']])
        self.assertEqual(len(self.store.search('main', 'cache')['items']), 1)
        # A finding attached to a task is delivered to that worker.
        t = self.slots.assign('main', self.c, 'Build on the cache finding', baseline=self.base, findings=[finding['id']])
        self.slots.start(self.c, 'g', 5000)
        self.assertEqual([x['id'] for x in self.store.search(self.c)['items']], [finding['id']])
        self.assertTrue(any(u['kind'] == 'finding' for u in self.slots.current(self.c)['peer_updates']))
        self.assertEqual(self.slots.get('main', t['id'])['assignment']['findings'], [finding['id']])

    def test_discovery_validation(self):
        with self.assertRaisesRegex(ValueError, 'tags'):
            self.discover(self.a, 80, tags=['Bad Tag'])
        with self.assertRaisesRegex(PermissionError, 'not explicitly shared'):
            other = helpers.fake_candidate(self.root, self.c, 70, label='theirs', direction='minimize')
            self.store.discover(self.a, {'candidate': other, 'baseline': self.base, 'mechanism': 'm', 'conditions': 'c', 'claim': 'x'})
        with self.assertRaises(ValueError):
            self.store.search(self.a, limit=41)


class FeedbackCase(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 40, 'max_concurrent': 40}, 'task': {'time_limit': '1h'}}

    def setUp(self):
        super().setUp()
        self.run = Run(self.root)
        self.adapter = Adapter(self.run)
        self.workers(40)

    def report(self, worker='w00', outcome='negative', needs_decision=False, **extra):
        a = self.slots.assign('main', worker, 'Bounded independent neutral check', seconds=60)
        started = self.start(worker, 'gen-' + a['id'])
        self.assertIsNotNone(started)
        self.slots.report(worker, a['id'], 'gen-' + a['id'], outcome, 'Scoped evidence; no universal inference', needs_decision=needs_decision, **extra)
        self.team.acknowledge_exit(worker, 'gen-' + a['id'])
        return a['id']


class Feedback(FeedbackCase):
    def test_routine_delivery_never_means_semantic_review(self):
        tid = self.report()
        p = self.adapter.call('observe', {})
        self.assertEqual(p['feedback']['counts']['undelivered'], 1)
        self.adapter.call('observe', {})
        self.assertEqual(self.slots.feedback.packet()['counts']['undelivered'], 0)
        self.assertIsNone(self.slots.get('main', tid)['result']['review'])
        self.assertEqual(len(self.slots.feedback.history('Scoped evidence')), 1)
        self.assertEqual(self.slots.board()['unreviewed_total'], 0)

    def test_process_restart_replays_unconfirmed_batch(self):
        self.report()
        first = self.adapter.call('observe', {})
        restarted = Adapter(self.run)
        self.assertEqual(first['feedback']['notifications'], restarted.call('observe', {})['feedback']['notifications'])

    def test_bad_id_cannot_abort_valid_siblings(self):
        t1 = self.report('w00', 'blocked')
        t2 = self.report('w01', 'checkpoint')
        r = self.adapter.call('resolve', {'decisions': [{'task': t, 'decision': 'followup', 'note': 'New bounded validation follows'} for t in [t1, 't999999', t2]]})
        self.assertEqual(r['result']['failed'], 1)
        self.assertIsNotNone(self.slots.get('main', t2)['result']['review'])
        self.assertEqual(r['feedback']['counts']['pending_decisions'], 0)

    def test_wrong_field_fails_visibly_with_feedback(self):
        self.report()
        r = self.adapter.call('observe', {'unreviewed': True})
        self.assertFalse(r['ok'])
        self.assertIn('Unknown argument', r['result']['error'])
        self.assertEqual(len(r['feedback']['notifications']), 1)
        r = self.adapter.call('cancel', {'task': 't1'})
        self.assertIn('Missing required argument', r['result']['error'])
        self.assertFalse(self.adapter.call('observe', [])['ok'])

    def test_escalation_pauses_only_affected_worker(self):
        t = self.report(needs_decision=True)
        self.slots.assign('main', 'w00', 'Next independent task')
        self.assertIsNone(self.start('w00', 'next'))
        self.assertIn('w00', self.slots.feedback.packet()['paused_workers'])
        self.report('w04')
        self.slots.review('main', t, 'followup', 'Proceed with revised conditions')
        self.assertIsNotNone(self.start('w00', 'next'))

    def test_old_decision_never_hides_new_notifications(self):
        self.report('w00', 'blocked')
        for i in range(1, 40):
            self.report(f'w{i:02d}')
        seen = set()
        for _ in range(5):
            p = self.adapter.call('observe', {})['feedback']
            seen.update(n['receipt'] for n in p['notifications'])
        self.assertEqual(len(seen), 40)
        self.assertEqual(p['counts']['pending_decisions'], 1)
        self.assertEqual(p['counts']['undelivered'], 0)
        self.assertEqual(len(p['decisions']), 1)

    def test_report_idempotent_and_stale_generation_fenced(self):
        t = self.report()
        r = self.slots.report('w00', t, 'gen-' + t, 'negative', 'Scoped evidence; no universal inference')
        self.assertTrue(r['duplicate'])
        self.assertEqual(self.slots.feedback.packet()['counts']['total'], 1)
        with self.assertRaises(PermissionError):
            self.slots.report('w00', t, 'old', 'negative', 'late')
        with self.assertRaisesRegex(PermissionError, 'no longer active'):
            self.slots.report('w00', t, 'gen-' + t, 'done', 'A different result')

    def test_worker_board_does_not_leak_central_feedback(self):
        g1 = self.op('create_group', name='one')['group']
        g2 = self.op('create_group', name='two')['group']
        for w, g in (('w00', g1), ('w01', g1), ('w20', g2)):
            self.op('move', worker=w, group=g)
        self.report('w20', 'blocked')
        self.report('w01', 'blocked')
        board = self.run.board('w00')['research']
        self.assertNotIn('feedback', board)
        self.assertEqual({x['worker'] for x in board['workers']}, {'w00', 'w01'})
        self.assertEqual([r['worker'] for r in board['unreviewed_results']], ['w01'])
        self.assertEqual(board['unreviewed_total'], 1)
        self.assertIn('feedback', self.run.board('main')['research'])

    def test_stdout_failure_replays_without_false_receipt(self):
        self.report()

        class Broken(io.StringIO):
            def write(self, s):
                raise BrokenPipeError('Injected consumer failure')

        env = {'SWARM_ROOT': str(self.root), 'SWARM_ROLE': 'coordinator', 'SWARM_WORKER': 'main'}
        with patch.dict(os.environ, env), patch('sys.stdout', new=Broken()):
            with self.assertRaises(BrokenPipeError):
                coordinator_cli.main(['observe'])
        saved = json.loads((self.root / 'control/coordinator-last-response.json').read_text())
        self.assertEqual(len(saved['feedback']['notifications']), 1)               # kept for the next coordinator turn
        self.assertEqual(self.slots.feedback.packet()['counts']['undelivered'], 1)  # no false receipt
        out = io.StringIO()
        with patch.dict(os.environ, env), patch('sys.stdout', new=out):
            self.assertEqual(coordinator_cli.main(['observe']), 0)
        header, body = out.getvalue().split('\n', 1)
        self.assertEqual(header, coordinator_cli.HEADER.strip())
        self.assertEqual(json.loads(body)['feedback']['notifications'], saved['feedback']['notifications'])
        self.assertEqual(self.slots.feedback.packet()['counts']['undelivered'], 0)

    def test_cli_requires_the_coordinator_role_and_files_inside_the_run(self):
        outside = self.base / 'ops.json'
        outside.write_text('{}')
        with patch.dict(os.environ, {'SWARM_ROOT': str(self.root), 'SWARM_ROLE': 'worker', 'SWARM_WORKER': 'w00'}):
            with self.assertRaises(PermissionError):
                coordinator_cli.main(['observe'])
        with patch.dict(os.environ, {'SWARM_ROOT': str(self.root), 'SWARM_ROLE': 'coordinator', 'SWARM_WORKER': 'main'}):
            with self.assertRaisesRegex(ValueError, 'inside this run'):
                coordinator_cli.main(['observe', '--file', str(outside)])

    def test_real_cli_process_schema_error_and_poison_batch(self):
        t = self.report(needs_decision=True)
        env = {**os.environ, 'SWARM_ROOT': str(self.root), 'SWARM_ROLE': 'coordinator', 'SWARM_WORKER': 'main',
               'PYTHONPATH': str(helpers.REPO), 'PYTHONDONTWRITEBYTECODE': '1'}

        def run(op, params):
            p = subprocess.run([sys.executable, '-m', 'sol_pi_swarm.coordinator_cli', op, '--json', json.dumps(params)],
                               env=env, text=True, capture_output=True, timeout=30, cwd=self.base)
            return p.returncode, json.loads(p.stdout.split('\n', 1)[1])
        rc, response = run('observe', {'bad_field': 1})
        self.assertEqual(rc, 2)
        self.assertFalse(response['ok'])
        self.assertEqual(self.slots.feedback.packet()['counts']['undelivered'], 0)   # the error response still delivered feedback
        self.assertIsNone(self.slots.get('main', t)['result']['review'])
        rc, response = run('resolve', {'decisions': [{'task': tid, 'decision': 'accept', 'note': 'Evidence checked'} for tid in ('bad-id', t)]})
        self.assertEqual(rc, 0)
        self.assertEqual(response['result']['failed'], 1)
        self.assertEqual(self.slots.feedback.packet()['counts']['pending_decisions'], 0)
        events = [json.loads(line)['type'] for line in (self.root / 'events.jsonl').read_text().splitlines()]
        self.assertEqual(events.count('feedback_emitted'), 2)

    def test_runtime_uses_existing_cli_no_mcp_or_policy_override(self):
        from sol_pi_swarm.runtime.codex import Codex
        policy = prompts.coordinator_policy(self.root, self.config)
        self.assertIn('coordinator_cli.py', policy)
        (self.root / 'control/coordinator-policy.md').write_text(policy)
        args, _ = Codex(self.config).coordinator_command(self.root, self.root / 'sessions/main.jsonl', 'go')
        self.assertFalse(any('mcp_servers.' in x for x in args))
        r = {'feedback': {'notifications': [{'task': 't0', 'note': 'recover this emitted evidence'}]}}
        (self.root / 'control/coordinator-last-response.json').write_text(json.dumps(r))
        self.assertIn('recover this emitted evidence', prompts.coordinator_prompt(self.root, self.config, 2))
        self.assertNotIn('recover this emitted evidence', prompts.coordinator_prompt(self.root, self.config, 1))

    def test_history_search_and_validation(self):
        t1 = self.report('w00')
        t2 = self.report('w01')
        items = self.slots.feedback.history('', 0)
        self.assertEqual([x['task'] for x in items], [t1, t2])
        self.assertEqual([x['task'] for x in self.slots.feedback.history('', items[0]['receipt'])], [t2])
        self.assertEqual(self.adapter.call('inspect', {'query': 'Scoped', 'after': 1})['result'][0]['task'], t2)
        self.assertEqual(self.adapter.call('inspect', {'task': t1})['result']['state'], 'negative')
        for query, after in (('q' * 301, 0), ('', -1), ('', '3')):
            with self.assertRaises(ValueError):
                self.slots.feedback.history(query, after)

    def test_slow_consumer_bounds_40_workers_at_80_reports(self):
        for i in range(40):
            w = f'w{i:02d}'
            self.report(w)
            self.report(w)
            self.slots.assign('main', w, 'Preauthorized next check')
            self.assertIsNone(self.start(w, 'third'))
        p = self.slots.feedback.packet()
        self.assertEqual(p['counts']['undelivered'], 80)
        self.assertEqual(len(p['paused_workers']), 40)
        for _ in range(8):
            self.adapter.call('observe', {})
        self.assertEqual(self.slots.feedback.packet()['counts']['undelivered'], 0)
        for i in range(40):
            self.assertIsNotNone(self.start(f'w{i:02d}', 'third'))


class FeedbackStress(FeedbackCase):
    CYCLES = 8

    def test_concurrent_40_workers_reports_with_faults(self):
        seen, max_pending = set(), 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=40) as pool:
            for _ in range(self.CYCLES):
                list(pool.map(lambda i: self.report(f'w{i:02d}', needs_decision=(i % 10 == 0)), range(40)))
                for page in range(5):
                    args = {} if page != 1 else {'bad_field': 1}
                    p = self.adapter.call('observe', args)['feedback']
                    seen.update(x['receipt'] for x in p['notifications'])
                    max_pending = max(max_pending, p['counts']['undelivered'])
                    # Resolve all escalations; one poison ID does not stop valid decisions.
                    if p['decisions']:
                        entries = [{'task': 't-not-real', 'decision': 'accept', 'note': 'Injected invalid ID'}]
                        entries += [{'task': d['task'], 'decision': 'followup', 'note': 'Conditional evidence integrated'} for d in p['decisions']]
                        q = self.adapter.call('resolve', {'decisions': entries})
                        seen.update(x['receipt'] for x in q['feedback']['notifications'])
                        self.assertEqual(q['result']['failed'], 1)
                # Drain transport independently of semantic decisions.
                while self.slots.feedback.packet()['counts']['undelivered']:
                    seen.update(x['receipt'] for x in self.adapter.call('observe', {})['feedback']['notifications'])
        total = 40 * self.CYCLES
        self.assertEqual(self.slots.feedback.packet()['counts'], {'total': total, 'undelivered': 0, 'pending_decisions': 0})
        self.assertEqual(len(seen), total)
        with self.store.db() as c:
            self.assertEqual(c.execute('SELECT count(DISTINCT id) FROM tasks').fetchone()[0], total)


class CandidateFeedback(helpers.RunCase):
    PROJECT = {'team': {'max_workers': 2}, 'evaluation': {'command': 'true'}}

    def test_candidate_report_always_requires_decision(self):
        base = helpers.fake_baseline(self.root)
        w = self.worker()
        cid = helpers.fake_candidate(self.root, w, 3)
        t = self.assign(w, baseline=base)
        self.start(w, 'g')
        self.slots.report(w, t['id'], 'g', 'done', 'Measured candidate', cid)
        packet = self.slots.feedback.packet()
        self.assertEqual(packet['counts']['pending_decisions'], 1)
        self.assertEqual(packet['decisions'][0]['candidate'], cid)
        self.assertEqual(packet['decisions'][0]['evaluation'], {'correct': True, 'score': 3})
        self.assertEqual(self.slots.board()['unreviewed_results'][0]['candidate'], cid)


class EvidenceOwnOnly(helpers.RunCase):
    """team.shared_evidence = "own": a worker reads only its own reports, the coordinator reads all."""
    PROJECT = {'team': {'max_workers': 8, 'shared_evidence': 'own'}, 'evaluation': {'command': 'true'}}
    clock_start = 1000.0
    publish = Evidence.publish

    def setUp(self):
        super().setUp()
        self.base = helpers.fake_baseline(self.root)
        self.workers(8)

    def test_a_teammates_reported_candidate_stays_private(self):
        candidate = helpers.fake_candidate(self.root, 'w00', 160000, label='nonleader')
        t = self.assign('w00', baseline=self.base)
        self.start('w00', 'g')
        self.slots.report('w00', t['id'], 'g', 'done', 'Measured regression', candidate)
        with self.assertRaises(PermissionError):
            self.store.source('w04', candidate)
        self.assertEqual(self.store.source('w00', candidate)['id'], candidate)
        self.assertEqual(self.store.source('main', candidate)['id'], candidate)

    def test_cross_group_before_coordinator_review(self):
        eid = self.publish()
        self.assertEqual(self.slots.evidence.read('w04')['entries'], [])
        with self.assertRaisesRegex(ValueError, 'Unknown evidence ID'):
            self.slots.evidence.read('w04', eid=eid)
        self.assertEqual([x['id'] for x in self.slots.evidence.read('w00')['entries']], [eid])
        self.assertEqual(self.slots.evidence.read('w00', eid=eid)['entries'][0]['owner'], 'w00')
        self.assertEqual([x['id'] for x in self.slots.evidence.read('main')['entries']], [eid])
        self.assertIn('Your own reports only', self.slots.evidence.read('w04')['scope'])

    def test_unfolded_citation_and_no_automatic_adoption(self):
        eid = self.publish()
        t = self.assign('w04', baseline=self.base)
        self.start('w04', 'g4')
        with self.assertRaisesRegex(ValueError, 'Unfold evidence'):
            self.slots.report('w04', t['id'], 'g4', 'negative', 'Use shared evidence', used_evidence=[eid])

    def test_query_and_limits(self):
        self.publish(note='kernel tiling slower')
        self.publish('w01', note='cache warmup faster')
        self.assertEqual(self.slots.evidence.read('w04', query='TILING')['entries'], [])
        self.assertEqual([x['owner'] for x in self.slots.evidence.read('w00', query='TILING')['entries']], ['w00'])
        self.assertEqual([x['owner'] for x in self.slots.evidence.read('main', query='')['entries']], ['w01', 'w00'])

    def test_digest_tamper_rejected(self):
        eid = self.publish()
        with self.store.db() as c:
            c.execute("UPDATE shared_evidence SET data='{}' WHERE id=?", (eid,))
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.slots.evidence.read('w00', eid=eid)


if __name__ == '__main__':
    unittest.main()
