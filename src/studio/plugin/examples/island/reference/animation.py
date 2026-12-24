# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
from draw_png import Canvas


def draw_island(world, route, path):
    water, ripple = (47, 120, 149), (79, 151, 172)
    land = ((153, 194, 138), (164, 202, 145))
    ink, cream, trail = (28, 54, 68), (255, 246, 220), (239, 116, 73)
    grid = world['map']
    tile, margin = 100, 70
    width, height = max(800, max(map(len, grid)) * tile + 2 * margin), len(grid) * tile + 2 * margin
    canvas = Canvas(width, height, water)
    for y in range(18, height, 26):
        for x in range(14 + (y // 26 % 2) * 21, width - 16, 42):
            canvas.rect(x, y, 16, 2, ripple)

    def center(cell):
        return tuple(margin + axis * tile + tile // 2 for axis in cell)

    for z, row in enumerate(grid):
        for x, feature in enumerate(row):
            px, py = center((x, z))
            if feature == '.':
                canvas.rect(px - 50, py - 50, tile, tile, land[(x + z) % 2])
            elif feature in '=+':
                plank = ((226, 182, 119) if feature == '=' else (239, 205, 147)
                         if world['battery_delivered'] else (148, 115, 99))
                canvas.rect(px - 50, py - 22, tile, 44, ink)
                for offset in range(-48, 49, 14):
                    canvas.rect(px + offset, py - 18, 12, 36, plank)
    for cell in world['stones']:
        x, y = center(cell)
        canvas.circle(x, y + 3, 21, (101, 114, 111))
        canvas.circle(x - 5, y - 4, 13, (176, 182, 171))
    for start, end in zip(route, route[1:]):
        canvas.line(center(start), center(end), 9, trail)
    if route:
        positions = sorted({step * (len(route) - 1) // 3 for step in range(4)})
        for count, index in enumerate(positions, 1):
            x, y = center(route[index])
            canvas.line((x, y - 24), (x, y - 32), 3, ink)
            canvas.circle(x, y - 33, 4, trail)
            canvas.rect(x - 22, y - 24, 44, 45, ink)
            canvas.rect(x - 17, y - 19, 34, 26, cream)
            for eye in (-7, 7):
                canvas.circle(x + eye, y - 6, 3, ink)
            for dot in range(count):
                canvas.circle(x - 10 + dot * 7, y + 14, 2, cream)
    canvas.save(path)


def frames(world, route):
    stones = {tuple(cell) for cell in world['stones']}
    trail = set(route)

    def draw(robot=None):
        rows = []
        for z, row in enumerate(world['map']):
            line = []
            for x, tile in enumerate(row):
                cell = (x, z)
                line.append('R' if cell == robot else 'O' if cell in stones else
                            '*' if cell in trail else tile)
            rows.append(''.join(line))
        return '\n'.join(rows)

    bridge = 'up (passable)' if world['battery_delivered'] else 'down (blocked)'
    heading = f'ISLAND — bridge {bridge}\n~ water | = fixed bridge | + drawbridge | O stone | * route | R robot'
    sections = [heading, f'Route: {route}\n{draw()}']
    if route:
        sections.append(f'Frame 0: robot at {route[0]}\n{draw(route[0])}')
        sections.extend(f'Frame {step}: robot at {cell}\n{draw(cell)}'
                        for step, cell in enumerate(route[1:], 1))
    else:
        sections.append('No crossing available.')
    return '\n\n'.join(sections) + '\n'
