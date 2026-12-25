# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
from collections import deque


def find_route(start, goal, valid):
    if not valid(*start) or not valid(*goal):
        return []
    queue = deque([start])
    parents = {start: None}
    while queue:
        cell = queue.popleft()
        if cell == goal:
            route = []
            while cell is not None:
                route.append(cell)
                cell = parents[cell]
            return route[::-1]
        x, z = cell
        for step in ((x + 1, z), (x, z - 1), (x - 1, z), (x, z + 1)):
            if step not in parents and valid(*step):
                parents[step] = cell
                queue.append(step)
    return []
