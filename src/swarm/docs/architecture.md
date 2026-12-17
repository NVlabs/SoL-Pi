# Architecture

## Processes

`sol-pi-swarm run` is one Python process, the **supervisor**. It owns the clock and starts every
agent turn as a child process:

```text
sol-pi-swarm run
├── model gateway (thread)          127.0.0.1:<port>  + Unix socket for sandboxes
├── scoring relay (thread)          Unix socket; only when the task has a scorer
├── version service (thread)        performs the coordinator's accept / promote requests
├── dashboard (thread)              127.0.0.1:8890, read-only
├── coordinator loop (thread) ──▶  pi … --print   (one process per turn, same session)
└── worker loops (one thread each) ──▶ pi … --print   (one process per task)
```

Agents talk to the harness only through two controllers in the run directory:
`python3 RUN/harness/coordinator_cli.py OPERATION --json '{…}'` for the coordinator and
`python3 RUN/harness/swarm.py COMMAND …` for workers. Both read and write the run's SQLite
database (`control/research.sqlite`) under a file lock; there is no other service.

## Run directory

| Path | Contents |
|---|---|
| `run.json` | Resolved configuration, read-only |
| `TASK.md` | The task statement |
| `harness/` | A copy of the package the agents' controllers run from |
| `main/` | Git repository: the imported project plus one commit per recorded version (branch `swarm/<run-id>`) |
| `lines/trunk`, `lines/<name>` | Work lines (git worktrees of trunk's repository) |
| `worker-template/` | Git-ignored files of the project, seeded into every new line |
| `control/` | Database, version requests, gateway ledger (`usage.sqlite`), policy, status files |
| `sessions/`, `logs/` | Agent sessions and per-turn event streams |
| `candidates/`, `evidence/` | Scored candidates, scorer and check output |
| `versions.json`, `FINAL_AUDIT.json`, `usage.json`, `RESULT.md` | Results |

## Turn lifecycle

1. The coordinator `dispatch`es a task to a worker (one active and one pending slot per worker).
2. The worker's loop claims the task when the worker is free, its earlier reports are delivered
   and a concurrency slot is available, places the worker on its work line, and starts a turn
   with a fresh gateway token.
3. The worker runs `work` (its task, line and shared evidence), does the work, optionally submits
   to the scorer, and `report`s with a one-line summary and the files it changed.
4. Ten seconds after the report (or at the task's checkpoint, on cancellation, or on a stop), the
   supervisor ends the turn, commits the work line and, without a report, records a checkpoint.
5. The report reaches the coordinator in the feedback packet of its next controller call.
   Reports that need a decision (candidates, blocked, checkpoints, explicit escalations) block
   that worker's next task until the coordinator `resolve`s them.

### What workers share while they work

A worker's report enters shared evidence when its task ends, and the coordinator relays what it
judges important in later task goals and in its published summary. Two further paths keep the
rest of the team current while a task is still running:

- **Team-wide notes and findings** (`team.knowledge_scope = "team"`, the default). `note` without
  a target reaches the sender's group, or every active worker when the sender has no group; a
  targeted note may go to any worker. Findings, including the one recorded for every scored
  candidate, are visible to every worker. With `"group"`, both stay inside a worker's group.
- **Pushed updates** (`team.push_updates = true`, the default). Every 30 s the supervisor collects
  what a working worker has not seen since its task started: notes addressed to it, a new team
  best, teammates' findings and scored candidates, their reports and a new coordinator summary
  (`sol_pi_swarm/inbox.py`). The worker's Pi extension (`worker-inbox.mjs`) appends them to the
  result of the worker's next finished tool call, so they reach its next model call and stay in the
  session (a steering message, tried first, was recorded but never sent in print mode). Items are
  bounded previews; `evidence`, `findings`, `source` and `summary` return the full records.

Before these two paths, a run without groups gave every worker its own private group, so no
finding reached another worker and every note of an ungrouped run went back to its sender.

The coordinator works in `trunk` and runs turn after turn in one persistent session. When it has
nothing to act on it calls `observe` with a wait of up to 600 s, which returns as soon as a report,
a decision or a newly idle worker appears. When it runs a background job of its own, it passes the
job's process ID or result file as `watch`, and the wait also ends when that process exits or that
file has changed and then stayed unchanged for 30 s.

## Results

- **No scorer:** `accept {"line": …}` commits the line, runs the check command on a fresh copy,
  and records the line's tree as the next commit on `main/`.
- **Scorer:** `submit` commits the caller's line and sends it to the scoring relay, which scores a
  fresh copy (at most `parallel` at a time) and writes the candidate record itself.
  `promote {"candidate": …}` records a candidate whose score beats the current best.

Both requests are performed by the supervisor's version service, which is the only component
that records versions. Under bubblewrap the agents can still write the run directory, so this rule
prevents mistakes and does not stop a hostile agent (see `SECURITY.md`). At the end the audit checks the history and the run's limits, and the
export fetches `main/`'s last version and the final trunk into the project as new branches.

## How the coordinator organizes work

Nothing in the harness fixes a division of labour. If the task statement or `[task] guidance`
says how to divide the work, the coordinator follows it; otherwise its policy
(`sol_pi_swarm/prompts/coordinator_policy.md`) asks it to judge the task's structure and pick:

- **Separable parts** (modules, packages, proof files, independent sub-problems): split by
  ownership from the start, foundations first, merge early, the coordinator integrates.
- **Uncertain approach** (several plausible designs, hypotheses or strategies): a few workers try one
  clearly different option each, checked the same way; then the team concentrates on the option the
  evidence favours.
- **One long dependent chain** (a playthrough, a long derivation, a deep debugging session): one
  main line advanced continuously by the coordinator or one lead worker; other workers only take
  stages that need not wait for it, such as scouting, research, reproduction or checking.
- **Small or tightly coupled**: the coordinator does it itself or with one or two helpers, such as a
  worker that independently reviews or tests the result.

In every case the coordinator decides early how results are checked (tests, builds, reproductions,
measurements, review), makes unreliable checks reliable before comparing alternatives, and prefers an
independent check before recording a version. None of this assumes a scorer.

These rules come from EdgeBench runs: splitting by ownership was where
the team clearly beat a single agent; with several competing approaches, effort spread over many
lines matched a single agent that kept improving one line; and several agents replaying the same
chain from the start lost to one agent that kept going.

## Runtime adapters

`sol_pi_swarm/runtime/` hides the agent CLI behind a small interface: build a command line, write
the runtime's configuration, read its JSON event stream (model success or failure, tool calls,
compactions). `pi.py` drives Pi through its public CLI and settings files and adds two small
extensions for the coordinator: `coordinator-audit.ts` records the model, effort and policy of
every request, and `coordinator-shell.mjs` bounds the coordinator's shell (60 s per command, 660 s
for a single `observe`, no `sleep`, no filtered controller output, and no `observe` chained with other
commands: chained, it would be cut at 60 s and the coordinator would poll every minute instead of waiting). With `worker.model_handoff` enabled, workers
also load `worker-handoff.mjs`, which switches a running worker session to the cheaper model when the supervisor
orders it (see [configuration](configuration.md#model-handoff-within-a-task)). `codex.py` drives the Codex CLI
for the optional Codex coordinator. Pi itself is never modified.
