#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
set -eu

repo=$(CDPATH='' cd -- "$(dirname -- "$0")/../../../.." && pwd -P)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/sol-install.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT HUP INT TERM
mkdir -p "$scratch/home" "$scratch/project" "$scratch/codex" "$scratch/claude"
export HOME="$scratch/home" CLAUDE_CONFIG_DIR="$scratch/claude" CODEX_HOME="$scratch/codex"
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1
export XDG_CONFIG_HOME="$scratch/config" XDG_CACHE_HOME="$scratch/cache" XDG_DATA_HOME="$scratch/data"
export TMPDIR="$scratch"
cd "$scratch/project"
claude plugin validate --strict "$repo/src/studio/plugin/.claude-plugin/plugin.json"
claude plugin validate --strict "$repo/.claude-plugin/marketplace.json"
claude plugin marketplace add "$repo"
claude plugin install sol-studio@sol-studio-marketplace
claude plugin list --json > "$scratch/claude.json"
claude plugin details sol-studio@sol-studio-marketplace > "$scratch/claude-details.txt"
codex plugin marketplace add "$repo"
codex plugin add sol-studio@sol-studio-marketplace
codex plugin list --json -m sol-studio-marketplace > "$scratch/codex.json"
python3 - "$scratch/claude.json" "$scratch/codex.json" <<'PY'
import json
import os
import subprocess
import sys
from pathlib import Path

for filename in sys.argv[1:]:
    with open(filename, encoding='utf-8') as stream:
        result = json.load(stream)
    assert 'sol-studio@sol-studio-marketplace' in json.dumps(result), result
    print(f'{filename.rsplit("/", 1)[-1]} lists sol-studio@sol-studio-marketplace')

details = Path(sys.argv[1]).with_name('claude-details.txt').read_text(encoding='utf-8')
assert 'Skills (1)  build' in details and 'MCP servers (1)  sol-studio' in details, details
cache = Path(os.environ['CODEX_HOME']) / 'plugins/cache/sol-studio-marketplace/sol-studio'
roots = list(cache.glob('*/.codex-plugin/plugin.json'))
assert len(roots) == 1, roots
manifest = json.loads(roots[0].read_text(encoding='utf-8'))
mcp = manifest['mcpServers']['sol-studio']
launch_dir = roots[0].parents[1] / mcp['cwd']
assert mcp['command'] == 'python3' and mcp['args'] == ['-I', './mcp_server.py'], mcp
script = launch_dir / 'mcp_server.py'
assert script.resolve().is_relative_to(cache.resolve()), script
script.chmod(script.stat().st_mode & ~0o111)
messages = [
    {'method': 'initialize', 'id': 1, 'params': {'protocolVersion': '2025-06-18', 'capabilities': {},
                                              'clientInfo': {'name': 'install-test', 'version': '1'}}},
    {'method': 'notifications/initialized'},
    {'method': 'tools/list', 'id': 2},
]
payload = ''.join(json.dumps({'jsonrpc': '2.0', **message}) + '\n' for message in messages)
output = subprocess.run([mcp['command'], *mcp.get('args', [])], cwd=launch_dir, input=payload,
                        text=True, capture_output=True, timeout=10, check=True)
reply = [json.loads(line) for line in output.stdout.splitlines()]
assert 'chain_start' in {tool['name'] for tool in reply[-1]['result']['tools']}, reply
print('Claude inventories build and MCP; Codex cached entry point passes a direct stdio handshake')
PY
