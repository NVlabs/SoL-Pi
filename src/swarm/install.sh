#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
# Install SoL-Pi Swarm for the current user: the Python package, Pi, SoL-Pi (default) and a user config.
# Interactive by default; every question also has a flag (see --help), and --yes accepts the defaults.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${SOL_PI_SWARM_HOME:-$HOME/.local/share/sol-pi-swarm}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/sol-pi-swarm"
BIN_DIR="$HOME/.local/bin"
PI_VERSION="1.3.0"
SOL_PI="ask"
SOL_PI_REPO="https://github.com/NVlabs/SoL-Pi.git"
SOL_PI_REF="main"
SOL_PI_PATH=""
SOL_PI_CLONE=0
NO_SOL_PI=0
# In a SoL-Pi checkout (this directory is src/swarm), the workers load the SoL-Pi of the same checkout.
HOST_SOL_PI="$(cd "$REPO/../.." 2>/dev/null && pwd || true)"
grep -qs '"name": "sol-pi"' "$HOST_SOL_PI/package.json" || HOST_SOL_PI=""
CODEX_COORDINATOR="ask"
TASK_MODELS="ask"
SINGLE_MODE="ask"
ISOLATION="ask"
OPENAI_BASE_URL=""
ANTHROPIC_BASE_URL=""
ANTHROPIC_AUTH=""
OPENAI_KEY_FILE=""
ANTHROPIC_KEY_FILE=""
YES=0

usage() {
  cat <<EOF
Usage: ./install.sh [options]

  --yes                      accept every default without asking
  --prefix DIR               install location (default $PREFIX)
  --pi-version V             Pi release to install (default $PI_VERSION, the tested one)
  --no-sol-pi                do not install SoL-Pi; workers run plain Pi
  --sol-pi-path DIR          SoL-Pi checkout the workers load (default: ${HOST_SOL_PI:-a clone, see below})
  --sol-pi-repo URL          clone SoL-Pi from this repository instead (default $SOL_PI_REPO)
  --sol-pi-ref REF           branch, tag or commit of that clone (default $SOL_PI_REF)
  --codex-coordinator        enable the optional Codex coordinator runtime
  --task-models              enable per-task model / tools / context choice
  --single-mode              enable single-agent mode (no workers)
  --isolation none|bubblewrap
  --openai-key-file PATH     file holding the OpenAI API key (default $CONFIG_DIR/openai.key)
  --anthropic-key-file PATH  file holding the Anthropic API key (default $CONFIG_DIR/anthropic.key)
  --openai-base-url URL      OpenAI-compatible endpoint (default https://api.openai.com/v1)
  --anthropic-base-url URL   Anthropic-compatible endpoint (default https://api.anthropic.com/v1)
  --anthropic-auth STYLE     how that endpoint takes the key: x-api-key (default) or bearer
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --prefix|--pi-version|--sol-pi-repo|--sol-pi-ref|--sol-pi-path|--isolation|--openai-key-file|--anthropic-key-file|--openai-base-url|--anthropic-base-url|--anthropic-auth)
      [ $# -ge 2 ] || { echo "install.sh: $1 needs a value" >&2; usage >&2; exit 2; } ;;
  esac
  case "$1" in
    --yes) YES=1 ;;
    --prefix) PREFIX="$2"; shift ;;
    --pi-version) PI_VERSION="$2"; shift ;;
    --no-sol-pi) NO_SOL_PI=1 ;;
    --sol-pi-repo) SOL_PI_REPO="$2"; SOL_PI_CLONE=1; SOL_PI="yes"; shift ;;
    --sol-pi-ref) SOL_PI_REF="$2"; SOL_PI_CLONE=1; SOL_PI="yes"; shift ;;
    --sol-pi-path) SOL_PI_PATH="$2"; SOL_PI="yes"; shift ;;
    --codex-coordinator) CODEX_COORDINATOR="yes" ;;
    --task-models) TASK_MODELS="yes" ;;
    --single-mode) SINGLE_MODE="yes" ;;
    --isolation) ISOLATION="$2"; shift ;;
    --openai-key-file) OPENAI_KEY_FILE="$2"; shift ;;
    --anthropic-key-file) ANTHROPIC_KEY_FILE="$2"; shift ;;
    --openai-base-url) OPENAI_BASE_URL="$2"; shift ;;
    --anthropic-base-url) ANTHROPIC_BASE_URL="$2"; shift ;;
    --anthropic-auth) ANTHROPIC_AUTH="$2"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option $1" >&2; usage; exit 2 ;;
  esac
  shift
