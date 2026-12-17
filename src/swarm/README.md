<p align="center">
  <img src="assets/sol-pi-v2-hero.png" width="100%" alt="SoL-Pi v2: Agent Swarm and Model Switch for Efficient Long-Horizon Agents. A transit map: the coordinator at the center, worker lines that change from the frontier model to a cheaper model, and a line to the solution." />
</p>

# ⚡ SoL-Pi Swarm: Coordinator-Led Agent Teams for Long Coding Tasks

<p align="center">
  <a href="https://nvlabs.github.io/SoL-Pi/v2/"><img src="https://img.shields.io/badge/Blog-SoL--Pi%20v2-76B900" alt="SoL-Pi v2 blog post" /></a>
  <a href="#getting-started"><img src="https://img.shields.io/badge/Getting%20Started-Install-76B900" alt="Getting Started" /></a>
  <a href="docs/configuration.md"><img src="https://img.shields.io/badge/Docs-Configuration-555555" alt="Configuration" /></a>
  <a href="../../README.md"><img src="https://img.shields.io/badge/Built%20on-SoL--Pi-555555" alt="Built on SoL-Pi" /></a>
  <a href="../../LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" /></a>
</p>

> [!NOTE]
> SoL-Pi Swarm is the Agent Swarm of [SoL-Pi v2](https://nvlabs.github.io/SoL-Pi/v2/), called Ultra mode in the blog post. Its workers run in [Pi](https://github.com/earendil-works/pi) with the [SoL-Pi](../../README.md) extension of this repository. It is not an official distribution of Pi.

## 💡 TL;DR

**A team of coding agents that matches Codex at its `ultra` setting, for less.**

One coordinator agent plans a long software task, creates as many workers as it finds useful, gives each a sub-task in its own git work line, and merges what holds up. Workers share findings while they work, and each one hands the routine rest of its sub-task to a cheaper model in the same session. On all 51 EdgeBench tasks, SoL-Pi Swarm scored **73.03 at $26.77 per task**, against 72.00 at $28.67 for Codex CLI at `ultra` and 67.18 at $81.67 for Claude Code at `ultracode`.

You point it at a project directory and describe the task. The result comes back as a new branch in your repository; your current branch and working tree are never touched.

## Results

<p align="center">
  <img src="assets/swarm-score.svg" width="49%" alt="EdgeBench mean score over 51 tasks: Claude Code at ultracode 67.18, Codex CLI at ultra 72.00, SoL-Pi Swarm 73.03" />
  <img src="assets/swarm-cost.svg" width="49%" alt="EdgeBench cost per task: Claude Code at ultracode $81.67, Codex CLI at ultra $28.67, SoL-Pi Swarm $26.77" />
</p>

| Agent | Models | Mean score | Cost per task |
|---|---|---:|---:|
| **SoL-Pi Swarm** (default configuration) | Claude Opus 5.5 (high) coordinator; GPT-6.1 Sol (xhigh) workers, handing off to GPT-6 Luna | **73.03** | **$26.77** |
| Codex CLI, `ultra` | GPT-6.1 Sol | 72.00 | $28.67 |
| Claude Code, `ultracode` | Claude Opus 5.5 (xhigh) | 67.18 | $81.67 |

All 51 EdgeBench tasks, one run per task. Codex and the swarm ran at the same time on the same cluster; their score difference, +1.03, is within run-to-run noise (p = 0.88), and the swarm cost less on 39 of the 51 tasks. Claude Code ran the same tasks later on the same cluster; the swarm cost less on 50 of the 51. Costs apply the official API list prices of Anthropic and OpenAI to the token counts recorded for each request; they are not invoices.

The swarm also works when no frontier model writes the code. With Claude Opus 5.5 coordinating and every worker on DeepSeek V4.1 Flash, it cut the live-caption lag of a macOS dictation app 4–5 times and its clean-up time 5.5–7.9 times without changing the output; the app, Voxt Fast, and its source are in [examples/voxt-fast](../../examples/voxt-fast/). Setup, ablations and both case studies are in the [blog post](https://nvlabs.github.io/SoL-Pi/v2/#agent-swarm-against-codex-at-ultra).

## How It Works

<p align="center">
  <img src="assets/architecture.png" width="100%" alt="A coordinator on Claude Opus 5.5 sends briefs to up to 20 workers in groups and receives compact reports; every report goes to a shared evidence store; inside each worker, one session moves from GPT-6.1 Sol to GPT-6 Luna once a judge finds the rest routine; only accepted changes reach the solution" />
</p>

The coordinator keeps the decisions about the search in one place and reads compact reports instead of full transcripts. The workers do the execution, each in its own context and working directory.

| Part | What it does |
|---|---|
| **Coordinator** | Plans the work, creates, groups and releases workers (up to 20), writes each brief, reviews reports, merges work lines, and can edit code itself. Runs Claude Opus 5.5 in Pi by default. |
| **Workers** | Each runs one sub-task at a time in Pi with SoL-Pi, on its own branch or on a line it shares with others. A turn ends when the worker reports or reaches the task's time allowance. |
| **Sharing** | A note reaches a named worker, or else the sender's group (the whole team when the sender is in no group). New findings, reports and notes are pushed to a working worker every 30 seconds. Every report enters a shared evidence store that any worker can search and cite. |
| **Model handoff** | From a sub-task's 10th model call on, a judge reads the worker's trajectory every 10 calls. Once it finds the rest routine, the worker switches in place from GPT-6.1 Sol to GPT-6 Luna and stays there; hard decisions go to the coordinator. |
| **Versions** | Only the supervisor records versions, and the final audit checks the recorded history. Without a scorer, the coordinator records a version with `accept`, gated by your check command; with a scorer, it promotes a candidate that beats the current best. |
| **Model gateway** | A run-local gateway holds the provider keys, gives each agent turn a short-lived token, forwards its requests and records token usage and cost. |

The swarm follows four rules:

- **Your branch stays as it is.** Results arrive as new branches; nothing is checked out or rewritten in your working tree.
- **Agents are never given a provider key.** Each turn gets a short-lived gateway token instead; with bubblewrap isolation, agents cannot reach the key files, nor the internet unless `isolation.share_network` is set.
- **Versions are gated.** Without a scorer, `accept` records a version only after your check command passes; with a scorer, only a candidate that beats the best score is promoted.
- **Evidence keeps its source.** Reports carry their provenance, and workers cite the reports they used.

More: [docs/architecture.md](docs/architecture.md).

## Technical Details

Read the [SoL-Pi v2 blog post](https://nvlabs.github.io/SoL-Pi/v2/#agent-swarm) for the design of the swarm, why the model handoff belongs inside each worker, the ablations behind the defaults, and the full results.

## Getting Started

### Requirements

- macOS or Linux
- Python 3.11 or newer, Node.js 22.19 or newer, and git
- An OpenAI API key and an Anthropic API key. One endpoint that serves both APIs under one key also works; see [Using a gateway that serves both APIs](docs/configuration.md#using-a-gateway-that-serves-both-apis).

### Install

```bash
git clone https://github.com/NVlabs/SoL-Pi.git
cd SoL-Pi/src/swarm
./install.sh            # asks a few questions; ./install.sh --help lists the flags
```

The installer:

1. puts the `sol-pi-swarm` command in `~/.local/bin` (and tells you if that directory is not on your `PATH`); it runs the code from this checkout, so keep the checkout in place;
2. installs Pi 1.3.0 under `~/.local/share/sol-pi-swarm`; the workers load SoL-Pi from this checkout;
3. stores each API key only in its key file, mode 600 (by default `~/.config/sol-pi-swarm/openai.key` and `anthropic.key`);
4. writes `~/.config/sol-pi-swarm/config.toml`;
5. runs `sol-pi-swarm doctor`, which makes one short call to every model a run will use, the handoff judge included (with a key file still empty, it checks only the tools).

### Run a task

```bash
cd my-project                 # a git repository (other directories work too)
sol-pi-swarm init             # writes swarm.toml and TASK.md templates
$EDITOR TASK.md               # describe the task and how success is judged
sol-pi-swarm run --time 1h
```

`run` prepares a run directory, checks readiness, and runs the team in the foreground with a status line every minute. Ctrl-C stops early and keeps what was recorded. Add `--detach` to run in the background, then follow it with `sol-pi-swarm status` or the dashboard at <http://127.0.0.1:8890/>.

When the time is up, you get:

- branch `swarm/<run-id>` in your repository, with one commit per recorded version (when a version was recorded);
- branch `swarm/<run-id>-trunk`, with the shared work line as it was at the end (when it changed);
- `RESULT.md`, patches and a final audit in the run directory.

The branches need the project directory to be the root of a git repository. For any other directory, the last recorded version is written to `RESULT/` in the run directory instead.

## Writing a Task

The task statement is all the agents know about your goals. State the acceptance criteria and the rules: files that must not change, interfaces to keep, tools that are unavailable.

`swarm.toml` in the project directory sets the rest; every key is optional:

```toml
[task]
statement = "TASK.md"          # what to achieve and how success is judged
time_limit = "2h"
check = "pytest -q"            # must pass before `accept` records a version, and after each merge
protected = ["tests/"]         # files the agents may not change; a tree that changes them is never checked or scored

[evaluation]                   # optional scorer
command = "./score.sh"
direction = "maximize"         # or "minimize"
timeout = "10m"
parallel = 4

[team]
max_workers = 8                # an upper bound; the coordinator decides how many to create
```

Most real tasks have no automatic grader; `check` then gates every recorded version and every merge, and without either the coordinator decides from the workers' evidence. `protected` lists the files the check and the scorer depend on (tests, scorer, data); the script that the `check` or `evaluation` command runs, such as `score.py` in `python3 score.py`, is protected without being listed (its other arguments are not). A candidate or version that changes a protected file is refused, so the agents cannot pass or win by changing how their work is measured. When a task has a scorer, the command runs in a fresh copy of each candidate, and its last output line is a number or a JSON object such as `{"score": 12.5, "valid": true, "summary": "...", "feedback": "..."}`. The full contract is in [docs/configuration.md](docs/configuration.md#evaluation-optional).

## Configuration

Built-in defaults live in [sol_pi_swarm/defaults/config.toml](sol_pi_swarm/defaults/config.toml). `~/.config/sol-pi-swarm/config.toml` overrides them, a project's `swarm.toml` overrides both, and command-line flags override everything. `swarm.toml` cannot set `[providers]`, `[runtime]` or `[isolation]`, so a cloned repository cannot redirect your keys or choose the agent programs.

- **Models and providers.** Each model names its provider, model ID, API (`openai-responses` or `anthropic-messages`), context window, output limit, thinking levels and prices. Each provider has a base URL, a key file and an auth style.
- **Model handoff** is on by default. `worker.model_handoff.enabled = false` keeps every sub-task on the worker model; the judge can be any configured model on either API.
- **SoL-Pi** is on by default. `--no-sol-pi` runs the workers on plain Pi.
- **Optional features**: a Codex CLI coordinator, per-task model choice by the coordinator, and a single-agent mode.

[docs/configuration.md](docs/configuration.md) lists every key.

## Commands

| Command | What it does |
|---|---|
| `sol-pi-swarm init [DIR]` | Write `swarm.toml` and `TASK.md` templates |
| `sol-pi-swarm run [DIR]` | Prepare, check readiness, run, audit and export |
| `sol-pi-swarm status [RUN]` | Show progress, recent events and the dashboard URL (latest run by default) |
| `sol-pi-swarm stop [RUN]` | Stop a run; recorded versions are kept and exported |
| `sol-pi-swarm resume RUN` | Restart the supervisor of an interrupted run before its deadline; after the deadline, audit and export what it recorded |
| `sol-pi-swarm dashboard [RUN]` | Serve the dashboard of any run, including finished ones |
| `sol-pi-swarm doctor [DIR]` | Check tools, keys and every model a run will use |
| `sol-pi-swarm list` | List runs |

Useful `run` flags: `--time`, `--task`, `--check`, `--score-cmd`, `--max-workers`, `--no-sol-pi`, `--isolation`, `--detach`, `--no-export`.

## Storage and Security

Runs live under `~/.local/share/sol-pi-swarm/runs/<run-id>/` (`--runs-dir` or `SOL_PI_SWARM_RUNS` to change). A run directory holds a copy of your project, the agents' sessions and logs, the evidence store, the scorer and check output, and the results; treat it as being as sensitive as your code. See [Run directory](docs/architecture.md#run-directory) for the layout.

- **Keys.** API keys are read only from their key files and are never passed to an agent. The gateway listens on `127.0.0.1` and on a Unix socket in a private directory (mode 700), accepts only the tokens it issued for active agent turns, and records usage without prompts, responses or provider keys. Without isolation, an agent runs as your user and could still read the key files itself.
- **What leaves your machine.** The task statement, your code, and the agents' tool output are sent to the configured model providers.
- **What agents can do.** Agents edit files and run shell commands. With the default `isolation.mode = "none"`, they run as ordinary processes with your user's permissions. On Linux, `isolation.mode = "bubblewrap"` runs each agent in fresh namespaces that see only the run directory and the tools, with no network except the gateway.
- **Check and scoring commands run outside the sandbox.** The supervisor runs them on your machine, on code the agents wrote, so bubblewrap does not contain a task that has a check command or a scorer. The check of a merge runs in the coordinator's command, inside the coordinator's sandbox when isolation is on. Isolation also does not separate the agents of one run from each other. Use a disposable machine for untrusted tasks.
- **Dashboard.** It is read-only and listens on `127.0.0.1` only.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Documentation

| Document | Purpose |
|---|---|
| [Architecture](docs/architecture.md) | Processes, run directory, turn lifecycle, sharing, results, how the coordinator organizes work |
| [Configuration](docs/configuration.md) | Every key: task, evaluation, team, roles, model handoff, providers, models, runtimes, isolation |
| [Security](SECURITY.md) | Keys, data sent to providers, agent permissions, vulnerability reports |
| [Contributing](CONTRIBUTING.md) | What a pull request needs |

## Development

The package uses only the Python standard library.

```bash
python3 -m unittest discover -s tests          # about 370 tests, about 3 minutes
node --test tests/*.mjs
```

No test calls a real model. `tests/fake_pi.py` stands in for Pi, and local HTTP servers stand in for the providers, including servers that check requests the way the OpenAI and Anthropic APIs do. Tests of the real bubblewrap sandbox run only on Linux with `bwrap`.

## Limitations

- Tested with Pi 1.3.0; other Pi versions are untested.
- Git submodules inside the project are not handled.
- Git-ignored files (dependencies, data) are copied into every work line, and large files are hard-linked. Very large ignored trees slow down each new line; `--no-ignored` skips them.
- `bubblewrap` mode needs `bwrap` and unprivileged user namespaces on the machine that runs the agents; on a cluster, that is the compute node.

## Project Status

SoL-Pi Swarm is developed and maintained by NVIDIA as part of SoL-Pi v2. We welcome tested pull requests; see [CONTRIBUTING.md](CONTRIBUTING.md).

## Acknowledgements

SoL-Pi Swarm runs its agents in [Pi](https://github.com/earendil-works/pi) and builds on the [SoL-Pi](../../README.md) extension in this repository. Pi remains an independent upstream project and is not vendored into this repository.

## License

SoL-Pi Swarm is released under the [MIT License](../../LICENSE). The example in [`examples/voxt-fast`](../../examples/voxt-fast/) is released under the [Apache License 2.0](../../examples/voxt-fast/LICENSE) because it modifies Voxt; see [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md).
