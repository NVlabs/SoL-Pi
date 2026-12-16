# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Regression tests for review findings: importing a project, writing a tree, exporting results, the limits of a
project's swarm.toml, provider redirects, command overrides, cleanup after check commands, and released workers."""
import argparse
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import helpers
from sol_pi_swarm import cli, gateway, scoring, setup
from sol_pi_swarm.config import project_file_config
from sol_pi_swarm.export import export
from sol_pi_swarm.lines import TRUNK, Lines
from sol_pi_swarm.util import write_json

git = helpers.git


def tracked(repo):
    return sorted(git(repo, 'ls-files').splitlines())


class ImportOverlay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / 'run'
        self.root.mkdir()

    def test_staged_removals_and_renames_stay_removed(self):
        project = helpers.git_repo(self.base / 'project', {'a.txt': 'a\n', 'b.txt': 'b\n'})
        git(project, 'rm', '-q', 'a.txt')
        git(project, 'mv', 'b.txt', 'c.txt')
        setup.import_project(project, self.root, 'swarm/x')
        main = self.root / 'main'
        self.assertEqual(tracked(main), ['c.txt'])
        self.assertFalse((main / 'a.txt').exists())
        self.assertFalse((main / 'b.txt').exists())
        self.assertEqual(git(main, 'status', '--porcelain'), '')

    def test_symlink_replaced_by_a_directory_is_not_written_through(self):
        outside = self.base / 'outside'
        outside.mkdir()
        project = self.base / 'project'
        project.mkdir()
        (project / 'link').symlink_to(outside)               # committed as a link to a directory outside the run
        helpers.git_repo(project, {'app.py': 'x = 1\n'})
        (project / 'link').unlink()
        (project / 'link').mkdir()
        (project / 'link' / 'f.txt').write_text('inside\n')
        setup.import_project(project, self.root, 'swarm/x')
        main = self.root / 'main'
        self.assertEqual(os.listdir(outside), [])
        self.assertFalse((main / 'link').is_symlink())
        self.assertEqual((main / 'link' / 'f.txt').read_text(), 'inside\n')

    def test_info_exclude_rules_reach_main_and_trunk(self):
        project = helpers.git_repo(self.base / 'project', {'app.py': 'x = 1\n'})
        (project / '.git' / 'info').mkdir(exist_ok=True)
        (project / '.git' / 'info' / 'exclude').write_text('.env\n')
        (project / '.env').write_text('SECRET=1\n')
        setup.import_project(project, self.root, 'swarm/x', copy_ignored=True)
        main = self.root / 'main'
        self.assertEqual(tracked(main), ['app.py'])
        self.assertIn('.env', (main / '.git' / 'info' / 'exclude').read_text())
        self.assertTrue((self.root / 'worker-template' / '.env').exists())   # still available to the agents
        (self.root / 'control').mkdir()
        Lines(self.root, {'team': {'shared_line_limit': 4}}).ensure_trunk()
        trunk = self.root / 'lines' / TRUNK
        (trunk / '.env').write_text('SECRET=1\n')
        self.assertEqual(git(trunk, 'status', '--porcelain', '--untracked-files=all'), '')


class Materialize(unittest.TestCase):
    def test_export_ignore_files_are_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = helpers.git_repo(Path(tmp) / 'repo', {'.gitattributes': 'tests/** export-ignore\n',
                                                         'tests/test_app.py': 'check\n', 'app.py': 'x = 1\n'})
            tree = git(repo, 'rev-parse', 'HEAD^{tree}')
            target = Path(tmp) / 'out'
            scoring.materialize(repo, tree, target)
            self.assertEqual((target / 'tests' / 'test_app.py').read_text(), 'check\n')
            self.assertTrue((target / 'app.py').exists())