done
conflict() { echo "install.sh: $1" >&2; exit 2; }
if [ "$NO_SOL_PI" = 1 ]; then
  [ "$SOL_PI" = ask ] || conflict "--no-sol-pi cannot be combined with --sol-pi-path, --sol-pi-repo or --sol-pi-ref"
  SOL_PI="no"
fi
[ -z "$SOL_PI_PATH" ] || [ "$SOL_PI_CLONE" = 0 ] || conflict "--sol-pi-path cannot be combined with --sol-pi-repo or --sol-pi-ref"
PREFIX="${PREFIX/#\~/$HOME}"
SOL_PI_PATH="${SOL_PI_PATH/#\~/$HOME}"
[ -n "$SOL_PI_PATH" ] || [ "$SOL_PI_CLONE" = 1 ] || SOL_PI_PATH="$HOST_SOL_PI"

say() { printf '\n== %s\n' "$*"; }
fail() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }
# ask VAR "question" default(yes|no)
ask() {
  local var="$1" question="$2" default="$3" reply
  if [ "${!var}" != "ask" ]; then return; fi
  if [ "$YES" = 1 ] || [ ! -t 0 ]; then printf -v "$var" '%s' "$default"; return; fi
  read -r -p "$question [$([ "$default" = yes ] && echo Y/n || echo y/N)] " reply
  case "${reply:-$default}" in y|Y|yes|YES) printf -v "$var" yes ;; *) printf -v "$var" no ;; esac
}
prompt_value() {
  local var="$1" question="$2" default="$3" reply
  if [ -n "${!var}" ]; then return; fi
  if [ "$YES" = 1 ] || [ ! -t 0 ]; then printf -v "$var" '%s' "$default"; return; fi
  read -r -p "$question [$default] " reply
  printf -v "$var" '%s' "${reply:-$default}"
}

say "Checking tools"
command -v python3 >/dev/null || fail "python3 is required (3.11 or newer)"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || fail "Python 3.11 or newer is required; found $(python3 --version)"
command -v git >/dev/null || fail "git is required"
command -v node >/dev/null || fail "Node.js 22.19 or newer is required"
# Pi 1.3.0 declares node >= 22.19.0.
node -e 'const [a, b] = process.versions.node.split(".").map(Number); process.exit(a > 22 || (a === 22 && b >= 19) ? 0 : 1)' \
  || fail "Node.js 22.19 or newer is required; found $(node --version)"
command -v npm >/dev/null || fail "npm is required"
echo "python $(python3 --version | cut -d' ' -f2), node $(node --version), $(git --version)"

say "Choosing options"
ask SOL_PI "Install SoL-Pi for the workers (recommended)?" yes
ask CODEX_COORDINATOR "Enable the optional Codex coordinator runtime?" no
ask TASK_MODELS "Enable per-task model / tools / context choice?" no
ask SINGLE_MODE "Enable single-agent mode?" no
if [ "$ISOLATION" = ask ]; then
  ISOLATION=none
  if [ "$(uname)" = Linux ] && command -v bwrap >/dev/null && [ "$YES" != 1 ] && [ -t 0 ]; then
    read -r -p "Run agents inside bubblewrap sandboxes (Linux)? [y/N] " reply
    case "$reply" in y|Y|yes) ISOLATION=bubblewrap ;; esac
  fi
fi
[ "$ISOLATION" = none ] || [ "$ISOLATION" = bubblewrap ] || fail "--isolation must be none or bubblewrap"
if [ "$ISOLATION" = bubblewrap ]; then
  [ "$(uname)" = Linux ] && command -v bwrap >/dev/null || fail "bubblewrap isolation needs Linux with bwrap installed"
