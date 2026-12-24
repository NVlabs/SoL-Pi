#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Build: KiCad board -> outputs/board.step -> outputs/enclosure.py -> case STEP files. Run from the workspace root.
# (written by studio chain_start; edit freely)
set -euo pipefail
cd "$(dirname "$0")/.."
PCB=$(ls inputs/board/*.kicad_pcb | head -n 1)
mkdir -p outputs/build
kicad-cli pcb export step --subst-models -f -o outputs/board.step "$PCB" > outputs/build/kicad_step.log 2>&1
python3 outputs/enclosure.py "$PCB" outputs/board.step
# your review sheet step goes here (the task asks for outputs/review.png)
