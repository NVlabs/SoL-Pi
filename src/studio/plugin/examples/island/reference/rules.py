# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
def make_valid(world):
    grid = world['map']
    stones = {tuple(cell) for cell in world['stones']}

    def valid(x, z):
        return (0 <= z < len(grid) and 0 <= x < len(grid[z]) and (x, z) not in stones
                and grid[z][x] != '~' and (grid[z][x] != '+' or world['battery_delivered']))

    return valid
