# Configuration reference

Layers, later ones win: built-in defaults (`sol_pi_swarm/defaults/config.toml`) → user config
(`~/.config/sol-pi-swarm/config.toml`, or `$SOL_PI_SWARM_CONFIG`) → the project's `swarm.toml` →
command-line flags. The resolved result is written to the run directory as `run.json`.
A project's `swarm.toml` may set every section except `[providers]`, `[runtime]` and `[isolation]`: where model
requests and keys go, which programs run as the agents, and the sandbox come only from the user config or flags,
so running `sol-pi-swarm run` or `doctor` in a cloned repository cannot redirect your keys or run its own agent binary.
Durations accept seconds or text such as `45s`, `30m`, `2h`, `1h30m`.

## `[task]`

| Key | Default | Meaning |
|---|---|---|
| `statement` | `TASK.md` | Task statement file, relative to the project (`--task` overrides with a file or text) |
| `time_limit` | `2h` | Research window; the run stops at this deadline |
| `check` | none | Command that must pass before `accept` and after every `merge` (runs in a fresh copy) |
| `check_timeout` | `10m` | Limit for one check |
| `protected` | `[]` | Files and directories the agents may not change, e.g. `["tests/", "data/"]` (see below) |
| `guidance` | generated | Advice to the coordinator on team size; replaces the default CPU-based text |
| `skills` | `[]` | Directories with a `SKILL.md`, copied into the run and passed to every agent with `--skill` |

