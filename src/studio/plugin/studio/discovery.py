# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import difflib
import hashlib
import json
import os
import re
from pathlib import Path

from studio.common import PLUGIN, SKIP, StudioError, check_cancelled, inside


SCAN_LIMIT = 30000
RETURN_LIMIT = 300
REPLY_LIMIT = 59000
HEADER = re.compile(r'\A\ufeff?---[ \t]*\n(.*?)^---[ \t]*$', re.M | re.S)
FIELD = re.compile(r'^([\w-]+):[ \t]*(.*?)(?=^[\w-]+:|\Z)', re.M | re.S)
STOP = set('a an and are as at be been but by can could do for from had has have how i in is it its '
           'me my of on or our should so that the their them then there these they this to up use '
           'using was we were what when where which who will with would you your'.split())
CJK = r'\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\U00020000-\U000323af'
SCOPE = {'project': 0, 'user': 1, 'plugin': 2}


def terms(text):
    result = set()
    for run in re.findall(fr'[{CJK}]+|(?:(?![{CJK}])[^\W_])+', text.casefold()):
        if len(run) > 1 and re.match(fr'[{CJK}]', run):
            result.update(run[index:index + 2] for index in range(len(run) - 1))
        else:
            result.add(run)
    return result - STOP


def read_skill(path, scope, plugin=None):
    if not path.is_file() or path == PLUGIN / 'skills/build/SKILL.md':
        return None
    if path.parts[-3:] == ('skills', 'build', 'SKILL.md'):
        manifests = (path.parents[2] / f'.{client}-plugin/plugin.json' for client in ('codex', 'claude'))
        if plugin == 'sol-studio' or any(read_json(manifest, []).get('name') == 'sol-studio' for manifest in manifests):
            return None
    with path.open('rb') as stream:
        header = HEADER.match(stream.read(16384).decode('utf-8', 'replace').replace('\r\n', '\n'))
    fields = dict(FIELD.findall(header[1])) if header else {}
    name = fields.get('name', '').strip().strip('\'"') or path.parent.name
    description = fields.get('description', '').splitlines()
    if description and description[0].strip() in ('>', '>-', '>+', '|', '|-', '|+'):
        description = description[1:]
    return {'name': name, 'description': ' '.join(' '.join(description).split()).strip('\'"'),
            'path': str(path), 'scope': scope}


def wire_size(value):
    return len(json.dumps(json.dumps(value, ensure_ascii=False))) - 2


def clip(value, limit):
    return value if len(value) <= limit else value[:limit - 1] + '…'


def display(skill):
    return {**skill, 'description': clip(skill['description'], 210)}


def bounded_reply(root, candidates, collisions, shadowed, notes, found, limited, automatic, order):
    reply = {'skills': [], 'workspace': str(root), 'collisions': {}, 'shadowed': {}, 'ranking_notices': notes,
             'total_found': len(found), 'omitted': len(candidates), 'scan_incomplete': bool(limited),
             'scan_notices': [], 'scan_notice_count': len(limited), 'omitted_collision_groups': len(collisions),
             'omitted_shadowed_groups': len(shadowed), 'omitted_scan_notices': len(limited)}
    budget = REPLY_LIMIT - wire_size(reply) - 512
    for skill in candidates:
        shown = display(skill)
        cost = wire_size(shown) + 2
        if cost <= budget:
            budget -= cost
            reply['skills'].append(shown)
            reply['omitted'] -= 1
    if automatic:
        reply['skills'].sort(key=lambda skill: order[skill['path']])
    for key, groups in (('collisions', collisions), ('shadowed', shadowed)):
        for name, entries in groups.items():
            cost = wire_size({name: entries}) + 2
            if cost <= budget:
                budget -= cost
                reply[key][name] = entries
                reply[f'omitted_{"collision" if key == "collisions" else key}_groups'] -= 1
    for notice in limited[:12]:
        cost = wire_size(notice) + 2
        if cost <= budget:
            budget -= cost
            reply['scan_notices'].append(notice)
            reply['omitted_scan_notices'] -= 1
    return reply


def read_json(path, notices):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        notices.append(f'{path}: {error}')
        return {}


def version_key(path):
    name = path.name
    match = re.fullmatch(r'v?(\d+(?:\.\d+){0,2})(?:-([\w.-]+))?(?:\+[\w.-]+)?', name)
    if not match:
        return ((), False, (), path.stat().st_mtime_ns, name)
    numbers = tuple(map(int, match[1].split('.')))
    pre = tuple((0, int(part)) if part.isdigit() else (1, part) for part in (match[2] or '').split('.'))
    return (numbers + (0,) * (3 - len(numbers)), match[2] is None, pre, path.stat().st_mtime_ns, name)


