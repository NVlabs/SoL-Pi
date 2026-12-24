# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
def frames(world, route):
    raise NotImplementedError('Implement animation with the robot at route[0] in the first frame')


def draw_island(world, route, path):
    raise NotImplementedError('Use draw_png.Canvas to draw the island and sample robot positions')
