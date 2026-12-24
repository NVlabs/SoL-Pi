# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import hashlib
import json
import os
import tempfile

from studio.chain import Chain, fingerprint
from studio.common import Cancelled, StudioError, data_dir, inside


def link_path(root):
    directory = data_dir()
    links = (directory / 'chains').resolve()
    if directory.is_relative_to(root) or links.is_relative_to(root):
        raise StudioError('The SoL-Studio data directory for saved chains must be outside the workspace.')
    key = hashlib.sha256(os.fsencode(root)).hexdigest()
    return links / (key + '.json')


def save_link(chain):
    path = link_path(chain.root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False)
    try:
        with stream:
            json.dump({'chain_start': chain.arguments(), 'build_sha256': chain.inputs[chain.build],
                       'input_sha256': {name: digest for name, digest in chain.inputs.items() if name != chain.build}},
                      stream)
        os.replace(stream.name, path)
    finally:
        if os.path.exists(stream.name):
            os.unlink(stream.name)


def saved_status(root, cancel=None):
    status = {'active': False, 'message': 'No active chain.'}
    try:
        path = link_path(root)
        if path.is_symlink() or not path.is_file():
            return status
        with path.open(encoding='utf-8') as stream:
            saved = json.loads(stream.read(32 * 1024 * 1024))
        args, digest = saved['chain_start'], saved['build_sha256']
        if args['workspace'] != str(root):
            raise ValueError('saved workspace does not match')
    except (OSError, RuntimeError, StudioError, ValueError, TypeError, KeyError) as error:
        status['message'] += f' Saved settings unavailable: {error}'
        return status
    try:
        current = fingerprint(inside(root, args['build']), missing=True)
        unchanged = current is not None and current[-1] == digest
    except (OSError, RuntimeError, StudioError, ValueError, TypeError, KeyError):
        unchanged = False
    status.update(chain_start=args, build_sha256=digest, build_unchanged=unchanged,
                  inputs_unchanged=False, changed_inputs=[], omitted_changed_inputs=0)
    status['message'] += ' These are the saved chain_start arguments. Relinking runs the build.'
    if not unchanged:
        status['message'] += ' The build script changed, is missing, or could not be verified; ask before relinking.'
    try:
        hashes = saved['input_sha256']
        if not isinstance(hashes, dict):
            raise ValueError('invalid watched input hashes')
        chain = Chain(root, require_build=False, **{key: value for key, value in args.items() if key != 'workspace'})
        current = chain.snapshot(set(), cancel)
        current.pop(chain.build)
        changed = sorted(name for name in hashes.keys() | current.keys()
                         if name not in hashes or name not in current or hashes[name] != current[name])
    except Cancelled:
        raise
    except (OSError, RuntimeError, StudioError, ValueError, TypeError, KeyError):
        status['message'] += ' Watched inputs could not be verified; ask before relinking.'
    else:
        status.update(inputs_unchanged=not changed, changed_inputs=changed[:12],
                      omitted_changed_inputs=max(0, len(changed) - 12))
        if changed:
            status['message'] += ' Watched inputs changed; review the changed names before relinking.'
    return status
