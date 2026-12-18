#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Installs the Voxt Fast release and opens it:
#
#   curl -fsSL https://raw.githubusercontent.com/NVlabs/SoL-Pi/main/examples/voxt-fast/install.sh | bash
#
# Downloads Voxt-Fast.dmg from the GitHub release, checks its SHA-256, copies Voxt Fast.app into
# /Applications (~/Applications when /Applications is not writable), replacing an older copy, and
# opens it. Files downloaded with curl carry no quarantine flag, so macOS does not show the
# "Not Opened" warning that a browser download of the unnotarized app gets.
#
#   VOXT_FAST_APP_DIR=<dir>   install into <dir> instead
#   VOXT_FAST_NO_OPEN=1       do not open the app afterwards
#
# Update `release` and `dmg_sha256` with each new Voxt Fast release.
# All work happens in main(), called on the last line, so a partly downloaded script does nothing.
set -euo pipefail

release="voxt-fast-v0.4.0"
dmg_sha256="d98519c6bc834990c37530ecb26e2778a1d3f6847cf3b24914515aa05b4a47e1"
dmg_url="https://github.com/NVlabs/SoL-Pi/releases/download/$release/Voxt-Fast.dmg"
# Voxt Fast picks lighter models on Macs with less than 24 GB of memory; `checks` sets these for them.
models_size="about 6 GB"
disk_need_gb=7
app_name="Voxt Fast.app"
bundle_id="com.nvidia.sol-pi.voxt.fast"

tmp="" mnt="" mounted=0 staging=""

say() { printf '==> %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

cleanup() {
    if [ "$mounted" = 1 ]; then
        if hdiutil detach -quiet "$mnt" </dev/null || hdiutil detach -quiet -force "$mnt" </dev/null; then
            mounted=0
        fi
    fi
    if [ -n "$staging" ]; then rm -rf "$staging"; fi
    if [ -n "$tmp" ] && [ "$mounted" = 0 ]; then rm -rf "$tmp"; fi
}

check_system() {
    [ "$(uname -s)" = Darwin ] || die "Voxt Fast runs on macOS only"
    [ "$(id -u)" != 0 ] || die "run this without sudo; it installs for the current user"
    # 1 on Apple Silicon, also when this shell runs under Rosetta (where uname -m says x86_64)
    [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ] ||
        die "Voxt Fast needs a Mac with Apple Silicon; Intel Macs are not supported"
    local version major mem_gb free_gb
    version="$(sw_vers -productVersion)"
    major="${version%%.*}"
    [ "$major" -ge 15 ] 2>/dev/null || die "Voxt Fast needs macOS 15 or later; this Mac has macOS $version"
    mem_gb=$(( $(sysctl -n hw.memsize) / 1073741824 ))
    if [ "$mem_gb" -lt 24 ]; then
        models_size="about 2.4 GB"
        disk_need_gb=3
    fi
    if [ "$mem_gb" -lt 16 ]; then
        warn "this Mac has $mem_gb GB of memory; 16 GB or more is recommended (the lighter models Voxt Fast uses here peak at about 4.4 GB)"
    fi
    free_gb=$(( $(df -k "$HOME" | awk 'NR == 2 { print $4 }') / 1048576 ))
    if [ "$free_gb" -lt "$disk_need_gb" ]; then
        warn "only $free_gb GB of disk space is free; the app and its models need about $disk_need_gb GB"
    fi
}

pick_dir() {  # prints the folder to install into
    if [ -n "${VOXT_FAST_APP_DIR:-}" ]; then
        mkdir -p "$VOXT_FAST_APP_DIR" || die "cannot create $VOXT_FAST_APP_DIR"
        [ -w "$VOXT_FAST_APP_DIR" ] || die "$VOXT_FAST_APP_DIR is not writable"
        (cd "$VOXT_FAST_APP_DIR" && pwd)
    elif [ -w /Applications ]; then
        echo /Applications
    else
        mkdir -p "$HOME/Applications"
        warn "/Applications is not writable for this user; installing into $HOME/Applications"
        echo "$HOME/Applications"
    fi
}

quit_running() {  # quit_running <app path>
    local pattern="$1/Contents/"
    pgrep -f "$pattern" >/dev/null 2>&1 || return 0
    say "Quitting the running Voxt Fast"
    # `is running` first: telling an app that is not running to quit can launch it
    osascript -e "if application id \"$bundle_id\" is running then tell application id \"$bundle_id\" to quit" \
        </dev/null >/dev/null 2>&1 || true
    local _
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        pgrep -f "$pattern" >/dev/null 2>&1 || return 0
        sleep 1
    done
    pkill -f "$pattern" || true
    sleep 1
}

main() {
    check_system
    local dir dest old actual
    dir="$(pick_dir)"
    dest="$dir/$app_name"

    trap cleanup EXIT
    trap 'exit 130' INT TERM
    tmp="$(mktemp -d "${TMPDIR:-/tmp}/voxt-fast-install.XXXXXX")"
    mnt="$tmp/mnt"

    say "Downloading Voxt Fast ($release, about 80 MB)"
    curl -fL --retry 3 --retry-delay 2 --progress-bar -o "$tmp/Voxt-Fast.dmg" "$dmg_url" ||
        die "the download failed; check the network connection and run the command again"

    actual="$(shasum -a 256 "$tmp/Voxt-Fast.dmg" | awk '{ print $1 }')"
    [ "$actual" = "$dmg_sha256" ] ||
        die "the download does not match the release (SHA-256 $actual); nothing was installed"
    say "Checked the SHA-256 of the download"

    mkdir "$mnt"
    hdiutil attach -nobrowse -readonly -noautoopen -mountpoint "$mnt" "$tmp/Voxt-Fast.dmg" </dev/null >/dev/null ||
        die "could not open the disk image"
    mounted=1
    [ -d "$mnt/$app_name" ] || die "the disk image has no $app_name"

    staging="$dir/.$app_name.installing-$$"
    ditto "$mnt/$app_name" "$staging" || die "could not copy the app into $dir"
    xattr -dr com.apple.quarantine "$staging" 2>/dev/null || true
    codesign --verify --deep --strict "$staging" 2>/dev/null || die "the copied app failed its signature check"

    quit_running "$dest"
    old=""
    if [ -e "$dest" ]; then
        old="$dir/.$app_name.old-$$"
        mv "$dest" "$old" || die "cannot replace $dest; remove it first, then run this again"
    fi
    if ! mv "$staging" "$dest"; then
        if [ -n "$old" ]; then mv "$old" "$dest" || true; fi
        die "could not move the app into $dir"
    fi
    staging=""
    if [ -n "$old" ] && ! rm -rf "$old" 2>/dev/null; then
        warn "could not remove the previous copy, now at $old"
    fi
    say "Installed $dest"

    if [ "${VOXT_FAST_NO_OPEN:-}" != 1 ]; then
        open "$dest"
        say "Opened Voxt Fast"
    fi
    echo
    echo "Next: allow Microphone and Accessibility access when Voxt Fast asks, then download the speech"
    echo "and clean-up models ($models_size) from onboarding. After that, dictation runs fully offline."
}

main "$@"
