# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.append(str(Path(__file__).resolve().parents[1]))

from animation import draw_island, frames
from pathfinding import find_route
from rules import make_valid


def main():
    world = json.loads(Path('world.json').read_text(encoding='utf-8'))
    valid = make_valid(world)
    route = find_route(tuple(world['start']), tuple(world['goal']), valid)
    with TemporaryDirectory(dir='.') as directory:
        png, txt = Path(directory) / 'preview.png', Path(directory) / 'preview.txt'
        draw_island(world, route, png)
        txt.write_text(frames(world, route), encoding='utf-8')
        png.replace('preview.png')
        txt.replace('preview.txt')


if __name__ == '__main__':
    main()