def plugin_locations(config, client, root, notices, cancel):
    cache = config / 'plugins/cache'
    registry = read_json(config / 'plugins/installed_plugins.json', notices).get('plugins', {})
    for plugin in sorted(cache.glob('*/*')):
        check_cancelled(cancel)
        if not plugin.is_dir():
            continue
        try:
            versions = [path for path in plugin.iterdir() if path.is_dir()]
            installed = registry.get(f'{plugin.name}@{plugin.parent.name}', []) if isinstance(registry, dict) else []
            if installed:
                paths = set()
                for entry in installed:
                    if not isinstance(entry, dict) or not isinstance(entry.get('installPath'), str):
                        continue
                    project = entry.get('projectPath')
                    if not project or root.is_relative_to(Path(project).resolve()):
                        paths.add(Path(entry['installPath']).resolve())
                versions = [path for path in versions if path.resolve() in paths]
            if not versions:
                continue
            version = max(versions, key=version_key).resolve()
            if version == PLUGIN or not version.is_relative_to(plugin.resolve()):
                continue
            manifest = read_json(version / f'.{client}-plugin/plugin.json', notices)
            name = manifest.get('name') or plugin.name
            if not isinstance(name, str):
                continue
            declared = manifest.get('skills', [])
            declared = [declared] if isinstance(declared, str) else declared
            for path in ['skills', *(declared if isinstance(declared, list) else [])]:
                if isinstance(path, str):
                    yield inside(version, path), f'plugin:{client}', version, name
        except (OSError, RuntimeError, StudioError, ValueError) as error:
            notices.append(str(error))


