#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Installs SoL-Studio from this checkout: the Python and Node.js packages, Chromium for the previews, and the
# solstudio command in ~/.local/bin (BIN_DIR=<dir> to change). Keep the checkout in place.
#
#   ./install.sh                 needs Python 3.12 or newer, Node.js 24 and npm
#   SKIP_BROWSER=1 ./install.sh  with your own Chromium (PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH)
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
bin_dir="${BIN_DIR:-$HOME/.local/bin}"
marker="# Installed by SoL-Studio install.sh"
dest="$bin_dir/solstudio"

if [ $# -gt 0 ]; then
    sed -n '4,8p' "$0" | sed 's/^# \{0,1\}//'
    case "$1" in -h|--help) exit 0 ;; *) exit 2 ;; esac
fi
for tool in python3 node npm; do
    command -v "$tool" >/dev/null || { echo "$tool is not on PATH" >&2; exit 1; }
done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "SoL-Studio needs Python 3.12 or newer" >&2; exit 1; }
if [ -e "$dest" ] && ! grep -qF "$marker" "$dest"; then
    echo "$dest exists and was not installed by this script; remove it first" >&2
    exit 1
fi

cd "$root"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
[ -n "${SKIP_BROWSER:-}" ] || npx playwright install chromium

mkdir -p "$bin_dir"
printf '#!/bin/bash\n%s\nexec %q "$@"\n' "$marker" "$root/bin/solstudio" > "$dest"
chmod 755 "$dest"
echo "installed $dest (runs $root/bin/solstudio)"
case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) echo "note: $bin_dir is not on PATH" ;;
esac
