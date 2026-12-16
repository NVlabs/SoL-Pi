# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Coordinator and worker prompts: high-level dynamic-team policy, work-line protocol and per-mode variants."""
import json
import tempfile
import unittest
from pathlib import Path

import helpers
from sol_pi_swarm import prompts


def config_for(project_cfg=None):
    with tempfile.TemporaryDirectory() as tmp:
        return helpers.resolve(Path(tmp), project_cfg)


SCORED = {'evaluation': {'command': './score.sh', 'direction': 'minimize', 'timeout': '5m', 'parallel': 3}}
SINGLE = {'team': {'mode': 'single'}, 'features': {'single_mode': True}}


class Coordinator(unittest.TestCase):
    root = Path('/runs/r1')

    def test_policy_is_high_level_without_a_fixed_roster(self):
        config = config_for()
        policy = prompts.coordinator_policy(self.root, config)
        contract = prompts.runtime_contract(self.root, config)
        self.assertEqual((contract['workers'], contract['groups']), ([], []))
        self.assertTrue(contract['dynamic_swarm'])
        self.assertEqual(contract['capacity'], {'workers': 20, 'concurrent_workers': 20})
        self.assertEqual(contract['instruction_audit_marker'], prompts.MARKER)
        self.assertIn('# Trusted Runtime Contract', policy)
        self.assertIn('coordinator_cli.py', policy)
        brief = prompts.task_brief(self.root, config)
        self.assertIn('decide how to organize the work', brief['bootstrap'])
        self.assertIn(f'{self.root}/TASK.md', brief['objective'])
        self.assertNotIn('All four members', policy)
        # observe's watch option is described with the same limits the controller enforces.
        from sol_pi_swarm import coordinator_tools
        self.assertEqual((prompts.WATCH_MAX, prompts.WATCH_SETTLE_SECONDS, prompts.LONG_WAIT_MAX),
                         (coordinator_tools.WATCH_MAX, coordinator_tools.WATCH_SETTLE_SECONDS, coordinator_tools.LONG_WAIT_MAX))
        self.assertIn('"watch":[PID or result file, ...]', contract['bindings']['wait']['description'])

    def test_team_sized_by_routes_and_routes_given_as_whole_tasks(self):
        # The team-sizing and whole-route sentences only: the coordinator keeps its own work line
        # and no worker count is prescribed.
        policy = prompts.coordinator_policy(self.root, config_for())
        self.assertIn('Size the team by independent routes, not by sub-goals', policy)
        self.assertIn('Give a route to its worker as one task that runs until a clear stop condition', policy)
        self.assertIn('rather than as a chain of short follow-up tasks', policy)
        self.assertIn('ablation sweeps to a worker as one assignment with the variant list and a stop condition', policy)
        self.assertIn('You may read, edit, build, test and submit in your own work line', policy)
        self.assertNotIn('three to five', policy)

    def test_one_consistent_division_of_labour(self):
        config = config_for()
        policy = prompts.coordinator_policy(self.root, config)
        # The coordinator may implement; nothing says otherwise anywhere in its prompt.
        for phrase in ('Do not take over', 'workers implement and evaluate', 'Workers own substantive', 'worker-led'):
            self.assertNotIn(phrase, policy)
        self.assertNotIn('workers implement and evaluate', json.dumps(prompts.task_brief(self.root, config)))
        self.assertIn('# Choosing how to organize the work', policy)
        for pattern in ('Separable parts', 'Uncertain approach', 'One long dependent chain', 'Small or tightly coupled'):
            self.assertIn(pattern, policy)
        # The general policy must hold for tasks without a scorer: no score or scorer is assumed.
        general = (Path(prompts.__file__).parent / 'coordinator_policy.md').read_text().lower()
        for word in ('score', 'scorer', 'evaluation', 'benchmark'):
            self.assertNotIn(word, general)
        self.assertIn('prescribes how the work is divided, follow it', policy)
        self.assertIn('Choosing how to organize the work', prompts.runtime_contract(self.root, config)['team_organization'])

    def test_work_line_protocol_and_long_wait(self):
        config = config_for({'team': {'shared_line_limit': 3}, 'task': {'check': 'make test'}})
        contract = prompts.runtime_contract(self.root, config)
        lines = contract['team_protocol_contract']
        self.assertIn('TEAM PROTOCOL V6', lines)
        self.assertIn('merge --json', lines)
        self.assertIn('At most 3 actors share one line', lines)
        self.assertIn('merge runs it on the result', lines)
        self.assertIn('"wait_seconds":600', contract['bindings']['wait']['description'])
        self.assertIn('up to 600 s', contract['coordinator_long_wait'])
        self.assertIn('compact_output_contract', contract)
        self.assertIn('shared_evidence_contract', contract)

    def test_scored_and_unscored_variants(self):
        plain = prompts.runtime_contract(self.root, config_for())
        scored = prompts.runtime_contract(self.root, config_for(SCORED))
        self.assertIn('accept --json', plain['bindings']['accept']['description'])
        self.assertIn('promote --json', scored['bindings']['accept']['description'])
        self.assertIn('There is no scorer', plain['evaluation'])
        self.assertIn('./score.sh', scored['evaluation'])
        self.assertIn('direction: minimize', scored['evaluation'])
        self.assertIn('up to 3 run at once and further submissions wait in a queue automatically', scored['evaluation'])
        self.assertIn('do not reserve the scorer for yourself', scored['evaluation'])
        self.assertIn('promote', json.dumps(prompts.task_brief(self.root, config_for(SCORED))))
        self.assertNotIn('promote', json.dumps(prompts.task_brief(self.root, config_for())))

    def test_single_mode_contract_drops_the_team(self):
        config = config_for(SINGLE)
        contract = prompts.runtime_contract(self.root, config)
        self.assertFalse(contract['dynamic_swarm'])
        for name in ('team', 'merge', 'delegate', 'record'):
            self.assertNotIn(name, contract['bindings'])
        for key in ('team_protocol_contract', 'capacity', 'shared_task_contract', 'coordinator_long_wait'):
            self.assertNotIn(key, contract)
        self.assertIn('You work alone', json.dumps(prompts.task_brief(self.root, config)))
        self.assertIn('# Task Brief', prompts.single_prompt(self.root, config, 1))
        self.assertIn('Turn 2', prompts.single_prompt(self.root, config, 2))
        self.assertNotEqual(prompts.policy_sha256(self.root, config), prompts.policy_sha256(self.root, config_for()))

    def test_guidance_from_the_task_replaces_the_default(self):
        config = config_for({'task': {'guidance': 'Use at most two workers; the GPU is shared.'}})
        self.assertEqual(prompts.guidance(config), 'Use at most two workers; the GPU is shared.')
        self.assertIn('Use at most two workers', prompts.task_brief(self.root, config)['bootstrap'])

    def test_later_turns_carry_the_last_emitted_feedback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'control').mkdir()
            config = config_for()
            self.assertIn('# Task Brief', prompts.coordinator_prompt(root, config, 1))
            self.assertNotIn('Last emitted feedback', prompts.coordinator_prompt(root, config, 2))
            (root / 'control/coordinator-last-response.json').write_text(json.dumps({'feedback': {'notifications': [{'task': 't4', 'note': 'emitted'}]}}))
            later = prompts.coordinator_prompt(root, config, 3)
            self.assertIn('coordinator-turn-2', later)
            self.assertIn('emitted', later)


