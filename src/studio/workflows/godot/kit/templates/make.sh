#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Build: inputs/kit.blend -> outputs/game (Godot project; res://kit.tscn instances the exported res://kit.glb).
# Run from the workspace root: bash outputs/make.sh. Everything is rebuilt from the inputs, no manual steps.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p outputs/game
for f in inputs/game/*; do                      # starter project files (never overwrite our own edits)
  [ -e "outputs/game/$(basename "$f")" ] || { cp -R "$f" outputs/game/; chmod -R u+w "outputs/game/$(basename "$f")"; }
done
blender -b inputs/kit.blend --python outputs/export_kit.py -- outputs/game/kit.glb outputs/game/kit_lods.json \
  > outputs/export.log 2>&1 || { grep -E "Error|Traceback|error" outputs/export.log | tail -20; exit 1; }
grep -q EXPORT_OK outputs/export.log || { tail -20 outputs/export.log; exit 1; }
# Godot imports kit.glb (pinned settings in outputs/game/kit.glb.import: post-import script res://kit_import.gd
# sets the LOD visibility ranges from kit_lods.json); run `godot --headless --path outputs/game --import` to warm
# the project cache if you need it.
