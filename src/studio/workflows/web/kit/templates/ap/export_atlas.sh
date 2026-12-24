#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Re-export the game atlas from the Aseprite source:  sh <this script>  (from anywhere)
# Writes __PNG_REL__ (all visible layers, frames left to right in frame order) and __JSON_REL__ (Aseprite JSON array:
# frame rectangles, trim offsets, source size, durations in ms, tags, layers), paths relative to this script's folder.
set -e
cd "$(dirname "$0")"
"${ASEPRITE:-aseprite}" -b "__SOURCE_REL__" --sheet "__PNG_REL__" --data "__JSON_REL__" --format json-array \
  --sheet-type horizontal --list-tags --list-layers
