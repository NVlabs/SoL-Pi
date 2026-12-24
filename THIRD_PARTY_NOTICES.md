# Third-Party Notices

The SoL-Pi npm package does not vendor third-party source code. Its npm tarball contains only SoL-Pi source, documentation, tests-excluded assets, and project metadata.

SoL-Pi v2 (Model Switch in `src/model-switch` and SoL-Pi Swarm in `src/swarm`) does not vendor third-party source code either. The example `examples/voxt-fast` (Voxt Fast) contains code copied or ported from other projects and is released under the Apache License 2.0; see [Voxt Fast](#voxt-fast-examplesvoxt-fast) below.

## Runtime peer dependencies

The following packages are supplied by the user's Pi installation and retain their own licenses:

| Package | Development-tested version | License | Source |
|---|---:|---|---|
| `@earendil-works/pi-agent-core` | 1.3.0 | MIT | <https://github.com/earendil-works/pi> |
| `@earendil-works/pi-ai` | 1.3.0 | MIT | <https://github.com/earendil-works/pi> |
| `@earendil-works/pi-coding-agent` | 1.3.0 | MIT | <https://github.com/earendil-works/pi> |
| `@earendil-works/pi-tui` | 1.3.0 | MIT | <https://github.com/earendil-works/pi> |
| `typebox` | 1.3.27 | MIT | <https://github.com/sinclairzx81/typebox> |

The four Pi packages are also tested at 1.0.4 and at 0.84.2, the supported floor.

## Development-only dependencies

`@types/node` (MIT), TypeScript (Apache-2.0), and Vitest (MIT) are used to type-check and test the repository. They are not included in the SoL-Pi npm tarball. Exact versions and transitive dependency metadata are recorded in `package-lock.json`.

## Star history chart generation

The documentation workflow checks out the MIT-licensed [Star History renderer](https://github.com/star-history/star-history/tree/c326eac651bc5afb4cd40d354223dd419e1e2ae6) to preserve its chart design. Its source and dependencies are installed only for chart generation and are not included in the SoL-Pi npm tarball. The generated chart branch includes the upstream MIT license as `LICENSE-star-history.txt`.

## SoL-Studio (`src/studio`)

`./install.sh studio` installs the Python and Node.js dependencies listed in the [Studio third-party notices](src/studio/THIRD_PARTY_NOTICES.md). External engines are installed separately. Each package and engine retains its own license.

The [CrossSkill-Bench review edition](src/studio/benchmark/README.md) includes third-party skill guides and supporting files under their original terms. See [Skills and licenses](src/studio/benchmark/SKILL_LINKS.md) for sources, licenses, notices and external guides.

## Voxt Fast (`examples/voxt-fast`)

The example is licensed under the Apache License 2.0 (`examples/voxt-fast/LICENSE`). Its `NOTICE` files list the copied and ported code in detail.

### Code in this repository

| Path | Origin | License |
|---|---|---|
| `voxt/voxt.patch`, `voxt/overlay/` | Changes to Voxt from [SGLang-Omni](https://github.com/sgl-project/sglang-omni) commit `8b81cda3`, directory `Voxt/` | Apache-2.0 |
| `engines/asr/src/{tokenizer,prompt,text}.*` | Ported from SGLang-Omni's native runtime | Apache-2.0 |
| `engines/asr/kernels/{dec_fuse,dec_gemv,dec_ops,dec_prefill,dec_qmv_wide,enc_fft,enc_ln}.metal` | Contain ports of [MLX](https://github.com/ml-explore/mlx) 0.32.3 Metal kernels, Copyright Apple Inc. | MIT (ported parts) |
| `engines/asr/kernels/third_party/mlx/LICENSE` | MLX license; `build.sh` downloads MLX's Metal kernel headers next to it | MIT |
| `engines/llm/Sources/VoxtLLMEngine/VoxtReplica/` | Copied from Voxt (two files modified) | Apache-2.0 |
| `engines/llm/patches/` | Changes to [mlx-swift](https://github.com/ml-explore/mlx-swift) and [mlx-swift-lm](https://github.com/ml-explore/mlx-swift-lm) (MIT), which `scripts/build.sh` downloads and patches | Apache-2.0 |

### Downloaded at build time and included in the built app

`scripts/build-app.sh` downloads the following and builds them into `Voxt Fast.app`. It copies their license texts into `Voxt Fast.app/Contents/Resources/Licenses/`.

| Component | Version | License |
|---|---|---|
| [SGLang-Omni](https://github.com/sgl-project/sglang-omni): Voxt and the native runtime | `8b81cda3` | Apache-2.0 |
| [MLX](https://github.com/ml-explore/mlx) (in the runtime and the recognition engine) | 0.32.3 kernels; the runtime uses the version pinned by SGLang-Omni | MIT |
| [nlohmann/json](https://github.com/nlohmann/json), [civetweb](https://github.com/civetweb/civetweb) (runtime) | 3.11.3, 1.16 | MIT |
| [PCRE2](https://github.com/PCRE2Project/pcre2) (runtime) | 10.44 | BSD-3-Clause with the PCRE2 exception |
| [OmniVAD-Kit](https://github.com/lifeiteng/OmniVAD-Kit) (shipped inside Voxt's source) | `085c1344` | Apache-2.0 |
| [mlx-swift](https://github.com/ml-explore/mlx-swift), [mlx-swift-lm](https://github.com/ml-explore/mlx-swift-lm) | 0.31.6, `c6446cf7` | MIT |
| [llama.swift](https://github.com/mattt/llama.swift) ([llama.cpp](https://github.com/ggml-org/llama.cpp)) | 2.10549.0 | MIT |
| [Sparkle](https://github.com/sparkle-project/Sparkle) (embedded by Voxt; updates are turned off in Voxt Fast) | 2.10.0 | MIT, with the licenses of its bundled components |
| [GRDB.swift](https://github.com/groue/GRDB.swift), [SwiftSoup](https://github.com/scinfu/SwiftSoup), [yyjson](https://github.com/ibireme/yyjson), [EventSource](https://github.com/mattt/EventSource), [FaviconFinder](https://github.com/will-lumley/FaviconFinder), [PermissionFlow](https://github.com/jaywcjlove/PermissionFlow) | 7.11.1, 2.13.9, 0.12.0, 1.5.1, 5.1.5, 2.11.2 | MIT |
| [swift-transformers](https://github.com/huggingface/swift-transformers), [swift-huggingface](https://github.com/huggingface/swift-huggingface), [swift-jinja](https://github.com/huggingface/swift-jinja) | 1.3.4, 0.10.2, 2.5.1 | Apache-2.0 |
| [swift-collections](https://github.com/apple/swift-collections), [swift-numerics](https://github.com/apple/swift-numerics), [swift-argument-parser](https://github.com/apple/swift-argument-parser), [swift-log](https://github.com/apple/swift-log), [swift-crypto](https://github.com/apple/swift-crypto), [swift-asn1](https://github.com/apple/swift-asn1), [swift-syntax](https://github.com/swiftlang/swift-syntax) | 1.6.0, 1.1.1, 1.8.2, 1.15.1, 4.5.2, 1.7.3, 603.0.2 | Apache-2.0 |

The Swift package versions are those pinned in Voxt's `Package.resolved` and in `engines/llm/Package.resolved`.
