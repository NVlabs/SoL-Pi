#!/bin/bash
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Builds dist/Voxt Fast.app, dist/Voxt-Fast.zip and dist/Voxt-Fast.dmg:
#   1. engines/asr        -> asr_engine + asr.metallib
#   2. engines/llm        -> voxt-llm-engine + mlx-swift_Cmlx.bundle
#   3. adapter            -> qwen3_asr_server (Voxt's server interface in front of asr_engine)
#   4. SGLang-Omni's native runtime (Silero VAD, Sortformer and Voxt's other local ASR models),
#      built from sgl-project/sglang-omni at the commit Voxt/ was taken from
#   5. Voxt from the same commit with voxt/voxt.patch and voxt/overlay applied, built as Release
#      with Config/Fast.xcconfig, then everything above copied into its Resources (without the
#      runtime executables Voxt never starts), the license texts collected in Resources/Licenses
#      and the bundle signed ad hoc.
# Requirements: Apple Silicon, Xcode with the Metal toolchain, git, uv (for step 4), network access
# on the first build. Options (environment):
#   OMNI_RUNTIME=<dir>      use an existing SGLang-Omni runtime build (its bin/ directory's parent)
#   LLM_SOURCE_PACKAGES=<dir>, APP_SOURCE_PACKAGES=<dir>
#                           build offline from existing SwiftPM checkouts
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
SGLANG_OMNI_COMMIT=8b81cda3578c7cdd2f4fdbf1a684893905745d2a
build="$root/build"
mkdir -p "$build"

echo "== asr engine"
engines/asr/build.sh

echo "== llm engine"
SOURCE_PACKAGES="${LLM_SOURCE_PACKAGES:-}" engines/llm/scripts/build.sh

echo "== adapter"
xcrun swiftc -O -swift-version 5 -target arm64-apple-macos15.0 adapter/main.swift \
    -o "$build/qwen3_asr_server"

echo "== sglang-omni"
src="$build/sglang-omni"
if [ "$(git -C "$src" rev-parse HEAD 2>/dev/null)" != "$SGLANG_OMNI_COMMIT" ]; then
    rm -rf "$src"
    git init -q "$src"
    git -C "$src" fetch -q --depth 1 https://github.com/sgl-project/sglang-omni "$SGLANG_OMNI_COMMIT"
    git -C "$src" checkout -q FETCH_HEAD
fi
echo "== sglang-omni runtime"
runtime="${OMNI_RUNTIME:-$build/omni-runtime}"
if [ ! -x "$runtime/bin/qwen3_asr_server" ]; then
    "$src/sglang_omni_mlx/native/scripts/build_runtime.sh" "$runtime"
fi
echo "== voxt source"
voxt="$build/voxt"
rm -rf "$voxt"
mkdir -p "$voxt"
cp -R "$src/Voxt" "$voxt/Voxt"
git -C "$voxt" init -q
git -C "$voxt" apply "$root/voxt/voxt.patch"
ditto "$root/voxt/overlay" "$voxt"

echo "== voxt"
offline=()
if [ -n "${APP_SOURCE_PACKAGES:-}" ]; then
    if [ ! -d "$build/app-packages" ]; then
        cp -c -R "$APP_SOURCE_PACKAGES" "$build/app-packages"
        chmod -R u+w "$build/app-packages"
    fi
    offline=(-clonedSourcePackagesDirPath "$build/app-packages" -disableAutomaticPackageResolution)
fi
if ! nice -n 10 xcodebuild build \
    -project "$voxt/Voxt/Voxt.xcodeproj" \
    -scheme Voxt \
    -configuration Release \
    -destination 'platform=macOS,arch=arm64' \
    -xcconfig "$voxt/Voxt/Config/Fast.xcconfig" \
    -derivedDataPath "$build/app" \
    -skipPackagePluginValidation \
    -skipMacroValidation \
    ${offline[@]+"${offline[@]}"} > "$build/app.log" 2>&1; then
    grep -E 'error:' "$build/app.log" | head -40
    echo "Voxt build failed; full log in $build/app.log" >&2
    exit 1
fi

