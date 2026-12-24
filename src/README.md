# SoL-Pi components

## SoL-Pi v1

[`sol-pi/`](sol-pi/) contains the standalone Pi extension. Install it with `pi install git:github.com/NVlabs/SoL-Pi`.
See the [repository README](../README.md#sol-pi-v1) for configuration.

## SoL-Pi v2

SoL-Pi v2 hands routine work from a strong model to a cheaper model on the same API. A judge approves each hand-off
and decides when the strong model takes the work back, and a short note replaces the cheap model's stint in the strong
model's context. The same design ships for three hosts:

| Folder | Host | Strong → cheap | Start here |
|---|---|---|---|
| [model-switch/pi](model-switch/pi/README.md) | Pi 1.2.0, as an extension | GPT-6.1 Sol → GPT-6 Luna; Claude Opus 5.5 → Claude Haiku 5.5 | `./install.sh pi` |
| [model-switch/codex](model-switch/codex/README.md) | Codex CLI, through a local proxy | GPT-6.1 Sol → GPT-6 Luna | `./install.sh codex`, then `codex-solpi` |
| [model-switch/claude-code](model-switch/claude-code/README.md) | Claude Code, through a local proxy | Claude Opus 5.5 → Claude Haiku 5.5 and Claude Sonnet 5.5 | `./install.sh claude-code`, then `claude-solpi` |

Run `./install.sh <component>` from the repository root of a checkout (`./install.sh --help`).

Each of these READMEs gives the configuration, the measured results with their basis and limits, and the known
limitations. The measured savings reflect the gateway rates used in the evaluation. End-to-end testing on the official
OpenAI and Anthropic APIs is still outstanding. The code here includes review fixes made after the measured versions;
they have not been re-measured.

Ultra mode is [SoL-Pi Swarm](swarm/README.md): a Claude Opus 5.5 coordinator and up to 20 Pi 1.3.0 workers on GPT-6.1 Sol,
each handing off to GPT-6 Luna in its own session. Start with `./install.sh swarm`. Its README prices the measured
tokens at the official API list prices.

## SoL-Studio

[SoL-Studio](studio/README.md) is a local MCP server for Codex CLI, Claude Code and Pi. It links several skills or engine
steps in one tool call. Run `./install.sh studio` from the repository root.

## Tests

The tests use mocks and make no model calls.

```sh
(cd src/model-switch/pi && node --test test/*.test.js)
(cd src/model-switch/codex && python3 -m unittest discover -v)
(cd src/model-switch/claude-code && python3 test_ccsave.py)
(cd src/swarm && python3 -m unittest discover -s tests && node --test tests/*.mjs)
(cd src/studio && . .venv/bin/activate && python3 tests/check_connection.py && python3 -m unittest discover -s tests -p test_discovery.py)
```
