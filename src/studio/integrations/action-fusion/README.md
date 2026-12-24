# Action Fusion for visual and office workflows

[Runtime setup](../../docs/MANUAL_SETUP.md) · [Visual example](#visual-example) · [Office example](#office-example)

A single MCP call can run several steps when their order and inputs are known. The visual adapter saves a sprite edit, exports its atlas and refreshes the page. The office adapter runs a registered sequence of operations and checks the products against the source. The agent decides what to draw or what the report should say.

Use one process per trusted project. Each adapter has its own tool schema. Do not register two servers with overlapping tool names in the same workflow. Project scripts, Lua and JavaScript run with the permissions of the server. Use an isolated workspace and keep private evidence outside it.

## Connect a client

Complete [the local setup](../../docs/MANUAL_SETUP.md#run-a-local-check), set `SOL` to the absolute runtime directory and `PROJECT` to the absolute project directory. Choose the adapter and the command for your client. Start a fresh session in that directory after registration. Check `/mcp` before the first call.

### Visual example

Use Aseprite on `PATH`, Node.js, Playwright Chromium and a project with p5.js, for example <code>inputs/vendor/p5/p5.min.js</code>. The adapter accepts `ASEPRITE` and `STUDIO_CHROMIUM` for nonstandard executable locations. The [schema](visual/schema.json) describes `chain_start`, `aseprite`, `web` and `look`.

```sh
cd "$PROJECT"
EVIDENCE="$(mktemp -d)"
# Codex CLI
codex mcp add solstudio-visual -- "$SOL/bin/solstudio-af" visual --workspace "$PROJECT" --evidence-dir "$EVIDENCE"
# Claude Code
claude mcp add --transport stdio --scope local solstudio-visual -- "$SOL/bin/solstudio-af" visual --workspace "$PROJECT" --evidence-dir "$EVIDENCE"
```

Put your own sprite at <code>inputs/test.aseprite</code> or change `from_file`. Ask the agent to call `chain_start` with these arguments.

```json
{
  "source": "work/test.aseprite",
  "from_file": "inputs/test.aseprite",
  "exporter": "export.sh",
  "target": "out/index.html",
  "asset": "out/strip.png",
  "scene": {"width": 384, "height": 216, "scale": 2, "ground": "#3F664B", "ground_y": 180, "speed": 24},
  "script": "print(#app.activeSprite.frames)"
}
```

[The adapter](visual/service_c.py) seeds a missing source from `from_file`. It fills in a missing exporter, page and sketch using the bundled templates. It protects manual edits and symbolic links. Omit `scene` to keep earlier settings. To supply your own exporter and player, set `templates` to `false` and omit `scene`. The optional Lua script runs before the first export.

> Use solstudio-visual to edit the working copy with the aseprite tool. Change one color, return the preview and compare the source and page. Use look to inspect the same frame again.

For `aseprite`, use `"look": {}` for default preview settings. Read the returned export status and compare the images. The two included task contracts match specific source assets. A new project can render successfully and still return `INCOMPLETE`. The `status` text reports current checks for the source, atlas and canvas. Recheck after each change. Full details stay in the evidence directory.

### Office example

[The office adapter](office/service.py) requires an external workflow engine, an input registered as `A` and a products directory in the project. The engine, ledger and business data are supplied by the host. Install LibreOffice and Poppler so that `soffice` and `pdftotext` are on `PATH`. Use a disposable test account for workflows that post entries.

Set `CX_PORT` to your local engine port. Set `CX_OPERATIONS` to its ordered operation names separated by commas, such as `recalc,document,export` for a quote. Select the command matching your client.

```sh
cd "$PROJECT"
"$SOL/.venv/bin/python" -m pip install openpyxl pypdf python-docx python-pptx
EVIDENCE="$(mktemp -d)"
# Codex CLI
codex mcp add solstudio-office --env CX_PORT="$CX_PORT" --env CX_OPERATIONS="$CX_OPERATIONS" -- "$SOL/bin/solstudio-af" office --workspace "$PROJECT" --evidence-dir "$EVIDENCE"
# Claude Code
claude mcp add --transport stdio --scope local solstudio-office --env CX_PORT="$CX_PORT" CX_OPERATIONS="$CX_OPERATIONS" -- "$SOL/bin/solstudio-af" office --workspace "$PROJECT" --evidence-dir "$EVIDENCE"
```

With a quote project ready, ask the agent to call [`run_workflow`](office/schema.json) with `{"source":"A"}`. The host receives each operation as `[operation, "A"]` via `POST /engine` on `127.0.0.1`. See the [host contract](../office_verification/README.md#host-contract) for response fields, receipts and read-only ledger access.

The tool reads the input independently, recalculates totals and compares them with the deliverables. On success it can write a verified summary to `report.md`. Set `"report": false` to disable writing the summary. This setting still runs the workflow. Existing user edits and symlinks are preserved. Check `verification.status`, `verification.report.status` and `verification.completion` on each call. A previous report may remain after a failed check.

## Disconnect

Remove the entry in the same project. Replace `solstudio-visual` with `solstudio-office` for the office adapter.

```sh
# Codex CLI
codex mcp remove solstudio-visual
# Claude Code
claude mcp remove --scope local solstudio-visual
```

## Pi

From the project, point the [workflow extension](../../ext/studio-tools.js) at a matching schema and launch command. The office variant needs the same host variables described above.

```sh
cd "$PROJECT"
adapter="$SOL/integrations/action-fusion/visual"
export STUDIO_PY="$SOL/.venv/bin/python"
export STUDIO_SCHEMA="$adapter/schema.json"
export STUDIO_SERVER_CMD="$adapter/launch"
export STUDIO_NATIVE_DIR="$(mktemp -d)"
pi -e "$SOL/ext/studio-tools.js"
```

Unset the schema and command overrides before switching back to the default extension.

## Tests

Run from the runtime directory with the virtual environment active. The tests cover both stdio schemas, repeated calls, report and template protection, and scene parameters. A full production workflow also needs its engines and project inputs.

```sh
cd "$SOL"
. .venv/bin/activate
python3 -m unittest discover -s tests -p test_af_launch.py -v
python3 -m unittest discover -s tests -p test_action_fusion.py -v
```
