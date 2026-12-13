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


if __name__ == '__main__':
    unittest.main()
