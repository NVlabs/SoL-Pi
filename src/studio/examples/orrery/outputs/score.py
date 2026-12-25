# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Eight struck bars over a slowly breathing bass pedal."""
import numpy as np


def score(t, timeline):
    dur = timeline["frames"] / timeline["fps"]
    phase = 2 * np.pi * t
    pad = .065 * np.sin(phase * 55) + .04 * np.sin(phase * 110) + .03 * np.sin(phase * 165)
    mix = np.column_stack([pad, pad])
    for i, cue in enumerate(timeline["cues"]):
        age = np.maximum(0., t - cue)
        freq = 220 * 2 ** ([0, 7, 12, 16, 14, 7, 19, 12][i] / 12)
        tone = sum(np.sin(2*np.pi*age*freq*f) * np.exp(-age*f) / f for f in (1, 2.01, 4.08))
        pan = .48 * np.cos(i * np.pi / 3)
        mix += .14 * ((1 - np.exp(-age * 240)) * tone)[:, None] * [1 + pan, 1 - pan]
    return mix * np.clip(np.minimum(t * 9, (dur - t) * 2.4), 0, 1)[:, None]