def discover(root, query='', names=None, client=None, cancel=None):
    home = Path.home()
    claude = Path(os.environ.get('CLAUDE_CONFIG_DIR') or home / '.claude')
    codex = Path(os.environ.get('CODEX_HOME') or home / '.codex')
    cache_roots = {(config / 'plugins/cache').resolve() for config in (claude, codex)}
    repo = next((path for path in (root, *root.parents) if (path / '.git').exists()), root)
    locations = [(root / folder, 'project', root, None) for folder in ('.claude/skills', '.codex/skills')]
    for parent in (root, *root.parents):
        locations.append((parent / '.agents/skills', 'project', parent, None))
        if parent == repo:
            break
    locations.append((root, 'project', root, None))
    locations.extend((path / 'skills', f'user:{client}', None, None) for path, client in
                     ((claude, 'claude'), (home / '.agents', 'agents'), (codex, 'codex')))
    found = {}
    owners = {}
    aliases = {}
    limited = []
    for config, owner in ((claude, 'claude'), (codex, 'codex')):
        locations.extend(plugin_locations(config, owner, root, limited, cancel))

    def record(path, scope, boundary, plugin):
        try:
            path = inside(boundary, path) if boundary else path.resolve()
            if path not in found:
                skill = read_skill(path, scope, plugin)
                if skill:
                    found[path] = skill
                    owners[skill['path']] = (scope.partition(':')[2] or next(
                        (folder[1:] for folder in ('.claude', '.codex', '.agents') if folder in path.parts), ''))
            if plugin and path in found and found[path]['scope'].startswith('plugin:'):
                alias = f'{plugin}:{found[path]["name"].split(":")[-1]}'
                aliases.setdefault(alias, {})[path] = found[path]
        except (OSError, RuntimeError, StudioError) as error:
            limited.append(str(error))

    for location, scope, boundary, plugin in locations:
        try:
            anchor = inside(boundary, location) if boundary else location.resolve()
        except (OSError, RuntimeError, StudioError) as error:
            limited.append(str(error))
            continue
        if anchor.name == 'SKILL.md':
            record(anchor, scope, boundary, plugin)
        entries = 0
        visited = {anchor}
        if not anchor.is_dir():
            continue
        for directory, dirs, files in os.walk(anchor, followlinks=boundary is None,
                                               onerror=lambda err: limited.append(str(err))):
            check_cancelled(cancel)
            entries += len(dirs) + len(files)
            if entries > SCAN_LIMIT:
                limited.append(f'{anchor}: directory entry budget reached')
                break
            dirs[:] = sorted(set(dirs) - SKIP)
            if scope == 'project' and 'cache' in dirs and Path(directory).name == 'plugins':
                if Path(directory).parent.name in ('.claude', '.codex') or Path(directory, 'cache') in cache_roots:
                    dirs.remove('cache')
            if boundary is None:
                unique = []
                for name in dirs:
                    try:
                        target = (Path(directory) / name).resolve()
                    except (OSError, RuntimeError) as error:
                        limited.append(str(error))
                        continue
                    if target not in visited:
                        visited.add(target)
                        unique.append(name)
                dirs[:] = unique
            if 'SKILL.md' in files:
                record(Path(directory) / 'SKILL.md', scope, anchor if boundary else None, plugin)

    groups = {}
    for skill in found.values():
        groups.setdefault(skill['name'], []).append(skill)
    def rank(skill):
        return SCOPE[skill['scope'].split(':')[0]]

    digests = {}

    def digest(path):
        if path not in digests:
            try:
                with Path(path).open('rb') as stream:
                    data = stream.read(1024 * 1024 + 1)
                if len(data) > 1024 * 1024:
                    limited.append(f'{path}: skill exceeds the 1 MiB duplicate comparison limit')
                else:
                    digests[path] = hashlib.sha256(data).digest()
            except OSError as error:
                limited.append(str(error))
            digests.setdefault(path, path)
        return digests[path]

    def collapse(skills):
        kept, copies, seen = [], [], set()
        if len(skills) < 2:
            return skills, copies
        for skill in sorted(skills, key=lambda item: (rank(item), owners[item['path']] != client, item['path'])):
            check_cancelled(cancel)
            key = rank(skill), digest(skill['path'])
            (copies if key in seen else kept).append(skill)
            seen.add(key)
        return kept, copies

    winners, shadowed, collisions, candidates = {}, {}, {}, []
    for name, skills in sorted(groups.items()):
        kept, copies = collapse(skills)
        best = rank(kept[0])
        winners[name] = [skill for skill in kept if rank(skill) == best]
        candidates.extend(kept)
        if len(kept) > 1:
            collisions[name] = [skill['path'] for skill in kept]
        hidden = [skill for skill in kept if rank(skill) > best] + copies
        if hidden:
            shadowed[name] = [display(skill) for skill in hidden]
    notes = []
    order_index = {}
    if names is not None:
        selected = {}
        errors = []
        for name in names:
            if name in aliases:
                matches, copies = collapse(list(aliases[name].values()))
                if copies:
                    shadowed[name] = [display(skill) for skill in copies]
            else:
                matches = winners.get(name, [])
            if len(matches) > 1:
                errors.append(f'Ambiguous skill {name!r}; use one exact path: {[skill["path"] for skill in matches]}')
                continue
            if not matches and (name.startswith('.') or '/' in name):
                raw = root / Path(name).expanduser()
                try:
                    candidate = raw if raw.name == 'SKILL.md' else raw / 'SKILL.md'
                    path = candidate.resolve()
                    skill = found.get(path)
                    if not skill:
                        if name.startswith('~/'):
                            skill = read_skill(inside(home.resolve(), candidate), 'user:agents')
                        else:
                            skill = read_skill(inside(root, candidate), 'project')
                    if skill:
                        matches = [skill]
                except (OSError, RuntimeError, StudioError) as error:
                    errors.append(str(error))
                    continue
            if not matches:
                close = difflib.get_close_matches(name, sorted(set(groups) | set(aliases)), n=5, cutoff=.35)
                errors.append(f'Unknown skill {name!r}. Close matches: {", ".join(close) or "none"}')
            else:
                selected[matches[0]['path']] = matches[0]
        if errors:
            if limited:
                errors.append(f'Discovery incomplete ({len(limited)} scan notices).')
            message = '\n'.join(errors)
            if wire_size(message) > REPLY_LIMIT:
                message = clip(message, 8000) + '\nAdditional resolution error details omitted.'
            raise StudioError(message)
        shown = list(selected.values())
    else:
        keywords = terms(query)
        if query.strip() and not any(keywords & terms(skill['description']) for skill in found.values()):
            notes.append('No lexical overlap with skill descriptions. Choose from the descriptions, not the ranking.')

        def order(skill):
            score = 3 * len(keywords & terms(skill['name'])) + len(keywords & terms(skill['description']))
            return -score, rank(skill), skill['name'], skill['path']

        ranked = sorted(candidates, key=order)
        order_index = {skill['path']: index for index, skill in enumerate(ranked)}
        project = [skill for skill in ranked if rank(skill) == 0]
        others = [skill for skill in ranked if rank(skill)]
        shown = project + others[:max(0, RETURN_LIMIT - len(project))]
    reply = bounded_reply(root, shown, collisions, shadowed, notes, found, limited, names is None, order_index)
    reply['duplicate_copies'] = len(found) - len(candidates)
    if names is None:
        reply['omitted'] += len(candidates) - len(shown)
    return reply