echo "== assemble"
app="$root/dist/Voxt Fast.app"
rm -rf "$root/dist"
mkdir -p "$root/dist"
ditto "$build/app/Build/Products/Release/Voxt Fast.app" "$app"
resources="$app/Contents/Resources"
bin="$resources/OmniRuntime/bin"
mkdir -p "$bin" "$resources/FastLLM"
ditto "$runtime/bin" "$bin"
mv "$bin/qwen3_asr_server" "$bin/qwen3_asr_server.sglang"
cp "$build/qwen3_asr_server" engines/asr/build/bin/asr_engine engines/asr/build/bin/asr.metallib "$bin/"
cp engines/llm/build/bin/voxt-llm-engine "$resources/FastLLM/"
ditto engines/llm/build/bin/mlx-swift_Cmlx.bundle "$resources/FastLLM/mlx-swift_Cmlx.bundle"
# Runtime executables Voxt never starts: the command-line transcribers, the speech and music
# synthesis servers and the VAD / diarization probes.
for exe in cohere_transcribe moss_transcribe nemotron_transcribe parakeet_transcribe \
        qwen3_asr_transcribe sensevoice_transcribe whisper_transcribe \
        music3_server music3_synthesize voxtral_tts_server voxtral_tts_synthesize \
        silero_vad_probe sortformer_probe; do
    rm -f "$bin/$exe"
done

# License texts of the code in the app, in Contents/Resources/Licenses.
license_of() {
    local pattern f
    for pattern in 'LICENSE*' 'LICENCE*' 'COPYING*'; do
        f="$(find "$1" -maxdepth 1 -type f -iname "$pattern" | sort | head -n 1)"
        if [ -n "$f" ]; then
            echo "$f"
            return
        fi
    done
}
licenses="$resources/Licenses"
mkdir -p "$licenses"
cp LICENSE "$licenses/Voxt-Fast-LICENSE.txt"
cp NOTICE "$licenses/Voxt-Fast-NOTICE.txt"
cp engines/asr/NOTICE "$licenses/Voxt-Fast-asr-engine-NOTICE.txt"
cp engines/llm/NOTICE "$licenses/Voxt-Fast-llm-engine-NOTICE.txt"
cp "$src/LICENSE" "$licenses/SGLang-Omni-LICENSE.txt"
cp "$src/Voxt/LICENSE" "$licenses/Voxt-LICENSE.txt"
cp engines/asr/kernels/third_party/mlx/LICENSE "$licenses/MLX-LICENSE.txt"
cp engines/llm/vendor/mlx-swift/LICENSE "$licenses/mlx-swift-LICENSE.txt"
cp engines/llm/vendor/mlx-swift-lm/LICENSE "$licenses/mlx-swift-lm-LICENSE.txt"
if [ -d "$runtime/licenses" ]; then
    ditto "$runtime/licenses" "$licenses/OmniRuntime"
fi
find "$resources" -name 'LICENSE-OmniVAD-Kit.txt' -not -path "$licenses/*" -exec cp {} "$licenses/OmniVAD-Kit-LICENSE.txt" \;
# The runtime's CMake dependencies (nlohmann/json, PCRE2, civetweb) and the Swift packages of
# the app and of the clean-up engine.
for dir in "$runtime/.build/cmake/_deps"/*-src \
        "$build/app/SourcePackages/checkouts"/* "$build/app-packages/checkouts"/* \
        engines/llm/build/xcode/SourcePackages/checkouts/* engines/llm/build/SourcePackages/checkouts/*; do
    if [ ! -d "$dir" ]; then
        continue
    fi
    name="$(basename "$dir")"
    name="${name%-src}"
    file="$(license_of "$dir")"
    if [ -e "$licenses/$name-LICENSE.txt" ]; then
        continue  # the same package, checked out for the app and for the clean-up engine
    elif [ -n "$file" ]; then
        install -m 0644 "$file" "$licenses/$name-LICENSE.txt"
    else
        echo "warning: no license file in $dir" >&2
    fi
done

# The added executables need their own (ad hoc) signatures, and the added resources invalidate
# the app's resource seal: sign the helpers, then the app with its entitlements. The app is not
# notarized, so it is signed without the hardened runtime, whose library validation would refuse
# the embedded frameworks of an ad hoc signed app.
for exe in "$bin"/* "$resources/FastLLM/voxt-llm-engine"; do
    if [ -f "$exe" ] && file "$exe" | grep -q 'Mach-O'; then
        codesign --force --sign - --timestamp=none "$exe"
    fi
done
codesign --force --sign - --timestamp=none --preserve-metadata=entitlements "$app"
codesign --verify --deep --strict "$app"

ditto -c -k --keepParent "$app" "$root/dist/Voxt-Fast.zip"
# The disk image holds the app and a link to /Applications to drag it onto.
dmg_src="$build/dmg"
rm -rf "$dmg_src"
mkdir -p "$dmg_src"
ditto "$app" "$dmg_src/Voxt Fast.app"
ln -s /Applications "$dmg_src/Applications"
hdiutil create -quiet -volname "Voxt Fast" -srcfolder "$dmg_src" -format ULFO -ov "$root/dist/Voxt-Fast.dmg"
rm -rf "$dmg_src"
echo "built $app"
ls -lh "$root/dist/Voxt-Fast.zip" "$root/dist/Voxt-Fast.dmg"
