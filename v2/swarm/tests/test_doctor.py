# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers
from sol_pi_swarm import doctor
from sol_pi_swarm.doctor import answered_ready


class AnsweredReady(unittest.TestCase):
    def test_marker_with_or_without_period(self):
        self.assertTrue(answered_ready('SWARM_READY'))
        self.assertTrue(answered_ready(' SWARM_READY.\n'))

    def test_other_answers_fail(self):
        for answer in ('', 'SWARM', 'swarm_ready', 'SWARM_READY now', 'Ready: SWARM_READY'):
            self.assertFalse(answered_ready(answer), answer)


class ProbeStdin(unittest.TestCase):
    """Pi reads a non-terminal stdin to its end before it starts, so a probe must not inherit an open one."""

    def test_pi_probes_get_an_empty_stdin(self):
        seen = {}

        def fake_run(args, **kwargs):
            seen.update(kwargs)
            return subprocess.CompletedProcess(args, 0, '', '')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(doctor.subprocess, 'run', fake_run):
            config = helpers.resolve(Path(tmp))
            pi = SimpleNamespace(probe_command=lambda *args: ['pi'])
            doctor.probe_one(Path(tmp), config, Path(tmp), pi, {}, 'p', 'worker', 'pi', 'sol', 'xhigh', 5)
        self.assertIs(seen.get('stdin'), subprocess.DEVNULL)
        self.assertNotIn('input', seen)


class NodeMinimum(unittest.TestCase):
    """Pi 1.3.0 declares node >= 22.19.0, so the minor version counts too."""

    def node_ok(self, node_version):
        config = {'runtimes': {'pi': {'executable': 'pi', 'sol_pi': False}},
                  'coordinator': {'runtime': 'pi'}, 'isolation': {'mode': 'none'}}
        versions = {'node': node_version, 'git': 'git version 2.45.0', 'pi': '1.3.0'}
        with mock.patch.object(doctor, '_version', lambda command: versions.get(command[0])), \
                mock.patch.object(doctor, 'used_providers', lambda config: []):
            checks = {name: ok for name, ok, _ in doctor.tool_checks(config)}
        return checks['node >= 22.19']

    def test_older_minor_versions_fail(self):
        for version in ('v22.0.0', 'v22.18.1', 'v20.19.0', None):
            self.assertFalse(self.node_ok(version), version)

    def test_22_19_and_newer_pass(self):
        for version in ('v22.19.0', 'v22.20.1', 'v24.1.0', 'v26.0.0'):
            self.assertTrue(self.node_ok(version), version)


if __name__ == '__main__':
    unittest.main()
