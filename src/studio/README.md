<p align="center">
  <img src="assets/teaser.png" width="100%" alt="Many Skills. One Studio. From individual agent skills to complete engineering workflows. Six linked SKILL.md files cover film, audio, 3D, electronics, robotics and games. Across four CrossSkill-Bench settings, pass rate rose 6.1%, model cost fell 26.5% and mean time fell 19.8%." />
</p>

# SoL-Studio: Fast and Cost-Efficient Skill Execution

<p align="center">
  <a href="benchmark/README.md"><img src="https://img.shields.io/badge/CrossSkill--Bench-50%20tasks-76B900" alt="Browse 50 CrossSkill-Bench tasks" /></a>
  <a href="#getting-started"><img src="https://img.shields.io/badge/Getting%20Started-Install-76B900" alt="Getting Started" /></a>
  <a href="docs/WORKFLOWS.md"><img src="https://img.shields.io/badge/Docs-Workflows-555555" alt="Workflows" /></a>
  <a href="https://github.com/NVlabs/SoL-Pi"><img src="https://img.shields.io/badge/GitHub-SoL--Pi-555555" alt="SoL-Pi on GitHub" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" /></a>
</p>

## 💡 TL;DR

**Many Skills. One Studio.**

A skill teaches an agent one job. A project usually needs several. SoL-Studio is a local MCP server for Codex CLI, Claude Code and [Pi](https://github.com/earendil-works/pi). It links the steps so one call rebuilds the project and returns a fresh preview.

Across four settings on [CrossSkill-Bench](#results), model costs were **26.5% lower** and mean time was **19.8% shorter** with SoL-Studio than with native tools. SoL-Studio passed **175 of 200 runs** (87.5%), compared with **165** (82.5%) for native tools.

## How It Works

SoL-Studio links dependent steps at execution time and leaves the skill files unchanged.

- **The MCP server** runs the project’s engines and keeps them loaded between calls.
- **Action Fusion** lets the agent run several steps in one call. The agent decides where to pause and inspect the result.

<p align="center">
  <img src="assets/framework.svg" width="70%" alt="Separate calls take 4 model requests and 9.00 seconds for the second edit. A linked build uses 2 model requests and takes 5.92 seconds." />
</p>

The agent writes one build script and uses two calls to run it and check the result.

1. `chain_start()` registers the script and runs the first build.
2. `look()` returns a preview. If a tracked file has changed, it rebuilds first. If the build fails, the agent gets the error and can fix the source.

## Getting Started

**Pi users** can follow the [manual setup](docs/MANUAL_SETUP.md#install) and [load the Pi extension](docs/MANUAL_SETUP.md#pi) with `-e`. Pi’s separate `--skill` flag loads optional project instructions.

**Claude Code and Codex CLI users** need Python 3.9 or newer on `PATH` for the plugin.

### 1. Install the plugin

```sh
# Claude Code
claude plugin marketplace add NVlabs/SoL-Pi
claude plugin install sol-studio@sol-studio-marketplace

# Codex CLI
codex plugin marketplace add NVlabs/SoL-Pi
codex plugin add sol-studio@sol-studio-marketplace
```

Restart the client after installing. Studio runs project code with your [client’s permissions](SECURITY.md).

### 2. Build

Start the client in your project directory. Describe the task, then list the skills to use, separated by commas.

```text
# Claude Code
/sol-studio:build <task> --skills <skill-1>,<skill-2>

# Codex CLI
$build <task> --skills <skill-1>,<skill-2>
```

- `<task>` is what you want to make, e.g. *a 12-second video of a neon bridge at night*.
- `<skill>` is a skill's name or path, e.g. `rendering` or `./skills/editing`.

**Not sure which skills to use?** Leave out `--skills` and the agent searches your installed skills and suggests a set. A specific task description gives better matches. For exact control, list the skills yourself.

**No skills yet?** Leave out `--skills` and ask the agent to plan the build with the tools on your machine. It can also suggest community skills with links and will ask before downloading or installing one.

Either way, the agent shows its plan and waits for your confirmation before it builds.

[Plugin guide](plugin/README.md) · [Example project](plugin/examples/island/README.md) · [Manual setup and 26 ready-made workflows](docs/MANUAL_SETUP.md)

## Case Studies

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/case-video.jpg" width="100%" alt="A black hole film made with Nanolize and SoL-Studio" /><br />
      <b>Video production · Nanolize + Three.js</b><br />
      Eight film briefs with two models. Model cost fell from $32.00 to $23.98 (<b>−25.0%</b>).
    </td>
    <td width="50%" valign="top">
      <img src="assets/case-voice.jpg" width="100%" alt="Three Blender setups building the Lujiazui skyline while voice edits arrive" /><br />
      <b>Voice-directed 3D scenes · Blender</b><br />
      Two spoken edits during a build, against a native agent with a separate editor. Mean wait 5.56 s → 2.82 s (<b>−49.3%</b>), model cost <b>−22.3%</b>.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/case-game.jpg" width="100%" alt="A truck delivery game on a snowy mountain map" /><br />
      <b>Game development · Godot</b><br />
      The same game, 47 → 32 model requests. Model cost fell from $1.29 to $1.04 (<b>−19.3%</b>).
    </td>
    <td width="50%" valign="top">
      <img src="assets/case-robot.jpg" width="100%" alt="A Franka Panda arm sorting colored cubes in MuJoCo" /><br />
      <b>Robot control · MuJoCo</b><br />
      Both controllers sorted 12 of 12 cubes. Model cost <b>−56.0%</b>, time 4,088 s → 1,212 s (<b>−70.4%</b>).
    </td>
  </tr>
</table>

## Evaluation: CrossSkill-Bench

[CrossSkill-Bench](benchmark/README.md) covers 50 projects across six domains. Every project uses at least two skills, and 37 use multiple engines.

| Domain | Projects | Examples |
|---|---:|---|
| Film & animation | 12 | Film production, animation |
| Games & 3D | 11 | Games and levels, interactive scenes, robotics |
| Engineering | 9 | Mechanics, electronics, manufacturing |
| Science & maps | 7 | Mapping, scientific analysis |
| Business operations | 6 | Invoice posting, sales settlement, refund audits |
| Music & publishing | 5 | Music, publishing and diagrams |

Each agent received a brief, input files and skills. An independent grader checked the deliverables. For many projects, it also changed the inputs, reran the build and checked the new output.

[50 task prompts](benchmark/README.md) · [Skills and licenses](benchmark/SKILL_LINKS.md)

### Results

We ran the same 50 projects with native tools and SoL-Studio in each of four settings, for 200 paired comparisons.

| Harness | Model | Pass rate | Model cost | Mean time |
|---|---|---:|---:|---:|
| Claude Code | Opus 5.5 | +7.1% | $140.42 → $105.21 (−25.1%) | 1,646 s → 1,218 s (−26.0%) |
| Codex CLI | GPT-6.2 Sol | +7.7% | $43.29 → $31.66 (−26.9%) | 455 s → 430 s (−5.3%) |
| Pi | Opus 5.5 | +2.3% | $127.44 → $89.26 (−30.0%) | 937 s → 642 s (−31.5%) |
| Pi | GPT-6.2 Sol | +7.5% | $30.18 → $24.24 (−19.7%) | 498 s → 547 s (+9.7%) |
| **All four** | | **+6.1%** | **$341.34 → $250.37** | **884 s → 709 s (−19.8%)** |

Arrows show native tools → SoL-Studio.

Model costs in the table use standard API list prices for [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) and [Claude Opus 5.5](https://platform.claude.com/docs/en/about-claude/pricing), including cache reads and writes.

## License

SoL-Studio is licensed under [MIT](LICENSE). Third-party skills and dependencies retain their [original licenses](THIRD_PARTY_NOTICES.md).
