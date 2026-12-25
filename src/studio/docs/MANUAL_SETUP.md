# Manual setup

Most users only need the [plugin](../README.md#getting-started). Use this page to register SoL-Studio as an MCP server, connect Pi, or use one of the 26 [workflows](#workflows).

## Install

You need Python 3.12 or newer, Node.js 24, npm and a POSIX shell.

```sh
git clone https://github.com/NVlabs/SoL-Pi.git
cd SoL-Pi/src/studio
./install.sh
```

The installer sets up the packages and Chromium and links the `solstudio` command. To use your own Chromium, set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to its absolute path and run `SKIP_BROWSER=1 ./install.sh`.

## Run a local check

No model key is needed. From the Studio directory (`src/studio`):

```sh
SOL="$PWD"
. .venv/bin/activate
python3 tests/check_connection.py
```

The check launches the real MCP server in a temporary project, edits a JavaScript dependency and checks that the screenshot changed. Expect `OK · the preview followed the source edit`.

## Connect your agent

Continue in the same shell. For your own project, set `PROJECT` to its absolute path and skip the first two commands.

```sh
PROJECT="$(mktemp -d)"
printf '%s\n' '<h1>Studio connected</h1>' > "$PROJECT/index.html"
cd "$PROJECT"
```

**Use trusted projects.** The server runs scripts and code supplied by the client. The workspace sets a working directory and provides no sandboxing. Keep secrets out of the project and tool arguments. Logs in `.studio/` may include arguments, returned text and images.

### Codex CLI

```sh
codex mcp add solstudio -- "$SOL/bin/solstudio" core --workspace "$PROJECT"
codex mcp get solstudio
codex
```

Open `/mcp` in the new session. [Codex stores this configuration](https://developers.openai.com/codex/mcp/), including the project path. Run `codex mcp remove solstudio` after testing or before switching projects. If you use your own Chromium installation, replace the first command with the following registration so the server gets the browser path.

```sh
codex mcp add solstudio --env PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH="$PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH" -- "$SOL/bin/solstudio" core --workspace "$PROJECT"
```

### Claude Code

```sh
claude mcp add --transport stdio --scope local solstudio -- "$SOL/bin/solstudio" core --workspace "$PROJECT"
claude mcp get solstudio
claude
```

Check for `Connected` or open `/mcp`. [Local scope](https://code.claude.com/docs/en/mcp) keeps the server registration private to you in this project. To remove it, run `claude mcp remove --scope local solstudio` in the same project.

### Pi

```sh
pi -e "$SOL/ext/studio-mcp-tools.js"
```

The [Pi extension](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md) uses the current directory as the workspace and checks the live tool definitions on first use. Launch Pi without the flag to leave the extension unloaded. Use `--skill` separately for optional project instructions.

### Try the first prompt

> Use Studio's web tool to open index.html. Return the h1 text and a screenshot.

Look for **Studio connected** and the screenshot. The client uses its usual model credentials for this conversation. The local check above works without inference.

## Workflows

Run `"$SOL/bin/solstudio" --list` for all 26 profiles. Each stdio process serves one profile. In Codex or Claude Code, replace `core` in the registration command. In Pi, select the matching extension. See [profiles and source code](WORKFLOWS.md) and the [film example](FILM.md).

| Profile | Pi entry point | Example | Required engines |
| --- | --- | --- | --- |
| `core` | [Core extension](../ext/studio-mcp-tools.js) | `web`, `mujoco`, `blender` | Only the engine you call |
| `w17` | [Workflow extension](../ext/studio-tools.js) | `chain_start()` then `look()` after a source edit | Inkscape and Typst |
| `w10-code` | [Film extension](../ext/studio-film.js) | `preview()`, `deliver()` | Playwright, Chromium, Three.js, FFmpeg and FFprobe |

The launcher uses the repository's virtual environment. Override with `STUDIO_PY`, `STUDIO_NODE`, `STUDIO_BLENDER` or `STUDIO_MJ_PYTHON` as needed. Set `--evidence-dir` or `STUDIO_EVIDENCE_DIR` to keep the logs outside the project. The Pi workflow extension defaults to W17. For another adapter, set both `STUDIO_SCHEMA` and `STUDIO_SERVER_CMD` to a matching tool list and a no-argument launcher.

**Action Fusion** combines consecutive operations. The `w17` demo runs with the standard launcher. Use [the specialist launcher](../bin/solstudio-af) for the visual and office adapters. It takes the adapter name, `--workspace` and a private `--evidence-dir` outside the project. **Verification Fusion** adds public checks for specific workflows. See the [action adapters](../integrations/action-fusion/README.md), [sprite verification](../integrations/visual_verification/README.md) and [office verification](../integrations/office_verification/README.md) for their inputs and prerequisites. Each check only covers the stated project rules. There is no universal `verify` parameter.

## Try Action Fusion

For a page with a linked illustration, install Inkscape and Typst and register the `w17` profile using a distinct name. Use the command for your client.

```sh
# Codex CLI
codex mcp add solstudio-page -- "$SOL/bin/solstudio" w17 --workspace "$PROJECT"
# Claude Code
claude mcp add --transport stdio --scope local solstudio-page -- "$SOL/bin/solstudio" w17 --workspace "$PROJECT"
```

Start a new session in a disposable project and ask the agent to follow these steps.

> Create inputs/mark.svg with a blue rectangle and outputs/cover.typ that places mark.svg on one page. Use solstudio-page to call chain_start with no arguments. Show the preview. Change only the SVG fill to orange. Call look with no arguments and show the updated PDF.

Studio preserves an existing build script. If one is missing, `chain_start` creates it. A failed build returns `STALE`. Correct the input and retry `look`. If you fixed a dependency without changing any files, run `chain_start` again. Profiles `w10`, `w11`, `w14`, `w15`, `w16` and `pcbfix` also need a `chain_start` call after the server restarts. Use `page(n=1)` for a close view. Remove the demo registration with the appropriate client command above, using `solstudio-page` as the name.

For a project that needs an Aseprite export or an office workflow, see [specialist setup and sample calls](../integrations/action-fusion/README.md). The visual and office servers each have their own tool definitions and dependencies.

## Tests

From the source root with the virtual environment active, run `python3 -m unittest discover -s tests -p test_discovery.py -v` to inspect MCP tool discovery. For the full `npm test` suite, supply Blender 4.5, Chromium, Typst, Inkscape, FFmpeg and FFprobe. The cross-format test also needs LibreOffice and Poppler: run `python3 -m pip install -r requirements-delivery-test.txt`, then `npm run test:delivery`. Domain projects have their own assets and dependencies. See the [film example](FILM.md).