class Export(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.root = helpers.make_run(base, repo=True, trunk=True)
        self.project = helpers.git_repo(base / 'project', {'readme.md': 'project\n'})
        main = self.root / 'main'
        start = git(main, 'rev-parse', 'HEAD')
        (main / 'latin.txt').write_bytes(b'caf\xe9\n')       # not UTF-8
        git(main, 'add', '-A')
        git(main, 'commit', '-q', '-m', 'version 1')
        self.version = git(main, 'rev-parse', 'HEAD')
        write_json(self.root / 'versions.json', {'versions': [
            {'version': 0, 'commit': start, 'elapsed_seconds': 0, 'worker': 'baseline'},
            {'version': 1, 'commit': self.version, 'elapsed_seconds': 60, 'worker': 'main', 'note': 'v1'}]})
        write_json(self.root / 'control' / 'provenance.json', {'project': {'git': True, 'imported_commit': start}})

    def test_branch_patch_bytes_and_a_second_export_reuses_the_branch(self):
        summary = export(self.root)
        self.assertEqual(summary['branches'].get('versions'), 'swarm/test-run')
        self.assertEqual(git(self.project, 'rev-parse', 'refs/heads/swarm/test-run'), self.version)
        self.assertIn(b'caf\xe9', (self.root / 'RESULT.patch').read_bytes())
        self.assertNotIn('directory', summary)
        again = export(self.root)
        self.assertEqual(again['branches'].get('versions'), 'swarm/test-run')
        self.assertEqual(git(self.project, 'branch', '--list', 'swarm/*').split(), ['swarm/test-run'])

    def test_project_without_repository_reports_the_error_and_writes_the_files(self):
        shutil.rmtree(self.project / '.git')
        summary = export(self.root)
        self.assertIn('no longer the root of a git repository', summary['branch_error'])
        self.assertEqual(Path(summary['directory'], 'latin.txt').read_bytes(), b'caf\xe9\n')
        self.assertIn('**Branch with the recorded versions not created:**', (self.root / 'RESULT.md').read_text())


class ProjectFileConfig(unittest.TestCase):
    def check(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            if text is not None:
                Path(tmp, 'swarm.toml').write_text(text)
            return project_file_config(tmp)

    def test_user_only_sections_are_refused(self):
        with self.assertRaisesRegex(ValueError, r'\[providers\]'):
            self.check('[providers.openai]\nbase_url = "https://example.invalid/v1"\n')
        with self.assertRaisesRegex(ValueError, r'\[isolation\]'):
            self.check('[isolation]\nmode = "none"\n')
        with self.assertRaisesRegex(ValueError, r'\[runtime\]'):
            self.check('[runtime.pi]\nexecutable = "/tmp/other"\n')

    def test_other_sections_and_a_missing_file_are_accepted(self):
        self.assertEqual(self.check('[team]\nmax_workers = 3\n'), {'team': {'max_workers': 3}})
        self.assertEqual(self.check(None), {})


class Redirects(unittest.TestCase):
    def setUp(self):
        hits = self.hits = []

        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.headers.get('Authorization'))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{}')
            do_POST = do_GET

            def log_message(self, *args):
                pass

        self.target = self.serve(Target)
        location = f'http://127.0.0.1:{self.target.server_port}/v1/responses'

        class Redirect(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', 0)))
                self.send_response(302)
                self.send_header('Location', location)
                self.send_header('Content-Length', '0')
                self.end_headers()

            def log_message(self, *args):
                pass

        self.redirect = self.serve(Redirect)

    def serve(self, handler):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def post(self, *handlers):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), *handlers)
        request = urllib.request.Request(f'http://127.0.0.1:{self.redirect.server_port}/v1/responses', data=b'{}',
                                         headers={'Authorization': 'Bearer provider-key', 'Content-Type': 'application/json'})
        return opener.open(request, timeout=10)

    def test_the_gateway_handler_does_not_follow_a_redirect(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(gateway.NoRedirect)
        caught.exception.close()
        self.assertEqual(caught.exception.code, 302)
        self.assertEqual(self.hits, [])

    def test_the_default_handler_would_follow_it(self):
        self.post().close()                              # what NoRedirect prevents: a second request elsewhere
        self.assertEqual(len(self.hits), 1)


class Overrides(unittest.TestCase):
    def args(self, **given):
        values = dict(time=None, check=None, max_workers=None, single=False, score_cmd=None, direction=None,
                      no_sol_pi=False, isolation=None, dashboard_port=None)
        return argparse.Namespace(**{**values, **given})

    def test_only_the_given_flags_override(self):
        self.assertEqual(cli.overrides_from(self.args()), {})
        self.assertEqual(cli.overrides_from(self.args(max_workers=5)), {'team': {'max_workers': 5}})
        self.assertEqual(cli.overrides_from(self.args(score_cmd='python3 score.py')),
                         {'evaluation': {'command': 'python3 score.py'}})
        self.assertEqual(cli.overrides_from(self.args(direction='minimize')), {'evaluation': {'direction': 'minimize'}})


class CommandCleanup(unittest.TestCase):
    def test_background_processes_are_killed_when_the_command_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / 'late'
            result = scoring.run_command(f'(sleep 1; echo late > {marker}) > /dev/null 2>&1 & echo started', tmp, 20,
                                         Path(tmp) / 'check.log')
            self.assertEqual((result['returncode'], result['timed_out']), (0, False))
            self.assertIn('started', result['output'])
            time.sleep(2)
            self.assertFalse(marker.exists())

    def test_command_environment_drops_secret_names(self):
        secrets = {'OPENAI_API_KEY': 'k', 'GITHUB_TOKEN': 't', 'DB_PASSWORD': 'p', 'AWS_SECRET_ACCESS_KEY': 's',
                   'GOOGLE_APPLICATION_CREDENTIALS': 'c', 'SWARM_GATEWAY_TOKEN': 'g'}
        with mock.patch.dict(os.environ, {**secrets, 'PLAIN_SETTING': 'kept'}):
            env = scoring.command_env('/tmp/run')
        self.assertEqual(set(secrets) & set(env), set())
        self.assertEqual(env['PLAIN_SETTING'], 'kept')
        self.assertEqual(env['SOL_PI_SWARM_RUN'], '/tmp/run')


class ReleasedWorkerLeavesItsLine(helpers.RunCase):
    REPO = True

    def members(self):
        return {line['name']: line['members'] for line in Lines(self.root, self.config).overview()['lines']}

    def test_release_removes_the_worker_from_its_line(self):
        worker = self.worker()
        Lines(self.root, self.config).place(worker, TRUNK)
        self.assertIn(worker, self.members()[TRUNK])
        self.assertEqual(self.op('release', worker=worker, reason='Retire')['state'], 'released')
        self.assertNotIn(worker, self.members()[TRUNK])


if __name__ == '__main__':
    unittest.main()
