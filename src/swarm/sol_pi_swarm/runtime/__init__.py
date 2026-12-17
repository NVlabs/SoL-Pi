# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Agent runtimes: the CLIs that run one coordinator or worker turn."""
from .base import TOKEN_ENV, Runtime, records
from .codex import Codex
from .pi import Pi

RUNTIMES = {'pi': Pi, 'codex': Codex}


def get(name, config):
    if name not in RUNTIMES:
        raise ValueError(f'Unknown runtime {name!r}; available: {", ".join(RUNTIMES)}')
    return RUNTIMES[name](config)


__all__ = ['RUNTIMES', 'TOKEN_ENV', 'Runtime', 'get', 'records']