class Worker(unittest.TestCase):
    root = Path('/runs/r1')

    def test_first_turn_contract(self):
        config = config_for()
        text = prompts.worker_prompt(self.root, config, 'w00', 1)
        for needed in ('TEAM PROTOCOL V6', 'REPORT INDEX', 'COMPACT WORK OUTPUT', 'SHARED EVIDENCE', 'FIRST run work', 'You are w00',
                       f'{self.root}/harness/swarm.py', f'{self.root}/TASK.md', 'There is no scorer', 'Turn 1'):
            self.assertIn(needed, text)
        self.assertIn(f"{config['models']['sol']['id']} xhigh", text)
        self.assertNotIn('--candidate', text)
        self.assertNotIn('in group 0', text)

    def test_later_turn_starts_with_work_again(self):
        text = prompts.worker_prompt(self.root, config_for(), 'w03', 2)
        self.assertIn('Resume as w03', text)
        self.assertIn('NEW task identity', text)
        self.assertIn('Turn 2', text)

    def test_own_evidence_mode(self):
        default = config_for()
        own = config_for({'team': {'shared_evidence': 'own'}})
        self.assertIn('All groups can directly read', prompts.worker_prompt(self.root, default, 'w00', 1))
        text = prompts.worker_prompt(self.root, own, 'w00', 1)
        self.assertIn('own reports only', text)
        self.assertNotIn('All groups can directly read', text)
        contract = prompts.runtime_contract(self.root, own)['shared_evidence_contract']
        self.assertIn("put it in that worker's assignment yourself", contract)
        self.assertEqual(prompts.runtime_contract(self.root, default)['shared_evidence_contract'],
                         prompts.evidence_contract(self.root, default))
        self.assertIn('Workers can retrieve original reports and the code snapshot each one points to, and adopt a snapshot into their own work line.',
                      prompts.team_contract(default))
        self.assertIn('adopt a snapshot into their own work line, and read scored candidates directly.', prompts.team_contract(config_for(SCORED)))
        worker = prompts.worker_prompt(self.root, default, 'w00', 1)
        self.assertIn('source --evidence e-tNN', worker)
        self.assertIn('adopt --evidence e-tNN', worker)
        self.assertIn('Workers can retrieve only their own original reports', prompts.team_contract(own))
        self.assertNotIn('Workers can retrieve original reports', prompts.team_contract(own))

    def test_notes_off_mode(self):
        off = config_for({'team': {'worker_notes': False, 'push_updates': False, 'knowledge_scope': 'group'}})
        text = prompts.worker_prompt(self.root, off, 'w00', 1)
        self.assertIn('Notes between workers are off in this run', text)
        self.assertNotIn('note --text', text)
        self.assertNotIn('TEAM UPDATES', text)
        self.assertIn('Share with note --text', prompts.worker_prompt(self.root, config_for(), 'w00', 1))

    def test_scored_worker_prompt(self):
        text = prompts.worker_prompt(self.root, config_for(SCORED), 'w00', 1)
        self.assertIn('submit --note', text)
        self.assertIn('./score.sh', text)
        self.assertIn('[--candidate ID]', text)
        self.assertIn('or the scorer', text)

    def test_plain_pi_and_check_command(self):
        text = prompts.worker_prompt(self.root, config_for({'runtime': {'pi': {'sol_pi': False}}, 'task': {'check': 'pytest -q'}}), 'w00', 1)
        self.assertIn('Pi/', text)
        self.assertNotIn('SoL-Pi', text)
        self.assertIn('pytest -q', text)

    def test_skills_are_listed_for_everyone(self):
        config = config_for({'task': {'skills': ['/skills/lean-proof']}})
        self.assertIn(f'{self.root}/resources/lean-proof/SKILL.md', prompts.worker_prompt(self.root, config, 'w00', 1))
        self.assertIn('skills', prompts.runtime_contract(self.root, config))


if __name__ == '__main__':
    unittest.main()
