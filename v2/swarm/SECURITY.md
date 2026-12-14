# Security Policy

SoL-Pi Swarm runs coding agents that edit files and execute shell commands. Without isolation, they run with the filesystem, process and network permissions of the user who starts the run. Only `isolation.mode = "bubblewrap"` (Linux) adds a sandbox around each agent.

## Sensitive behavior

- **Agents run commands.** The coordinator and the workers run the shell commands their models request, in the run's work lines. Use a disposable machine for tasks or repositories you do not trust.
- **Bubblewrap isolation.** Each agent runs in fresh namespaces that see the run directory and, read-only, the tool installations (Pi, Node, Python, git, SoL-Pi). There is no network except the model gateway, unless `isolation.share_network = true`. Bubblewrap separates the agents from your machine, not from each other: every agent can read and write the run directory, including the other agents' work lines, the gateway ledger and the version files. The supervisor's version rules and the gateway's per-role model checks guard against mistakes, not against a hostile agent.
- **Check and scoring commands.** `task.check` (when a version is accepted) and `evaluation.command` run in the supervisor on your machine, outside any sandbox, on code the agents wrote: a test suite or scorer executes that code with your permissions. Bubblewrap therefore does not contain a task that has a check command or a scorer. The check of a merge runs in the coordinator's command instead, inside the coordinator's sandbox when isolation is on. A tree that changes the files listed in `task.protected`, or the script the check or scoring command runs, is refused before either command runs, so the agents cannot change how their work is measured.
- **Provider keys.** Keys are read only from the key files named in the configuration; the installer writes them with mode 600. Agents are never given a key: the run-local gateway gives each agent turn a token that is valid only while that turn is active, checks the token and the requested model, and forwards the request with the real key. Without isolation, an agent runs as your user and could still read the key files directly.
- **Gateway and dashboard.** Both listen on `127.0.0.1` only; the gateway also serves a Unix socket in a private directory (mode 700) for the bubblewrap bridge. The dashboard is read-only.
- **Usage ledger.** `control/usage.sqlite` records models, token counts and costs, and the gateway tokens issued during the run. It holds no prompt, response content or provider key.
- **Data sent to providers.** The task statement, your code, the agents' tool output and the shared evidence are sent to the configured model providers.
- **Run directories.** A run directory holds a copy of your project, including git-ignored files, plus the agents' full sessions and logs. Treat it as being as sensitive as your code. Runs are not deleted automatically.
- **Project configuration.** A project's `swarm.toml` sets the check and scoring commands, which the swarm runs. Run only projects whose configuration you trust. A project file cannot set `[providers]`, `[runtime]` or `[isolation]`; those come only from your user configuration and the command line.

## Known limitations

- **Git commands on the run directory.** The supervisor runs git on your machine in the run directory (to commit lines, record versions and export). Under bubblewrap the agents can write that directory, including the repositories' `.git/config` and `.gitattributes`. The supervisor turns off hooks and the file-system monitor for its own git commands, but a configured filter driver would still run on your machine. When the task has a check command or a scorer this adds nothing, because those already run the agents' code on your machine; without either, it is the main way out of the sandbox.
- **Gateway tokens on the command line.** With bubblewrap, each agent's gateway token is passed with `bwrap --setenv`, so it appears in that process's command line, which other users of a shared machine can read. The token is valid only during the agent's turn and only for the run-local gateway.
- **Resume after a crash.** `resume` restarts the supervisor but does not stop agent processes that outlived the old supervisor, release lines left mid-seed, or remove stale git lock files. Check `sol-pi-swarm status` and the work lines after resuming a run whose supervisor was killed.

## Reporting a vulnerability

Use the repository's GitHub Security Advisories page to submit a private report. Do not open a public issue for a suspected vulnerability.

Include the affected commit or version, the configuration, the impact, reproduction steps, and any available mitigation. Reports about Pi itself should be sent to the upstream Pi project.