fi
case "$ANTHROPIC_AUTH" in ""|x-api-key|bearer) ;; *) fail "--anthropic-auth must be x-api-key or bearer" ;; esac
# The defaults call GPT-6.1-Sol and GPT-6-Luna through the OpenAI API and Claude Opus 5.5 through the Anthropic API.
prompt_value OPENAI_KEY_FILE "File that holds your OpenAI API key" "$CONFIG_DIR/openai.key"
prompt_value ANTHROPIC_KEY_FILE "File that holds your Anthropic API key" "$CONFIG_DIR/anthropic.key"
OPENAI_KEY_FILE="${OPENAI_KEY_FILE/#\~/$HOME}"
ANTHROPIC_KEY_FILE="${ANTHROPIC_KEY_FILE/#\~/$HOME}"
# The config is read from other directories later: store absolute key paths.
case "$OPENAI_KEY_FILE" in /*) ;; *) OPENAI_KEY_FILE="$PWD/$OPENAI_KEY_FILE" ;; esac
case "$ANTHROPIC_KEY_FILE" in /*) ;; *) ANTHROPIC_KEY_FILE="$PWD/$ANTHROPIC_KEY_FILE" ;; esac

say "Installing the sol-pi-swarm command"
# The package uses only the standard library: a launcher that runs it from this checkout is enough.
mkdir -p "$PREFIX" "$BIN_DIR" "$CONFIG_DIR"
# The config records absolute paths: sol-pi-swarm runs from other directories.
PREFIX="$(cd "$PREFIX" && pwd)"
PYTHON="$(command -v python3)"
cat > "$BIN_DIR/sol-pi-swarm" <<EOF
#!$PYTHON
import sys
sys.path.insert(0, "$REPO")
from sol_pi_swarm.cli import main
raise SystemExit(main())
EOF
chmod 755 "$BIN_DIR/sol-pi-swarm"
echo "sol-pi-swarm -> $BIN_DIR/sol-pi-swarm (Python $PYTHON, code from $REPO)"

say "Installing Pi $PI_VERSION into $PREFIX/runtime"
mkdir -p "$PREFIX/runtime"
npm install --silent --prefix "$PREFIX/runtime" --ignore-scripts --no-audit --no-fund "@earendil-works/pi-coding-agent@$PI_VERSION"
PI_BIN="$PREFIX/runtime/node_modules/.bin/pi"
"$PI_BIN" --version >/dev/null || fail "Pi did not start"
echo "pi $("$PI_BIN" --version)"

if [ "$SOL_PI" = yes ]; then
  if [ -z "$SOL_PI_PATH" ]; then
    SOL_PI_PATH="$PREFIX/sol-pi"
    say "Installing SoL-Pi ($SOL_PI_REPO @ $SOL_PI_REF)"
    if [ -d "$SOL_PI_PATH/.git" ]; then
      git -C "$SOL_PI_PATH" remote set-url origin "$SOL_PI_REPO"
      git -C "$SOL_PI_PATH" fetch --quiet origin
    else
      git clone --quiet "$SOL_PI_REPO" "$SOL_PI_PATH"
    fi
    git -C "$SOL_PI_PATH" checkout --quiet "$SOL_PI_REF"
    if git -C "$SOL_PI_PATH" symbolic-ref -q HEAD >/dev/null; then git -C "$SOL_PI_PATH" pull --quiet --ff-only; fi
  fi
  node -e 'process.exit(JSON.parse(require("fs").readFileSync(process.argv[1], "utf8")).name === "sol-pi" ? 0 : 1)' \
    "$SOL_PI_PATH/package.json" 2>/dev/null || fail "$SOL_PI_PATH is not a SoL-Pi checkout (its package.json must name sol-pi)"
  SOL_PI_PATH="$(cd "$SOL_PI_PATH" && pwd)"
  echo "SoL-Pi $(git -C "$SOL_PI_PATH" rev-parse --short HEAD 2>/dev/null || echo '(not a git checkout)') at $SOL_PI_PATH"
fi

if [ "$CODEX_COORDINATOR" = yes ] && ! command -v codex >/dev/null; then
  say "Installing the Codex CLI into $PREFIX/runtime"
  npm install --silent --prefix "$PREFIX/runtime" --no-audit --no-fund "@openai/codex"
fi
CODEX_BIN="$(command -v codex || echo "$PREFIX/runtime/node_modules/.bin/codex")"

# read_key LABEL FILE: ask for a key that has no file yet and store it with mode 600.
read_key() {
  local label="$1" file="$2" key
  [ -s "$file" ] && return
  if [ "$YES" = 1 ] || [ ! -t 0 ]; then
    echo "No $label key file at $file yet. Create it later (one line, chmod 600)."
    return
  fi
  read -r -s -p "Paste your $label API key (input hidden; leave empty to add it later): " key; echo
  if [ -n "$key" ]; then
    mkdir -p "$(dirname "$file")"
    ( umask 077; printf '%s\n' "$key" > "$file" )
    chmod 600 "$file"      # umask only applies to a new file; an existing empty one keeps its mode otherwise
    echo "Saved to $file (mode 600)"
  fi
}
say "API keys"
read_key OpenAI "$OPENAI_KEY_FILE"
if [ "$ANTHROPIC_KEY_FILE" = "$OPENAI_KEY_FILE" ]; then
  echo "The Anthropic provider uses the same key file."
else
  read_key Anthropic "$ANTHROPIC_KEY_FILE"
fi

CONFIG="${SOL_PI_SWARM_CONFIG:-$CONFIG_DIR/config.toml}"
CONFIG="${CONFIG/#\~/$HOME}"
mkdir -p "$(dirname "$CONFIG")"
say "Writing $CONFIG"
[ -f "$CONFIG" ] && cp "$CONFIG" "$CONFIG.bak.$(date +%Y%m%d%H%M%S)" && echo "Previous config kept as $CONFIG.bak.*"
# Base URLs and the auth style are written only when they differ from the built-in defaults.
OPENAI_EXTRA=""
[ -z "$OPENAI_BASE_URL" ] || OPENAI_EXTRA="base_url = \"$OPENAI_BASE_URL\""$'\n'
ANTHROPIC_EXTRA=""
[ -z "$ANTHROPIC_BASE_URL" ] || ANTHROPIC_EXTRA="base_url = \"$ANTHROPIC_BASE_URL\""$'\n'
[ -z "$ANTHROPIC_AUTH" ] || ANTHROPIC_EXTRA="${ANTHROPIC_EXTRA}auth = \"$ANTHROPIC_AUTH\""$'\n'
cat > "$CONFIG" <<EOF
# SoL-Pi Swarm user configuration, written by install.sh. Built-in defaults (models, prices,
# team size) live in sol_pi_swarm/defaults/config.toml; any key set here overrides them.

[providers.openai]
key_file = "$OPENAI_KEY_FILE"
$OPENAI_EXTRA
[providers.anthropic]
key_file = "$ANTHROPIC_KEY_FILE"
$ANTHROPIC_EXTRA
[runtime.pi]
executable = "$PI_BIN"
sol_pi = $([ "$SOL_PI" = yes ] && echo true || echo false)
sol_pi_path = "${SOL_PI_PATH:-$PREFIX/sol-pi}"

[runtime.codex]
executable = "$CODEX_BIN"

[isolation]
mode = "$ISOLATION"

[features]
codex_coordinator = $([ "$CODEX_COORDINATOR" = yes ] && echo true || echo false)
task_models = $([ "$TASK_MODELS" = yes ] && echo true || echo false)
single_mode = $([ "$SINGLE_MODE" = yes ] && echo true || echo false)
EOF
echo "Done."

case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "Add $BIN_DIR to your PATH to use sol-pi-swarm." ;; esac

say "Checking readiness"
if [ -s "$OPENAI_KEY_FILE" ] && [ -s "$ANTHROPIC_KEY_FILE" ]; then
  "$BIN_DIR/sol-pi-swarm" doctor || echo "Fix the items marked FAIL, then run: sol-pi-swarm doctor"
else
  "$BIN_DIR/sol-pi-swarm" doctor --no-models || true
  [ -s "$OPENAI_KEY_FILE" ] || echo "Add a key to $OPENAI_KEY_FILE"
  [ -s "$ANTHROPIC_KEY_FILE" ] || [ "$ANTHROPIC_KEY_FILE" = "$OPENAI_KEY_FILE" ] || echo "Add a key to $ANTHROPIC_KEY_FILE"
  echo "Then run: sol-pi-swarm doctor"
fi