**Protected files.** The check and the scorer are files of your project too, so an agent could pass a
check or win a score by editing the tests, the scorer or its data instead of the solution. Before a check
or a score runs, the supervisor compares the tree with the imported project: when the tree changes a path
in `protected`, or the script that the `check` or `evaluation` command runs (`score.py` for
`python3 score.py`, `score.sh` for `./score.sh`; the command's other arguments are not included, since they
are often the agents' own output), the command does not run. The check fails, or the candidate is recorded as incorrect, with
the changed files in its feedback, so no version can change them. The final audit checks every recorded
version again (`protected_files_unchanged`). Git-ignored files are not covered.

## `[evaluation]` (optional)

| Key | Default | Meaning |
|---|---|---|
| `command` | — | Scoring command; its presence enables `submit` / `promote` instead of `accept` |
| `direction` | `maximize` | `maximize` or `minimize` |
| `timeout` | `10m` | Limit for one scoring run |
| `parallel` | `4` | Scoring runs at the same time |

The command runs in a fresh copy of the candidate: the committed work line plus your git-ignored files
such as dependencies. The last line it prints is either a number or a JSON object
`{"score": 12.5, "valid": true, "summary": "...", "feedback": "..."}`. A non-zero exit or an invalid last
line makes the candidate invalid. Standard error is merged into the output and only the first 4 MiB are kept,
so print the score line last and keep logs short or send them to a file. Scores are taken as reported; make the scorer deterministic or average
repeated measurements yourself. Summary and feedback reach the agents whole, so the scorer decides how
much detail they see.

A scorer that exits with status 75 reports a temporary failure (it could not measure now, e.g. a remote
judge was unreachable): nothing is recorded for that candidate and the submitter is told to submit again.

## `[team]`

| Key | Default | Meaning |
|---|---|---|
| `mode` | `swarm` | `swarm`, or `single` (needs `features.single_mode`) |
| `max_workers` | `20` | Workers the coordinator may create (upper bound) |
| `max_concurrent` | `max_workers` | Worker turns running at once |
| `shared_line_limit` | `4` | Actors that may share one work line |
| `task_models` | `[]` | Model keys the coordinator may pick per task (needs `features.task_models`) |
| `task_models_session` | `separate` | `shared`: a worker keeps one native session across the models it is given (the model switches in place, so it continues its own earlier work); `separate`: one session per model. `shared` needs task models with one api |
| `task_model_fields` | `["context", "tools", "model"]` | Which per-task fields dispatch accepts; `["model"]` lets the coordinator choose only the model |
| `knowledge_scope` | `team` | `team`: findings are visible to every worker, and a note reaches the sender's group or, without a group, the whole team (a targeted note may go to anyone); `group`: findings and notes stay inside a worker's group |
| `shared_evidence` | `team` | `team`: every worker can search, unfold and cite every report in shared evidence and receives teammates' reports in pushed updates; `own`: a worker reads only its own reports and the coordinator reads all (for ablations) |
| `worker_notes` | `true` | `false`: workers cannot send notes to each other (for ablations); reports, the coordinator's assignments and summary are unchanged |
| `push_updates` | `true` | Every 30 s, push teammates' notes, findings, scored candidates and reports, a new team best and coordinator summary updates to a working worker: they are appended to the result of its next tool call ([details](architecture.md#what-workers-share-while-they-work)) |

## Roles

```toml
[coordinator]
runtime = "pi"        # or "codex" (needs features.codex_coordinator and a Responses model)
model = "opus"
thinking = "high"

[worker]
runtime = "pi"
model = "sol"
thinking = "xhigh"

[reducer]
model = "sol"         # SoL-Pi's evidence-preserving reducer
```

### Model handoff within a task

On by default with the values below (the configuration of the published results); `enabled = false` turns it off.
`upgrade_to` and `upgrade_thinking` are optional and unset by default.

```toml
[worker.model_handoff]
enabled = true
to = "luna"                    # cheaper model that continues the task (same api as worker.model)
thinking = "xhigh"             # its thinking level (default: worker.thinking)
judge = "luna"                 # model that decides when (default: `to`; either API)
judge_thinking = "high"
min_calls = 10                 # first judgment at this many model calls in the task
every_calls = 10               # judge again after this many further model calls
downgrade = true               # false: no judge, tasks stay on their starting model unless escalated
# upgrade_to = "sol"           # optional: escalate a stuck task to this model (same api as worker.model)
# upgrade_thinking = "xhigh"   # its thinking level (default: worker.thinking)
```

Every task starts on `worker.model`. From the task's `min_calls`-th model call on, the supervisor asks the judge every
`every_calls` calls whether the rest of the task is low enough in reasoning density for the cheaper model. The judge
reads the task and the worker's recent trajectory; scored results of the task, if any, are shown as context but do not
gate the judgment, so the mechanism behaves the same with or without a scorer. On approval the worker's Pi switches
the model in place at its next turn end (`pi.setModel`, recorded as a `model_change` entry), so the
cheaper model continues the same session, with the full history, in the same work line. The switch is
one-way within a task; the next task starts on `worker.model` again.

With `upgrade_to`, the supervisor also watches the trajectory while a task runs on any other model (from the
downgrade on, or from the start when the task starts on the cheaper model) and escalates once, in place, when the
worker looks stuck: one command failed 4 times with no success of it in between; 6 of the last 10 tool calls failed;
one identical tool call 3 times among the last 15 with no file changed; or no file change or commit for 10 minutes
over at least 20 model calls. The escalated model keeps the task to its end (events `model_upgrade_*`). A Luna-first
team is `worker.model = "luna"` with `downgrade = false` and `upgrade_to = "sol"`. Judgments, decisions, switches and
per-model call counts are written to `events.jsonl` (`model_handoff_*`); the judge's own requests are
accounted as role `model_judge` in the usage ledger, and the readiness checks before a run as role `preflight`.

With per-task models (`team.task_models`), a task starts on the model the coordinator chose and the judge counts that model's calls; a task that starts on the handoff target is not judged. When either feature is on, the coordinator's observe shows each active task's model and task reports carry the models used, e.g. `sol`, `sol→luna@20` (moved after 20 calls) or `sol→luna@20→sol@12`; the supervisor keeps this in `control/task-models.json`.

## Providers and models

The defaults call the OpenAI API for GPT-6.1-Sol and GPT-6-Luna and the Anthropic API for Claude
Opus 5.5, each with its own key file:

```toml
[providers.openai]
base_url = "https://api.openai.com/v1"             # requests go to base_url + /responses
key_file = "~/.config/sol-pi-swarm/openai.key"     # one line; read only by the gateway
auth = "bearer"                                    # Authorization: Bearer <key>

[providers.anthropic]
base_url = "https://api.anthropic.com/v1"          # requests go to base_url + /messages
key_file = "~/.config/sol-pi-swarm/anthropic.key"
auth = "x-api-key"                                 # x-api-key: <key>, as the Anthropic API expects

[models.sol]
provider = "openai"
id = "gpt-6.1-sol"                   # the provider's model ID
api = "openai-responses"             # or "anthropic-messages"
context_window = 272000              # declared to the runtime (decides compaction)
max_output_tokens = 128000
input = ["text", "image"]
reasoning = true
thinking_levels = { xhigh = "xhigh", max = "max", minimal = "low", off = "low" }   # false = unsupported
thinking = "xhigh"                   # optional: level used when picked as a task model
compat = {}                          # optional: passed to Pi as-is
price = { input = 2, output = 10, cache_read = 0.1, cache_write = 2.5 }            # USD per million tokens
price_tiers = [{ input_tokens_above = 272000, input = 4, output = 15, cache_read = 0.2, cache_write = 5 }]
```

`price.cache_write_1h` prices Anthropic 1-hour cache writes. A model without `price` is metered
but reported as unpriced. The default prices are the providers' list prices; costs in reports are
token usage times these prices, not invoices.

For Messages requests the gateway adds `anthropic-version: 2023-06-01`, passes the client's
`anthropic-beta` header through, and sets the cache TTL of every existing `cache_control` block to
`gateway.anthropic_cache_ttl`.

### Using a gateway that serves both APIs

An endpoint that serves the OpenAI Responses API (`/responses`, and `/responses/compact` for Codex
compaction) and the Anthropic Messages API (`/messages`) under one base URL can replace both
providers. Point the models at it in your user config and use the gateway's own model IDs:

```toml
# ~/.config/sol-pi-swarm/config.toml
[providers.gateway]
base_url = "https://llm-gateway.example.com/v1"
key_file = "~/.config/sol-pi-swarm/gateway.key"
auth = "bearer"                      # or "x-api-key", whichever the gateway expects

[models.opus]
provider = "gateway"
id = "<gateway ID of Claude Opus 5.5>"

[models.sol]
provider = "gateway"
id = "<gateway ID of GPT-6.1-Sol>"

[models.luna]
provider = "gateway"
id = "<gateway ID of GPT-6-Luna>"
```

`./install.sh --openai-base-url URL --anthropic-base-url URL` writes the provider part for you
when only the base URLs differ from the defaults.

## Runtimes, isolation and the rest

| Key | Default | Meaning |
|---|---|---|
| `runtime.pi.executable` | `pi` | Pi CLI |
| `runtime.pi.sol_pi` | `true` | Load SoL-Pi into workers (`--no-sol-pi` for one run) |
| `runtime.pi.sol_pi_path` | `~/.local/share/sol-pi-swarm/sol-pi` | SoL-Pi checkout |
| `runtime.codex.executable` | `codex` | Codex CLI (Codex coordinator only) |
| `runtime.codex.auto_compact_tokens` | `128000` | Codex context compaction threshold |
| `isolation.mode` | `none` | `none` or `bubblewrap` (Linux) |
| `isolation.share_network` | `false` | Give sandboxed agents the host network |
| `isolation.readonly_paths` | `[]` | Extra read-only mounts inside sandboxes |
| `isolation.writable_paths` | `[]` | Extra writable mounts (directories outside the run), e.g. a toolchain cache a build writes to |
| `isolation.environment` | `{}` | Extra environment variables inside sandboxes; a `PATH` set here comes first inside the sandbox |
| `gateway.anthropic_cache_ttl` | `1h` | Cache TTL set on Messages requests (`1h` or `5m`) |
| `dashboard.port` | `8890` | Dashboard port; `0` disables it; a busy port falls back to a free one |
| `features.codex_coordinator` | `false` | Allow `coordinator.runtime = "codex"` |
| `features.task_models` | `false` | Allow `team.task_models` |
| `features.single_mode` | `false` | Allow `team.mode = "single"` |

## Environment variables

`SOL_PI_SWARM_CONFIG` (user config path), `SOL_PI_SWARM_RUNS` (runs directory),
`SOL_PI_SWARM_HOME` (install prefix for `install.sh`). A scorer runs with `SOL_PI_SWARM_RUN` set
to the run directory.
