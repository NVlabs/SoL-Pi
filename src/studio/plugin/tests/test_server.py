# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import base64
import json
import os
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.chain import Chain, fingerprint
from studio.common import StudioError


PLUGIN = Path(__file__).resolve().parents[1]
VERSION = '2025-06-18'
ENGINE_NAMES = {'blender', 'web', 'mujoco'}
# Consecutive ideographs exercise single-character and overlapping bigram searches.
CJK_SAMPLE = ''.join(chr(0x4E00 + i) for i in range(4))
BUILD = '''from pathlib import Path
files = sorted(Path('input').rglob('*.txt'))
content = '|'.join(path.read_text() for path in files)
if content == 'broken':
    print('specific failure: broken input')
    raise SystemExit(2)
if content != 'noop':
    temporary = Path('preview.tmp')
    temporary.write_text('content=' + content)
    temporary.replace('preview.txt')
'''
PNG = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABAQMAAAAl21bKAAAAA1BMVEX/'
       '//+nxBvIAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==')


class Client:
    def __init__(self, cwd, env):
        self.proc = subprocess.Popen([sys.executable, '-I', str(PLUGIN / 'mcp_server.py')],
                                     cwd=cwd, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.seq = 0
        self.buffer = bytearray()

    def raw(self, payload):
        self.proc.stdin.write(payload + b'\n')
        self.proc.stdin.flush()

    def send(self, **message):
        self.raw(json.dumps({'jsonrpc': '2.0', **message}).encode())

    def read(self, timeout=6):
        deadline = time.monotonic() + timeout
        while b'\n' not in self.buffer:
            if not select.select([self.proc.stdout], [], [], max(deadline - time.monotonic(), 0))[0]:
                raise AssertionError('no server response')
            data = os.read(self.proc.stdout.fileno(), 65536)
            if not data:
                raise AssertionError(f'unexpected stdout EOF: {self.proc.stderr.read().decode()}')
            self.buffer.extend(data)
        line, _, self.buffer = self.buffer.partition(b'\n')
        message = json.loads(line)
        assert message['jsonrpc'] == '2.0', message
        return message

    def send_request(self, method, **params):
        self.seq += 1
        self.send(id=self.seq, method=method, params=params)
        return self.seq

    def request(self, method, **params):
        ident = self.send_request(method, **params)
        result = self.read()
        assert result['id'] == ident, result
        return result

    def init(self, protocol=VERSION, client_name='unittest', **capabilities):
        reply = self.request('initialize', protocolVersion=protocol, capabilities=capabilities,
                             clientInfo={'name': client_name, 'version': '1'})
        self.send(method='notifications/initialized')
        return reply['result']

    def tool(self, name, **arguments):
        return self.request('tools/call', name=name, arguments=arguments)['result']

    def close(self):
        if not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise
        finally:
            self.proc.stdout.close()
            stderr = self.proc.stderr.read().decode()
            self.proc.stderr.close()
        if self.proc.returncode != 0:
            raise AssertionError(f'non-clean EOF ({self.proc.returncode}): {stderr}')


def output(result):
    return '\n'.join(block['text'] for block in result['content'] if block['type'] == 'text')


@unittest.skipUnless(os.name == 'posix', 'stdio process tests require POSIX')
class StudioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='sol-tests-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'project'
        self.root.mkdir()
        self.home = self.base / 'home'
        self.home.mkdir()
        self.env = {key: val for key, val in os.environ.items() if key in ('PATH', 'LANG', 'LC_ALL')}
        self.env.update(HOME=str(self.home), CODEX_HOME=str(self.base / 'codex'),
                        CLAUDE_CONFIG_DIR=str(self.base / 'claude'), SOL_STUDIO_DATA=str(self.base / 'data'),
                        TMPDIR=str(self.base), STUDIO_BLENDER=str(self.base / 'missing-blender'),
                        STUDIO_NODE=str(self.base / 'missing-node'))

    def client(self, cwd=None, init=True, **kwargs):
        client = Client(cwd or self.root, self.env)
        self.addCleanup(client.close)
        if init:
            client.init(**kwargs)
        return client

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding='utf-8')
        return file

    def seed_build(self):
        self.write('build.py', BUILD)
        return self.write('input/a.txt', 'alpha')

    def start(self, client, **opts):
        return client.tool('chain_start', **{'build': 'build.py', 'watch': ['input/**/*.txt'],
                                            'preview': 'preview.txt', **opts})

    def ok(self, result, *expected):
        message = output(result)
        self.assertFalse(result.get('isError'), message)
        for item in expected:
            self.assertIn(item, message)
        return message

    def error(self, result, *expected):
        message = output(result)
        self.assertTrue(result.get('isError'), message)
        for item in expected:
            self.assertIn(item, message)
        return message

    def test_protocol_and_malformed_input(self):
        client = self.client(init=False)
        client.raw(b'{ this is not json')
        self.assertEqual(client.read()['error']['code'], -32700)
        client.raw(b'{"jsonrpc":"2.0","id":NaN,"method":"ping"}')
        self.assertEqual(client.read()['error']['code'], -32700)
        client.raw(b'[]')
        self.assertEqual(client.read()['error']['code'], -32600)
        self.assertEqual(client.request('tools/list')['error']['code'], -32002)
        negotiation = client.init(protocol='1900-01-01')
        self.assertEqual(negotiation['protocolVersion'], '2025-11-25')
        self.assertEqual(negotiation['serverInfo']['name'], 'sol-studio')
        client.send(method='notifications/unknown')
        self.assertEqual(client.request('ping')['result'], {})
        self.assertEqual(client.request('unknown')['error']['code'], -32601)
        client.send(id='bad-params', method='ping', params=[])
        self.assertEqual(client.read()['error']['code'], -32602)
        tools = client.request('tools/list')['result']['tools']
        self.assertEqual({entry['name'] for entry in tools}, ENGINE_NAMES |
                         {'chain_start', 'look', 'chain_status', 'find_skills'})
        self.assertEqual(client.request('tools/call', name='unknown')['error']['code'], -32602)
        client.raw(b' ' * (1024 * 1024 + 10))
        self.assertEqual(client.read()['error']['code'], -32700)
        self.assertEqual(client.request('ping')['result'], {})

    def test_roots_and_workspace_precedence(self):
        (self.root / 'other').mkdir()
        client = self.client(cwd=PLUGIN, roots={'listChanged': True})
        pending = client.send_request('tools/call', name='find_skills')
        roots = client.read()
        self.assertEqual(roots['method'], 'roots/list')
        client.send(id=roots['id'], result={'roots': [{'uri': self.root.as_uri()}]})
        answer = client.read()
        self.assertEqual(answer['id'], pending)
        self.assertEqual(json.loads(self.ok(answer['result']))['workspace'], str(self.root))
        self.env['CLAUDE_PROJECT_DIR'] = str(self.root / 'other')
        client = self.client(cwd=PLUGIN, roots={})
        self.assertEqual(json.loads(self.ok(client.tool('find_skills')))['workspace'], str(self.root / 'other'))
        self.assertEqual(json.loads(self.ok(client.tool('find_skills', workspace=str(self.root))))['workspace'], str(self.root))

    def test_wrong_cwd(self):
        client = self.client(cwd=PLUGIN)
        self.error(client.tool('find_skills'), 'plugin directory', 'workspace')
        self.ok(client.tool('find_skills', workspace=str(self.root)))

    def test_discovery_both_clients_collision_and_exact_paths(self):
        entries = {
            '.claude/skills/rules/SKILL.md': ('rules', 'Game rules for the battery and bridge'),
            '.codex/skills/path/SKILL.md': ('pathfinding', 'Find a robot route'),
            '.agents/skills/anim/SKILL.md': ('animation', 'Create a robot animation'),
            'any/nested/SKILL.md': ('animation', 'Animate an island robot'),
            'node_modules/ignored/SKILL.md': ('ignored', ''),
            '../claude/skills/one/SKILL.md': ('claude-user', 'skill'),
            '../codex/skills/one/SKILL.md': ('codex-user', 'skill'),
            '../home/.agents/skills/one/SKILL.md': ('agents-user', 'skill'),
            '../claude/plugins/cache/market/ext/1/skills/a/SKILL.md': ('claude-plugin', 'skill'),
            '../codex/plugins/cache/market/ext/1/skills/a/SKILL.md': ('codex-plugin', 'skill'),
            '../codex/plugins/cache/market/ext/1/skills/build/SKILL.md': ('build', 'skill'),
            '.agents/skills/build/SKILL.md': ('build', 'Project builder'),
        }
        for path, (name, desc) in entries.items():
            self.write(path, f'---\nname: {name}\ndescription: >-\n  {desc}\n---\n')
        client = self.client()
        found = json.loads(self.ok(client.tool('find_skills', query='Play the robot animation')))
        self.assertEqual(found['skills'][0]['name'], 'animation')
        scopes = {skill['name']: skill['scope'] for skill in found['skills'] if skill['name'] != 'build'}
        self.assertEqual(scopes, {'rules': 'project', 'pathfinding': 'project', 'animation': 'project',
                                  'claude-user': 'user:claude', 'codex-user': 'user:codex', 'agents-user': 'user:agents',
                                  'claude-plugin': 'plugin:claude', 'codex-plugin': 'plugin:codex'})
        self.assertEqual(len(found['collisions']['build']), 2)
        exact_build = json.loads(self.ok(client.tool('find_skills', names=['build', 'ext:build'])))
        self.assertEqual([entry['scope'] for entry in exact_build['skills']], ['project', 'plugin:codex'])
        self.assertEqual(len(found['collisions']['animation']), 2)
        self.error(client.tool('find_skills', names=['animation']), 'Ambiguous', 'exact path')
        self.error(client.tool('find_skills', names=['pathfindin']), 'Unknown skill', 'Close matches: pathfinding')
        exact = client.tool('find_skills', names=['./any/nested', 'pathfinding'])
        self.assertEqual([entry['name'] for entry in json.loads(self.ok(exact))['skills']], ['animation', 'pathfinding'])

    def test_discovery_matches_overlapping_cjk_bigrams(self):
        self.write('first/SKILL.md', '---\nname: alpha\ndescription: unrelated\n---\n')
        self.write('second/SKILL.md', f'---\nname: motion\ndescription: {CJK_SAMPLE[:3]}\n---\n')
        result = json.loads(self.ok(self.client().tool('find_skills', query=CJK_SAMPLE[1:])))
        self.assertEqual(result['skills'][0]['name'], 'motion')
        self.assertEqual(result['ranking_notices'], [])

    def test_discovery_reports_omitted(self):
        for index in range(303):
            self.write(f'../codex/skills/{index}/SKILL.md', f'---\nname: n{index}\ndescription: The bridge\n---\n')
        self.write('local/SKILL.md', '---\nname: local\ndescription: ' + 'The canvas ' * 50 + '\n---\n')
        client = self.client()
        found = json.loads(self.ok(client.tool('find_skills', query='bridge')))
        self.assertLessEqual(len(found['skills']), 300)
        self.assertGreaterEqual(found['omitted'], 4)
        self.assertEqual(len(found['skills']) + found['omitted'], found['total_found'])
        self.assertEqual(found['total_found'], 304)
        local = next(skill for skill in found['skills'] if skill['name'] == 'local')
        self.assertLessEqual(len(local['description']), 220)
        self.assertTrue(local['description'].endswith('…'))
        for query in ('the and with', 'unmatched', CJK_SAMPLE[0], CJK_SAMPLE):
            found = json.loads(self.ok(client.tool('find_skills', query=query)))
            self.assertIn('No lexical overlap', found['ranking_notices'][0])
        for index in range(300):
            self.write(f'local/{index}/SKILL.md', f'---\nname: local{index}\n---\n')
        found = json.loads(self.ok(client.tool('find_skills', query='bridge')))
        self.assertLessEqual(len(found['skills']), 301)
        self.assertGreaterEqual(found['omitted'], 303)
        self.assertEqual(len(found['skills']) + found['omitted'], 604)
        self.assertTrue(all(skill['scope'] == 'project' for skill in found['skills']))

    def test_discovery_crlf_full_description_and_single_han(self):
        long_desc = 'padding ' * 42 + CJK_SAMPLE[0]
        self.write('odd-folder/SKILL.md',
                   f'---\r\nname: real-name\r\ndescription: >-\r\n  {long_desc}\r\n---\r\n')
        self.write('other/SKILL.md', '---\nname: abc\ndescription: unrelated\n---\n')
        result = json.loads(self.ok(self.client().tool('find_skills', query=CJK_SAMPLE[0])))
        first = result['skills'][0]
        self.assertEqual(first['name'], 'real-name')
        self.assertTrue(first['description'].endswith('…'))
        self.assertNotIn(CJK_SAMPLE[0], first['description'])
        self.assertEqual(result['ranking_notices'], [])

    def test_identical_client_copies_preferred_and_shadowed(self):
        copies = {client: self.write(f'../{client}/plugins/cache/market/ext/1/skills/same/SKILL.md',
                                    '---\nname: same\ndescription: common\n---\nBody\n')
                  for client in ('claude', 'codex')}
        for client_name, other in (('codex', 'claude'), ('claude', 'codex')):
            client = self.client(client_name=client_name)
            for name in ('same', 'ext:same'):
                result = json.loads(self.ok(client.tool('find_skills', names=[name])))
                self.assertEqual(result['skills'][0]['path'], str(copies[client_name].resolve()))
                self.assertEqual(result['shadowed'][name][0]['path'], str(copies[other].resolve()))
                self.assertNotIn('same', result['collisions'])
            found = json.loads(self.ok(client.tool('find_skills')))
            self.assertEqual(len(found['skills']), 1)
            self.assertEqual(found['duplicate_copies'], 1)
        copies['codex'].write_text(copies['codex'].read_text() + 'different body')
        self.error(client.tool('find_skills', names=['same']), 'Ambiguous')

    def test_discovery_byte_budget_includes_metadata(self):
        for index in range(90):
            desc = '—' * 260
            for suffix in ('a', 'b'):
                self.write(f'{index}/{suffix}/SKILL.md', f'---\nname: n{index}\ndescription: {desc}\n---\n{suffix}')
        result = self.client().tool('find_skills')
        self.assertLess(len(json.dumps(result).encode()), 60000)
        found = json.loads(self.ok(result))
        self.assertGreater(found['omitted'], 0)
        self.assertGreater(found['omitted_collision_groups'], 0)
        self.assertEqual(len(found['skills']) + found['omitted'], 180)

    def test_plugin_cache_exposure_versions_and_scope_precedence(self):
        shutil.copytree(PLUGIN / 'examples/island', self.root, dirs_exist_ok=True)
        self.env['CODEX_HOME'] = str(self.root / '.codex')
        cache = '.codex/plugins/cache/market/'
        shutil.copytree(PLUGIN, self.root / cache / 'sol-studio/0.1.0',
                        ignore=shutil.ignore_patterns('.git', '__pycache__'))
        self.write(cache + 'sol-studio/0.1.0/skills/self/SKILL.md', '---\nname: self\n---\n')
        self.write(cache + 'ext/2/skills/old/SKILL.md', '---\nname: old\n---\n')
        self.write(cache + 'ext/10/skills/game/SKILL.md', '---\nname: game-rules\n---\n')
        self.write(cache + 'ext/10/examples/unexposed/SKILL.md', '---\nname: unexposed\n---\n')
        self.write(cache + 'ext/10/custom/SKILL.md', '---\nname: custom\n---\n')
        self.write(cache + 'ext/10/.codex-plugin/plugin.json', '{"name":"ext","skills":"./custom/SKILL.md"}')
        self.write('../home/.agents/skills/game/SKILL.md', '---\nname: game-rules\n---\n')
        claude_cache = '../claude/plugins/cache/market/vendor/'
        installed = self.write(claude_cache + '2/skills/current/SKILL.md', '---\nname: installed\n---\n')
        self.write(claude_cache + '10/skills/stale/SKILL.md', '---\nname: stale\n---\n')
        self.write('../claude/plugins/installed_plugins.json', json.dumps(
            {'plugins': {'vendor@market': [{'installPath': str(installed.resolve().parents[2])}]}}))
        client = self.client()
        found = json.loads(self.ok(client.tool('find_skills', names=['game-rules', 'ext:game-rules', 'ext:custom'])))
        self.assertEqual([entry['scope'] for entry in found['skills']], ['project', 'plugin:codex', 'plugin:codex'])
        self.assertEqual([entry['scope'] for entry in found['shadowed']['game-rules']], ['user:agents', 'plugin:codex'])
        (self.root / '.agents/skills/game-rules/SKILL.md').unlink()
        found = json.loads(self.ok(client.tool('find_skills', names=['game-rules', '~/.agents/skills/game'])))
        self.assertEqual([entry['scope'] for entry in found['skills']], ['user:agents'])
        direct = self.write('../home/other/skill/SKILL.md', '---\nname: direct\n---\n')
        found = json.loads(self.ok(client.tool('find_skills', names=['~/other/skill'])))
        self.assertEqual(found['skills'][0]['path'], str(direct.resolve()))
        found = json.loads(self.ok(client.tool('find_skills')))
        self.assertEqual({entry['name'] for entry in found['skills']},
                         {'animation', 'pathfinding', 'game-rules', 'custom', 'installed', 'self'})
        self.error(client.tool('find_skills', names=[cache + 'sol-studio/0.1.0/skills/build/SKILL.md']),
                   'Unknown skill')

    def test_user_symlinks_and_repo_ancestor_skills(self):
        dotfiles = self.write('../dotfiles/example/SKILL.md', '---\nname: linked\n---\n').parent
        skills = self.home / '.agents/skills'
        skills.mkdir(parents=True)
        (skills / 'linked').symlink_to(dotfiles, target_is_directory=True)
        (dotfiles / 'loop').symlink_to(skills, target_is_directory=True)
        (self.root / '.git').write_text('gitdir: somewhere\n')
        self.write('.agents/skills/root/SKILL.md', '---\nname: root\n---\n')
        self.write('deep/.agents/skills/parent/SKILL.md', '---\nname: parent\n---\n')
        self.write('../.agents/skills/outside/SKILL.md', '---\nname: outside\n---\n')
        subdir = self.root / 'deep/workspace'
        subdir.mkdir()
        found = json.loads(self.ok(self.client(subdir).tool('find_skills', names=['root', 'parent', 'linked'])))
        self.assertEqual([entry['scope'] for entry in found['skills']], ['project', 'project', 'user:agents'])
        found = json.loads(self.ok(self.client(subdir).tool('find_skills')))
        self.assertEqual({entry['name'] for entry in found['skills']}, {'root', 'parent', 'linked'})

    def test_rebuild_on_edit_add_delete_and_force(self):
        source = self.seed_build()
        client = self.client()
        self.ok(self.start(client), 'Rebuilt: yes', 'content=alpha')
        self.ok(client.tool('look'), 'Rebuilt: no')
        stamp = source.stat()
        source.write_text('other')
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.ok(client.tool('look'), 'Rebuilt: yes', 'content=other')
        added = self.write('input/new/b.txt', 'beta')
        self.ok(client.tool('look'), 'Rebuilt: yes', 'content=other|beta')
        added.unlink()
        self.ok(client.tool('look'), 'Rebuilt: yes', 'content=other')
        self.ok(client.tool('look', force=True), 'Rebuilt: yes')
        status = json.loads(self.ok(client.tool('chain_status')))
        self.assertEqual(status['state'], 'ready')
        self.assertTrue(Path(status['log']).is_file())

    def test_stale_failure_unrefreshed_and_recovery(self):
        source = self.seed_build()
        client = self.client()
        self.ok(self.start(client), 'content=alpha')
        source.write_text('broken')
        failure = self.error(client.tool('look'), 'STALE', 'specific failure', 'status 2')
        self.assertNotIn('content=alpha', failure)
        source.write_text('noop')
        failure = self.error(client.tool('look'), 'STALE', 'did not produce or refresh', 'preview.txt')
        self.assertNotIn('content=alpha', failure)
        self.assertEqual(json.loads(self.ok(client.tool('chain_status')))['state'], 'STALE')
        source.write_text('new')
        self.ok(client.tool('look'), 'Rebuilt: yes', 'content=new')
        (self.root / 'preview.txt').write_text('spurious edit')
        self.ok(client.tool('look'), 'Rebuilt: yes', 'content=new')

    def test_identical_in_place_rewrites_and_skipped_preview_times(self):
        self.write('build.py', '''import os
from pathlib import Path
mode = Path('mode').read_text()
for name in ('preview.txt', 'other.txt'):
    path = Path(name)
    second = int(Path('stamp').read_text())
    if path.exists() and mode == 'both':
        assert path.stat().st_mtime <= second - 2, path.stat().st_mtime
    if name == 'other.txt' and mode != 'both':
        continue
    path.write_text('identical bytes')
    os.utime(path, (second, second))
if mode == 'fail':
    raise SystemExit(3)
''')
        mode = self.write('mode', 'both')
        self.write('stamp', str(int(time.time())))
        client = self.client()
        self.ok(self.start(client, preview=['preview.txt', 'other.txt']), 'identical bytes')
        other = self.root / 'other.txt'
        inode = other.stat().st_ino
        for _ in range(5):
            self.ok(client.tool('look', force=True), 'Rebuilt: yes', 'identical bytes')
            self.assertEqual(other.stat().st_ino, inode)
        for value, error in (('skip', 'did not produce or refresh: other.txt'), ('fail', 'status 3')):
            mode.write_text(value)
            original = other.stat()
            self.error(client.tool('look', force=True), 'STALE', error)
            final = other.stat()
            self.assertEqual((final.st_atime_ns, final.st_mtime_ns, final.st_ino),
                             (original.st_atime_ns, original.st_mtime_ns, original.st_ino))

    def test_backdating_permission_denied_uses_only_observable_refresh(self):
        self.write('build.py', "from pathlib import Path\nPath('preview.txt').write_text('fresh')\n")
        path = self.write('preview.txt', 'old')
        chain = Chain(self.root, 'build.py', [], 'preview.txt')
        with patch('studio.chain.os.utime', side_effect=PermissionError) as utime:
            chain.look()
            utime.assert_called_once()
            self.assertEqual(path.read_text(), 'fresh')

            def coarse_fingerprint(path, missing=False):
                value = fingerprint(path, missing=missing)
                if path.name == 'preview.txt':
                    return (*value[:2], 0, 0, value[-1])
                return value

            with patch('studio.chain.fingerprint', side_effect=coarse_fingerprint):
                with self.assertRaisesRegex(StudioError, 'STALE.*did not produce or refresh'):
                    chain.look(force=True)

    def test_prebuild_failure_does_not_report_previous_log(self):
        self.seed_build()
        self.write('build.py', BUILD + "\nprint('previous build output')\n")
        client = self.client()
        self.ok(self.start(client))
        (self.root / 'build.py').unlink()
        response = self.error(client.tool('look'), 'STALE', 'Missing build script')
        self.assertNotIn('previous build output', response)
        self.assertNotIn('Log:', response)
        self.assertIsNone(json.loads(self.ok(client.tool('chain_status')))['log'])

    def test_saved_chain_is_passive_and_workspace_specific(self):
        data = tempfile.TemporaryDirectory(prefix='sol-data-', dir='/tmp')
        self.addCleanup(data.cleanup)
        self.env['SOL_STUDIO_DATA'] = data.name
        self.write('build.py', "from pathlib import Path\nPath('preview.txt').write_text('ran')\n")
        client = self.client()
        self.ok(self.start(client, build='./build.py', preview='./preview.txt', timeout_s=5))
        client.proc.stdin.close()
        self.assertEqual(client.proc.wait(timeout=5), 0)
        (self.root / 'preview.txt').unlink()
        restarted = self.client()
        saved = json.loads(self.ok(restarted.tool('look'), 'Relinking runs the build'))
        self.assertEqual(saved, json.loads(self.ok(restarted.tool('chain_status'))))
        self.assertFalse(saved['active'])
        self.assertTrue(saved['build_unchanged'])
        self.assertTrue(saved['inputs_unchanged'])
        self.assertEqual(saved['changed_inputs'], [])
        self.assertEqual(saved['chain_start'], {'workspace': str(self.root), 'build': 'build.py',
                                                 'watch': ['input/**/*.txt'], 'preview': ['preview.txt'], 'timeout_s': 5})
        self.assertFalse((self.root / 'preview.txt').exists())
        other = self.base / 'other'
        other.mkdir()
        self.assertNotIn('chain_start', json.loads(self.ok(self.client(cwd=other).tool('chain_status'))))
        plugin_client = self.client(cwd=PLUGIN)
        self.assertEqual(saved, json.loads(self.ok(plugin_client.tool('look', workspace=str(self.root)))))
        self.ok(restarted.tool('chain_start', **saved['chain_start']), 'ran')
        self.write('build.py', 'raise SystemExit(1)')
        changed = json.loads(self.ok(self.client().tool('chain_status'), 'changed'))
        self.assertFalse(changed['build_unchanged'])
        self.assertEqual(changed['build_sha256'], saved['build_sha256'])

    def test_saved_chain_reports_changed_input_names_and_bounds_them(self):
        edited = self.seed_build()
        removed = self.write('input/b.txt', 'old')
        self.ok(self.start(self.client()))
        restarted = self.client()
        edited.write_text('new')
        removed.unlink()
        self.write('input/c.txt', 'added')
        status = json.loads(self.ok(restarted.tool('chain_status')))
        self.assertTrue(status['build_unchanged'])
        self.assertFalse(status['inputs_unchanged'])
        self.assertEqual(status['changed_inputs'], ['input/a.txt', 'input/b.txt', 'input/c.txt'])
        for index in range(12):
            self.write(f'input/d{index}.txt', 'added')
        status = json.loads(self.ok(restarted.tool('chain_status')))
        self.assertEqual(len(status['changed_inputs']), 12)
        self.assertEqual(status['omitted_changed_inputs'], 3)

    def test_chain_status_uses_explicit_workspace_even_with_active_chain(self):
        self.seed_build()
        client = self.client()
        self.ok(self.start(client))
        other = self.base / 'other'
        shutil.copytree(self.root, other, ignore=shutil.ignore_patterns('.studio'))
        self.ok(self.start(self.client(cwd=other)))
        status = json.loads(self.ok(client.tool('chain_status', workspace=str(other))))
        self.assertFalse(status['active'])
        self.assertEqual(status['chain_start']['workspace'], str(other))
        status = json.loads(self.ok(client.tool('chain_status', workspace=str(self.root))))
        self.assertTrue(status['active'])
        self.assertEqual(status['workspace'], str(self.root))

    def test_saved_chain_allows_default_data_directory_under_home_git(self):
        self.seed_build()
        (self.home / '.git').mkdir()
        (self.home / '.git/HEAD').write_text('ref: refs/heads/dotfiles\n')
        del self.env['SOL_STUDIO_DATA']
        self.ok(self.start(self.client()))
        self.assertTrue(list(self.home.glob('.local/share/sol-studio/chains/*.json')))
        self.assertTrue(json.loads(self.ok(self.client().tool('chain_status')))['inputs_unchanged'])

    def test_saved_chain_refuses_data_directory_inside_workspace(self):
        self.seed_build()
        data = self.root / 'data'
        self.env['SOL_STUDIO_DATA'] = str(data)
        self.ok(self.start(self.client()), 'could not save chain settings')
        self.assertFalse(data.exists())

    def test_failed_chain_start_unlinks_previous_chain(self):
        self.seed_build()
        client = self.client()
        for build, error in (('missing.py', 'must exist'), ('bad.py', 'status 1')):
            self.ok(self.start(client), 'content=alpha')
            self.write('bad.py', 'raise SystemExit(1)')
            self.error(self.start(client, build=build), error)
            response = self.ok(client.tool('look'), 'No active chain')
            self.assertNotIn('content=alpha', response)
            self.assertFalse(json.loads(response)['active'])

    def test_view_normalizes_paths_and_rejects_escape(self):
        self.seed_build()
        client = self.client()
        self.ok(self.start(client, preview=str(self.root / 'preview.txt')))
        for view in ('./preview.txt', str(self.root / 'preview.txt')):
            self.ok(client.tool('look', view=view), 'content=alpha')
        self.error(client.tool('look', view='../preview.txt'), 'escapes workspace')

    def test_pipelined_look_calls_share_a_single_rebuild(self):
        source = self.seed_build()
        client = self.client()
        self.ok(self.start(client), 'content=alpha')
        source.write_text('pipelined')
        first = client.send_request('tools/call', name='look')
        second = client.send_request('tools/call', name='look')
        for ident, rebuilt in ((first, 'yes'), (second, 'no')):
            reply = client.read()
            self.assertEqual(reply['id'], ident)
            self.ok(reply['result'], f'Rebuilt: {rebuilt}', 'content=pipelined')

    @unittest.skipUnless(shutil.which('git'), 'git not installed')
    def test_logs_are_ignored_without_changing_gitignore(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.root, env=self.env, check=True)
        ignore = self.write('.gitignore', 'my-own-rule\n')
        self.seed_build()
        client = self.client()
        self.ok(self.start(client))
        log = json.loads(self.ok(client.tool('chain_status')))['log']
        self.assertEqual(ignore.read_text(), 'my-own-rule\n')
        subprocess.run(['git', 'check-ignore', '--quiet', log], cwd=self.root, env=self.env, check=True)

    @unittest.skipUnless(shutil.which('git'), 'git not installed')
    def test_unwatched_changes_reported_but_git_ignored_files_are_not(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.root, env=self.env, check=True)
        self.write('.gitignore', 'ignored/\n')
        extra = self.write('settings.json', 'initial')
        self.write('build.py', 'from pathlib import Path\nPath("preview.txt").write_text(Path("settings.json").read_text())')
        client = self.client()
        self.ok(self.start(client, watch=[]), 'Rebuilt: yes', 'initial')
        extra.write_text('changed settings')
        self.write('ignored/hidden.txt', 'ignore this')
        notice = self.ok(client.tool('look'), 'Rebuilt: no', 'Unwatched files changed', 'settings.json', 'force=true')
        self.assertNotIn('hidden.txt', notice)
        self.ok(client.tool('look', force=True), 'Rebuilt: yes', 'changed')

    def test_symlink_prefix_globs_log_recreation_and_watched_outputs(self):
        self.seed_build()
        alias = self.base / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        (self.root / 'input/link').symlink_to(self.home, target_is_directory=True)
        client = self.client()
        self.ok(self.start(client, build=str(alias / 'build.py'), watch=[str(alias / 'input/**/*.txt')],
                           preview=str(alias / 'preview.txt')), 'Rebuilt: yes', 'skipped symlink', 'input/link')
        status = json.loads(self.ok(client.tool('chain_status')))
        self.assertEqual(status['timeout_s'], 45)
        self.assertTrue((self.root / '.studio/sol-lock/build.lock').is_file())
        shutil.rmtree(self.root / '.studio')
        self.ok(client.tool('look', force=True), 'Rebuilt: yes')
        self.assertTrue(Path(json.loads(self.ok(client.tool('chain_status')))['log']).is_file())
        self.write('build.py', BUILD + '\nPath("input/generated.txt").write_text(content)\n')
        self.error(client.tool('look'), 'STALE', 'input/generated.txt', 'narrow watch', 'retrying alone will not fix')

    def wait_for_file(self, path):
        deadline = time.monotonic() + 5
        while not path.exists():
            self.assertLess(time.monotonic(), deadline, str(path))
            time.sleep(.025)

    def test_ping_cancellation_and_shutdown_kill_the_build_group(self):
        self.write('build.py', '''from pathlib import Path
import subprocess, sys, time
subprocess.Popen([sys.executable, '-c', "import time; time.sleep(1); open('child-won', 'w').close()"])
Path('running').touch()
time.sleep(30)
''')
        for action in ('cancel', signal.SIGTERM, signal.SIGHUP, 'eof'):
            with self.subTest(action=action):
                marker = self.root / 'running'
                if marker.exists():
                    marker.unlink()
                client = self.client()
                ident = client.send_request('tools/call', name='chain_start',
                                            arguments={'build': 'build.py', 'watch': [], 'preview': 'preview.txt'})
                self.wait_for_file(marker)
                self.assertEqual(client.request('ping')['result'], {})
                status = json.loads(self.ok(client.tool('chain_status')))
                self.assertEqual((status['active'], status['state']), (True, 'building'))
                if action == 'cancel':
                    client.send(method='notifications/cancelled', params={'requestId': ident, 'reason': 'test'})
                    self.ok(client.tool('look'), 'No active chain')
                else:
                    if action == 'eof':
                        client.proc.stdin.close()
                    else:
                        client.proc.send_signal(action)
                    self.assertEqual(client.proc.wait(timeout=3), 0)
        time.sleep(1.1)
        self.assertFalse((self.root / 'child-won').exists())

    def test_engine_workspace_python_override_and_responsiveness(self):
        client = self.client(PLUGIN)
        self.error(client.tool('mujoco'), 'Call find_skills(workspace=')
        self.ok(client.tool('find_skills', workspace=str(self.root)))
        old = self.write('old-python', '#!/bin/sh\nexit 1\n')
        old.chmod(0o755)
        self.env['SOL_STUDIO_ENGINE_PYTHON'] = str(old)
        self.error(self.client().tool('mujoco'), 'Python >= 3.10', 'SOL_STUDIO_ENGINE_PYTHON')
        slow = self.write('engine-python', f'#!{sys.executable}\n' + '''import json, sys, time
from pathlib import Path
if '-u' not in sys.argv:
    sys.exit(0)
for line in sys.stdin:
    message = json.loads(line)
    if message['method'] == 'initialize':
        print(json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': {}}), flush=True)
    if message['method'] == 'tools/call':
        Path.home().joinpath('engine-running').touch()
        time.sleep(30)
''')
        slow.chmod(0o755)
        self.env['SOL_STUDIO_ENGINE_PYTHON'] = str(slow)
        client = self.client()
        ident = client.send_request('tools/call', name='mujoco')
        self.wait_for_file(self.home / 'engine-running')
        self.assertEqual(client.request('ping')['result'], {})
        client.send(method='notifications/cancelled', params={'requestId': ident})
        self.assertFalse(json.loads(self.ok(client.tool('chain_status')))['active'])

    def test_path_escape_and_symlink_escape(self):
        self.seed_build()
        outside = self.write('../outside.txt', 'private')
        self.write('../outside.py', 'raise Exception("unsafe")')
        (self.root / 'escape.py').symlink_to(self.base / 'outside.py')
        (self.root / 'preview.txt').symlink_to(outside)
        client = self.client()
        self.error(self.start(client, build='../outside.py'), 'escapes workspace')
        self.error(self.start(client, build='escape.py'), 'escapes workspace')
        self.error(self.start(client), 'escapes workspace')
        (self.root / 'preview.txt').unlink()
        (self.root / 'input/escape.txt').symlink_to(outside)
        self.error(self.start(client), 'STALE', 'escapes workspace')
        self.error(client.tool('blender', file='escape.py'), 'escapes workspace')
        self.assertEqual(outside.read_text(), 'private')

    def test_timeout_kills_child_with_exited_parent_or_running_parent(self):
        for command in ('time.sleep(30)', ''):
            self.write('build.py', '''import subprocess, sys, time
subprocess.Popen([sys.executable, '-c', "import time; time.sleep(0.85); open('child-won', 'w').close()"])
print('child started', flush=True)
''' + command)
            client = self.client()
            result = self.start(client, timeout_s=.4)
            self.error(result, 'STALE', 'killed the process group' if command else 'did not produce or refresh')
        time.sleep(1)
        self.assertFalse((self.root / 'child-won').exists())

    def test_no_startup_execution_no_deps_and_lazy_engine_error(self):
        self.write('.studio/chain.json', json.dumps({'build': 'build.py'}))
        self.write('build.py', 'open("ran", "w").close()')
        client = self.client()
        self.assertFalse(json.loads(self.ok(client.tool('chain_status')))['active'])
        self.ok(client.tool('look'), 'No active chain')
        if sys.version_info >= (3, 10):
            self.error(client.tool('blender'), 'Install Blender 4.5', 'STUDIO_BLENDER')
            self.error(client.tool('web', path='index.html'), 'Install Node.js')
        else:
            self.error(client.tool('blender'), 'Python >= 3.10', 'SOL_STUDIO_ENGINE_PYTHON')
        self.assertFalse((self.root / 'ran').exists())
        self.assertFalse(Path(self.env['SOL_STUDIO_DATA']).exists())
        self.assertEqual([path.name for path in (self.root / '.studio').iterdir()], ['chain.json'])

    def test_multiple_images_and_text_limits(self):
        self.write('build.py', f'''import base64
from pathlib import Path
Path('one.png').write_bytes(base64.b64decode({PNG!r}))
Path('two.png').write_bytes(base64.b64decode({PNG!r}))
Path('big.png').write_bytes(b'x' * (3 * 1024 * 1024))
Path('long.json').write_text('x' * 17000)
''')
        client = self.client()
        result = self.start(client, preview=['one.png', 'two.png', 'big.png', 'long.json'])
        self.ok(result, 'Rebuilt: yes', 'image too large', '[preview truncated]')
        pictures = [block for block in result['content'] if block['type'] == 'image']
        self.assertEqual([base64.b64decode(pic['data']) for pic in pictures], [base64.b64decode(PNG)] * 2)
        self.ok(client.tool('look', view='long.json'), 'Rebuilt: no')
        self.error(client.tool('look', view='../secret'), 'escapes workspace')

    def test_html_no_browser_falls_back_to_visible_text(self):
        self.env['PATH'] = str(self.base)
        if Path('/Applications/Google Chrome.app').exists() or Path('/Applications/Chromium.app').exists() or \
                Path('/Applications/Microsoft Edge.app').exists():
            self.skipTest('desktop browser available at a built-in absolute path')
        self.write('build.py', 'open("index.html", "w").write("<p>Hello &amp; hi</p><script>internal</script>")')
        result = self.start(self.client(), preview='index.html')
        self.assertNotIn('internal', self.ok(result, 'No installed Chrome', 'Hello & hi'))

    def test_island_stone_changes_route_and_frames(self):
        shutil.copytree(PLUGIN / 'examples/island', self.root, dirs_exist_ok=True)
        client = self.client()
        result = self.start(client, build='reference/build.py', watch=['world.json', 'reference/*.py', 'draw_png.py'],
                            preview=['preview.png', 'preview.txt'])
        png = next(block for block in result['content'] if block['type'] == 'image')
        self.assertGreaterEqual(struct.unpack_from('>I', base64.b64decode(png['data']), 16)[0], 700)
        before = self.ok(result, 'Frame 0: robot at (0, 2)', 'Frame 3: robot at (3, 2)', 'bridge up')
        world = json.loads((self.root / 'world.json').read_text())
        world['stones'].append([3, 2])
        self.write('world.json', json.dumps(world))
        result = client.tool('look')
        after = self.ok(result, 'Rebuilt: yes', '(3, 1)', 'Frame 0: robot at (0, 2)', 'Frame 8: robot at (6, 2)')
        self.assertNotEqual(png, next(block for block in result['content'] if block['type'] == 'image'))
        self.assertNotEqual(before.split('Route: ')[1].splitlines()[0], after.split('Route: ')[1].splitlines()[0])
        self.assertNotIn('Frame 3: robot at (3, 2)', after)
