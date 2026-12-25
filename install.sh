#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Installs one SoL-Pi v2 component from this checkout:
#
#   ./install.sh pi              Model Switch for Pi: pi install src/model-switch/pi
#   ./install.sh codex           Model Switch for Codex CLI: the codex-solpi command
#   ./install.sh claude-code     Model Switch for Claude Code: the claude-solpi command
#   ./install.sh swarm [FLAGS]   SoL-Pi Swarm: src/swarm/install.sh [FLAGS]
#   ./install.sh studio          SoL-Studio: src/studio dependencies and the solstudio command
#   ./install.sh voxt-fast       Voxt Fast, the example macOS app: examples/voxt-fast/install.sh
#
# The commands are small scripts in ~/.local/bin (BIN_DIR=<dir> to change) that run the launcher
# in this checkout, so keep the checkout in place. SoL-Pi v1 installs with
# `pi install git:github.com/NVlabs/SoL-Pi`; see README.md.
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
bin_dir="${BIN_DIR:-$HOME/.local/bin}"
marker="# Installed by SoL-Pi install.sh"

usage() {
    sed -n '4,15p' "$0" | sed 's/^# \{0,1\}//'
}

install_command() {  # install_command <launcher>
    local launcher="$1" name dest
    name="$(basename "$launcher")"
    dest="$bin_dir/$name"
    if [ -e "$dest" ] && ! grep -qF "$marker" "$dest"; then
        echo "$dest exists and was not installed by this script; remove it first" >&2
        exit 1
    fi
    mkdir -p "$bin_dir"
    printf '#!/bin/bash\n%s\nexec %q "$@"\n' "$marker" "$launcher" > "$dest"
    chmod 755 "$dest"
    echo "installed $dest (runs $launcher)"
    case ":$PATH:" in
        *":$bin_dir:"*) ;;
        *) echo "note: $bin_dir is not on PATH" ;;
    esac
}

case "${1:-}" in
    pi)
        if ! command -v pi >/dev/null; then
            echo "pi is not on PATH; see src/model-switch/pi/README.md" >&2
            exit 1
        fi
        pi install "$root/src/model-switch/pi"
        ;;
    codex)
        install_command "$root/src/model-switch/codex/codex-solpi"
        ;;
    claude-code)
        install_command "$root/src/model-switch/claude-code/claude-solpi"
        ;;
    swarm)
        shift
        exec "$root/src/swarm/install.sh" "$@"
        ;;
    studio)
        shift
        exec "$root/src/studio/install.sh" "$@"
        ;;
    voxt-fast)
        exec "$root/examples/voxt-fast/install.sh"
        ;;
    -h | --help)
        usage
        ;;
    "")
        usage >&2
        exit 1
        ;;
    *)
        echo "unknown component: $1" >&2
        usage >&2
        exit 1
        ;;
esac
