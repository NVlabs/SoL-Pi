# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""End to end without real models: setup, readiness probes, supervisor, gateway, scoring, audit, export.

tests/fake_pi.py stands in for Pi and runs scripted controller commands; a local HTTP server stands
in for the model provider. Each scenario runs the real supervisor for about 40 seconds.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from sol_pi_swarm import doctor
from sol_pi_swarm.audit import audit
from sol_pi_swarm.export import export
from sol_pi_swarm.setup import prepare, record_baseline
from sol_pi_swarm.supervisor import Supervisor
from sol_pi_swarm.util import read_json

FAKE_PI = Path(__file__).with_name('fake_pi.py')
DECISION = '{"handoff": false, "phase": "check", "reason": "fake provider"}'
GIT = ['git', '-c', 'user.name=Test', '-c', 'user.email=test@localhost', '-c', 'commit.gpgsign=false']


class FakeProvider:
    """Answers Responses and Messages requests with fixed usage; records what it received."""

    def __init__(self):
        self.requests = []
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                auth = self.headers.get('Authorization') or ('x-api-key ' + self.headers['x-api-key'] if self.headers.get('x-api-key') else None)
                provider.requests.append({'path': self.path, 'auth': auth, 'model': body.get('model'), 'body': body})
                # The text is a judge decision so that the readiness probe of the handoff judge passes; fake Pi ignores it.
                if self.path.endswith('/messages'):
                    payload = {'content': [{'type': 'text', 'text': DECISION}],
                               'usage': {'input_tokens': 80, 'output_tokens': 5, 'cache_read_input_tokens': 10, 'cache_creation_input_tokens': 0}}
                else:
                    payload = {'id': 'resp', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': DECISION}]}],
                               'usage': {'input_tokens': 100, 'output_tokens': 10, 'input_tokens_details': {'cached_tokens': 40}}}
                data = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/v1'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def git(cwd, *args):
    return subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.provider = FakeProvider()
        key = self.base / 'fake.key'
        key.write_text('test-provider-key\n')
        key.chmod(0o600)
        self.overrides = {
            # Both default providers point at the fake one; each keeps its own auth style.
            'providers': {'openai': {'base_url': self.provider.url, 'key_file': str(key)},
                          'anthropic': {'base_url': self.provider.url, 'key_file': str(key)}},
            'runtime': {'pi': {'executable': str(FAKE_PI), 'sol_pi': False}},
            'dashboard': {'port': 0},
            'team': {'max_workers': 2, 'max_concurrent': 2},
            'task': {'time_limit': 40},
        }
        self.environ = dict(os.environ)
        os.environ['SOL_PI_SWARM_CONFIG'] = str(self.base / 'no-user-config.toml')
        FAKE_PI.chmod(0o755)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.environ)
        self.provider.close()
        self.tmp.cleanup()

    def project(self, files):
        project = self.base / 'project'
        project.mkdir()
        for name, text in files.items():
            (project / name).write_text(text)
        git(project, 'init', '-q', '-b', 'main')
        git(project, 'add', '.')
        git(project, 'commit', '-q', '-m', 'initial')
        return project

    def run_swarm(self, project, statement, project_config, script):
        (self.base / 'script.json').write_text(json.dumps(script))
        os.environ['FAKE_PI_SCRIPT'] = str(self.base / 'script.json')
        root = prepare(project, statement, project_config, self.overrides, runs_dir=self.base / 'runs')
        config = json.loads((root / 'run.json').read_text())
        probes = doctor.probe_models(root, config)
        self.assertTrue(all(p['passed'] for p in probes), probes)
        record_baseline(root)
        Supervisor(root).supervise()
        result = audit(root)
        summary = export(root)
        return root, result, summary

    def transcript(self, root, actor):
        path = root / 'logs' / f'fake-{actor}.jsonl'
        return path.read_text() if path.exists() else ''

    def test_accept_flow_without_scorer(self):
        project = self.project({'app.py': 'def add(a, b):\n    return a - b\n',
                                'test_app.py': 'import unittest\nfrom app import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n'})
        fixed = 'def add(a, b):\\n    return a + b\\n'
        script = {
            'main': {
                '1': ['{coord} team --json \'{"action":"create_worker","request_id":"r1"}\'',
                      '{coord} dispatch --json \'{"tasks":[{"worker":"w00","goal":"Fix add in app.py so the tests pass.","seconds":30}]}\''],
                '2': ['{coord} observe --json \'{"wait_seconds":20}\'',
                      '{coord} merge --json \'{"source":"w00","target":"trunk"}\'',
                      '{coord} resolve --json \'{"decisions":[{"task":"t1","decision":"accept","note":"merged into trunk"}]}\'',
                      '{coord} accept --json \'{"line":"trunk","note":"add() fixed; tests pass"}\''],
                '*': ['{coord} observe --json \'{"wait_seconds":5}\''],
            },
            'w00': {'1': ['{swarm} work', f'printf "{fixed}" > app.py',
                          '{swarm} report --outcome done --note "Changed subtraction to addition; python3 -m unittest passes." --summary "add fixed" --files app.py']},
        }
        root, result, summary = self.run_swarm(project, 'Fix add() in app.py.', {'task': {'check': f'{sys.executable} -m unittest -q test_app'}}, script)
        versions = read_json(root / 'versions.json')['versions']
        self.assertEqual(len(versions), 2, self.transcript(root, 'main'))
        self.assertEqual(versions[1]['worker'], 'main')
        self.assertTrue(versions[1]['check']['ok'])
        self.assertEqual(result['status'], 'passed', result['failed_checks'])
        branch = summary['branches']['versions']
        self.assertIn('a + b', git(project, 'show', f'{branch}:app.py'))
        self.assertEqual(git(project, 'rev-parse', '--abbrev-ref', 'HEAD'), 'main')
        self.assertIn('a - b', (project / 'app.py').read_text())
        # Every model call went through the gateway with the provider key, never the actor token.
        self.assertTrue(self.provider.requests)
        self.assertTrue(all(r['auth'] == ('x-api-key test-provider-key' if r['path'].endswith('/messages') else 'Bearer test-provider-key')
                            for r in self.provider.requests), [(r['path'], r['auth'] and r['auth'][:9]) for r in self.provider.requests])
        usage = read_json(root / 'usage.json')
        self.assertGreater(usage['total_cost_usd'], 0)
        report = json.loads(self.transcript(root, 'w00').splitlines()[0])['transcript'][-1]
        self.assertEqual(report['returncode'], 0, report)

    def test_single_mode(self):
        project = self.project({'notes.txt': 'draft\n'})
        script = {'main': {'1': ['{coord} observe', 'echo final > notes.txt',
                                 '{coord} accept --json \'{"line":"trunk","note":"notes finished"}\''],
                           '*': ['{coord} observe']}}
        self.overrides['features'] = {'single_mode': True}
        root, result, summary = self.run_swarm(project, 'Finish the notes.', {'team': {'mode': 'single'}}, script)
        versions = read_json(root / 'versions.json')['versions']
        self.assertEqual(len(versions), 2, self.transcript(root, 'main'))
        self.assertEqual(result['status'], 'passed', result['failed_checks'])
        self.assertEqual(git(project, 'show', f"{summary['branches']['versions']}:notes.txt"), 'final')
        self.assertFalse(list((root / 'sessions').glob('w*.jsonl')))

    def test_score_and_promote_flow(self):
        project = self.project({'value.txt': '1\n', 'score.py': 'print(float(open("value.txt").read()))\n'})
        script = {
            'main': {
                '1': ['{coord} team --json \'{"action":"create_worker","request_id":"r1"}\'',
                      '{coord} dispatch --json \'{"tasks":[{"worker":"w00","goal":"Raise the value.","seconds":30}]}\''],
                '2': ['{coord} observe --json \'{"wait_seconds":20}\'',
                      'ID=$(python3 -c "import json,glob;print(json.load(open(glob.glob(\'{root}/candidates/*/candidate.json\')[0]))[\'id\'])") && '
                      '{coord} promote --json "{\\"candidate\\":\\"$ID\\",\\"note\\":\\"value 5 scores higher\\"}"'],
                '*': ['{coord} observe --json \'{"wait_seconds":5}\''],
            },
            'w00': {'1': ['{swarm} work', 'echo 5 > value.txt',
                          'ID=$({swarm} submit --note "value 5" | python3 -c "import json,sys;print(json.load(sys.stdin)[\'id\'])") && '
                          '{swarm} report --outcome done --candidate $ID --note "Scored 5." --summary "score 5"']},
        }
        evaluation = {'evaluation': {'command': f'{sys.executable} score.py', 'direction': 'maximize', 'timeout': 30, 'parallel': 2}}
        root, result, summary = self.run_swarm(project, 'Make the score as high as possible.', evaluation, script)
        versions = read_json(root / 'versions.json')['versions']
        self.assertEqual(versions[0]['score'], 1.0)
        self.assertEqual(len(versions), 2, self.transcript(root, 'main') + self.transcript(root, 'w00'))
        self.assertEqual(versions[1]['score'], 5.0)
        self.assertEqual(versions[1]['worker'], 'w00')
        self.assertEqual(result['status'], 'passed', result['failed_checks'])
        self.assertEqual(git(project, 'show', f"{summary['branches']['versions']}:value.txt"), '5')


if __name__ == '__main__':
    unittest.main()
