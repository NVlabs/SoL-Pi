# Voxt Fast

Voxt Fast is a faster build of the macOS dictation app
[Voxt](https://github.com/sgl-project/sglang-omni/tree/main/Voxt): hold a key, talk, let go, and cleaned-up text is
typed at the cursor. It uses the same models as Voxt and runs entirely on the Mac.

Its speech-recognition and text-cleanup engines were optimized with SoL-Pi v2 Agent Swarm, one run per engine:
Claude Opus 5.5 coordinated, and every worker ran DeepSeek V4.1 Flash, an open model we served ourselves.

> Unofficial build, not affiliated with the Voxt or SGLang-Omni projects.

## Results

Measured on an M4 Pro.

| Stage | Voxt | Voxt Fast | Speed-up |
|---|---:|---:|---:|
| Live-caption lag, Qwen3-ASR 1.7B (short / medium / long) | 319 / 397 / 388 ms | 64 / 83 / 98 ms | 5.0× / 4.8× / 4.0× |
| Live-caption lag, Qwen3-ASR 0.6B (short / medium / long) | 151 / 160 / 186 ms | 44 / 71 / 80 ms | 3.4× / 2.3× / 2.3× |
| Clean-up after you stop, Qwen3.5-4B (short / medium / long) | 1.57 / 1.97 / 3.83 s | 0.20 / 0.27 / 0.70 s | 7.9× / 7.3× / 5.5× |

- Recognition error rate on 392 Chinese, English and code-switched recordings: 4.12% for 1.7B (Voxt 4.42%) and 6.01%
  for 0.6B (Voxt 6.18%).
- Clean-up output: 378 of 384 test inputs are character-for-character identical to Voxt; the other six differ where
  the model is nearly tied between two tokens.
- Memory: the clean-up engine peaks at about 5.9 GB (Voxt 5.6 GB); recognition uses about 2.6 GB (1.7B) or 1.2 GB
  (0.6B).

Live-caption lag is the time from the moment a word can be recognized to the moment it is shown, stable, on screen.
The recognition baseline is SGLang-Omni's real-time service at its shortest refresh interval; the clean-up baseline
is Voxt's own path, a fresh mlx-swift-lm session per request.

## Install

### One command (recommended)

Open Terminal and run:

```bash
curl -fsSL https://raw.githubusercontent.com/NVlabs/SoL-Pi/main/examples/voxt-fast/install.sh | bash
```

The [script](install.sh) downloads the release, checks its SHA-256, installs Voxt Fast into *Applications*
(replacing an older copy) and opens it, with no security warning. From a clone of this repository,
`./install.sh voxt-fast` does the same. Then allow Microphone and Accessibility access when asked; Accessibility lets
Voxt Fast type into other apps.

### From the disk image

1. Download `Voxt-Fast.dmg` from the [SoL-Pi releases](https://github.com/NVlabs/SoL-Pi/releases), open it and drag
   `Voxt Fast` onto *Applications*.
2. Open Voxt Fast. Because the app is not notarized by Apple yet, the first launch shows **“Voxt Fast” Not Opened**.
   Click **Done** (not *Move to Trash*), then allow the app once, in either of two ways:

   - **Terminal:** run the command below, then open Voxt Fast again.

     ```bash
     xattr -dr com.apple.quarantine "/Applications/Voxt Fast.app"
     ```

   - **System Settings:** open *Privacy & Security*, scroll down to *Security*, click **Open Anyway** next to
     the message about Voxt Fast, and confirm with your password. The button appears for about an hour after the
     warning.

   This is needed only once. Run the command after the app is in *Applications*; on the mounted disk image it fails
   with *Read-only file system*. Since macOS 15, right-click › *Open* no longer skips this warning.
3. Allow Microphone and Accessibility access when asked.

macOS shows this warning for any app downloaded in a browser that has not been notarized by Apple; it does not mean a
problem was found. The app is built from the source in this folder with `scripts/build-app.sh`. To confirm that your
download matches the release, compare the output of `shasum -a 256 ~/Downloads/Voxt-Fast.dmg` with the SHA-256 on
the release page.

Requirements: Apple Silicon (Intel Macs are not supported), macOS 15 or later, 16 GB of memory or more recommended.

On first run, download the speech and clean-up models from onboarding or *Settings › Models*. Voxt Fast offers two
pairs and recommends one by the Mac's memory; any combination can be picked in *Settings › Models*:

| | Standard, recommended with 24 GB of memory or more | Lighter, recommended below 24 GB |
|---|---|---|
| Speech recognition | Qwen3-ASR 1.7B 6-bit, about 2.0 GB | Qwen3-ASR 0.6B 4-bit, about 0.7 GB |
| Clean-up | Qwen3.5-4B-OptiQ-4bit, about 3.9 GB | Qwen3.5-2B-4bit, about 1.7 GB |
| Memory while loaded | about 5.8 GB (3.4 + 2.4) | about 2.4 GB (1.2 + 1.2) |

The lighter pair is faster and uses less memory. Recognition errors rise from 4.12% to 6.01%; the 2B clean-up model has
not been measured on the evaluation set. Until the clean-up model is downloaded, dictation inserts the raw transcript.
Hold the dictation shortcut shown on the Home page to talk.

- With a Bluetooth headset selected and the lid open, dictation records from the built-in microphone, because opening
  a Bluetooth microphone switches the headset to call mode and loses the first 0.3–2 s of speech. To use the headset
  microphone anyway: `defaults write com.nvidia.sol-pi.voxt.fast VoxtFastUseBluetoothMicForDictation -bool true`.
- To go back to Voxt's original clean-up path: `defaults write com.nvidia.sol-pi.voxt.fast VoxtFastLLMDisabled -bool true`.
  The clean-up engine logs to `~/Library/Logs/Voxt Fast/llm-engine.log`.
- To check the lighter defaults on a Mac with 24 GB of memory or more, start the app with
  `VOXT_FAST_MEMORY_GB=16 "/Applications/Voxt Fast.app/Contents/MacOS/Voxt Fast"`.

## How it works

Speech recognition (`engines/asr`, Objective-C++ / Metal):

- Each refresh re-encodes only the last 2 s of audio and reuses the decoder KV cache.
- Refreshes run every 100 ms for the first 8 s, adapted to each refresh's GPU time.
- A word is shown once it is confident enough or stable across recent refreshes, checked after every decoded token.
- The text inserted when you stop comes from an exact offline pass over the whole recording.

Text clean-up (`engines/llm`, Swift / MLX):

- The ~950-token system prompt is computed once and cached across requests.
- Exact speculative decoding: spans of the raw transcript serve as drafts, verified by the model in one pass.
- A compiled verify pass and Metal kernel tiling for the draft lengths that occur.

Voxt talks to the recognition engine through `adapter/`, which implements the interface of SGLang-Omni's
`qwen3_asr_server`, and to the clean-up engine through `Core/Models/FastLLMEngine.swift`, which `voxt/voxt.patch` adds to Voxt. Both engines speak
JSON lines over stdin/stdout; the protocol is described at the top of each engine's `main` file.

## Build from source

Needs Apple Silicon, Xcode with the Metal toolchain, git and [uv](https://docs.astral.sh/uv/). The first build
downloads SGLang-Omni (which contains Voxt), MLX's Metal kernel headers and the Swift packages.

```bash
scripts/build-app.sh            # -> dist/Voxt Fast.app, dist/Voxt-Fast.zip and dist/Voxt-Fast.dmg
engines/asr/build.sh            # recognition engine only -> engines/asr/build/bin/asr_engine
engines/llm/scripts/build.sh    # clean-up engine only -> engines/llm/build/bin/voxt-llm-engine
```

| Path | Contents |
|---|---|
| `voxt/` | Our changes to Voxt: `voxt.patch` and the app icons in `overlay/`, applied to sglang-omni `8b81cda3` |
| `engines/asr/` | Streaming Qwen3-ASR engine |
| `engines/llm/` | Qwen3.5 clean-up engine, with patches for mlx-swift and mlx-swift-lm |
| `adapter/` | Voxt's local recognition-service interface, backed by `asr_engine` |
| `scripts/build-app.sh` | Downloads sglang-omni at that commit, applies `voxt/`, builds the engines, the adapter, SGLang-Omni's runtime and the app, collects the license texts, then signs it |

Changes to Voxt, all in `voxt/`:

- `Core/Models/FastLLMEngine.swift` (new) and `CustomLLMModelManager.swift` send eligible clean-up requests to the
  fast engine.
- `Config/Fast.xcconfig` (new): app name *Voxt Fast*, bundle id `com.nvidia.sol-pi.voxt.fast`, version 0.4.0, no
  sandbox; `AppUpdateManager.swift` turns off Sparkle updates for this build and `Info.plist` drops Voxt's update feed.
- The GitHub and Feedback links point to SoL-Pi.
- Only the accelerated models are listed, two for speech and two for clean-up, with the lighter pair as the default on
  Macs with less than 24 GB of memory; a Light Cleanup preset, on by default for new installs.
- A new main window in `MainWindow/` (Home, History, Dictionary, Settings); the original settings window is kept.
- A new app icon.

## Known issues

- Tested only on M4 Pro.
- Not notarized; macOS asks for permissions again when a build signed with a different certificate replaces it.
- The standard models loaded together peak at about 8.5 GB of memory; the lighter pair at about 4.4 GB.

## License

Apache-2.0, Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. The rest of SoL-Pi Swarm is MIT; this example is
Apache-2.0 because it is a modified Voxt. Third-party code: Voxt and SGLang-Omni (Apache-2.0); MLX, mlx-swift and
mlx-swift-lm (MIT). See `LICENSE`, `NOTICE`, the `NOTICE` files in each directory and
[THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md), which also lists what the built app contains.
