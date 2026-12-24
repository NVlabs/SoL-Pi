# Visual workflow verification

[Action Fusion](../action-fusion/README.md) · [Runtime setup](../../docs/MANUAL_SETUP.md)

After a sprite edit, does the game show the new pixels on the right frames? This adapter compares the current Aseprite source, exported atlas and browser canvas against four project-specific animation contracts.

## What the agent receives

[The execution service](service.py) edits, exports and previews assets. [The verification service](service_v.py) uses the same tools and arguments. For applicable `chain_start`, `aseprite`, `web` and `look` calls, it appends a short `[studio verify]` message after the preview. The checks are read-only and require no extra model call.

| Stage | What is checked |
| --- | --- |
| Source | Original layers, frames, timing, new colors, visibility, pixel counts and placement |
| Atlas | Reconstructed pixels for each frame using JSON crop coordinates, frame order and duration |
| Page | An independent Chromium context calls `window.renderAt(t)` and compares canvas pixels, position and scale around frame changes and loop boundaries |

`OK` means the checked files agreed at the sampled times. `MISMATCH` identifies the stage and first difference. `INCOMPLETE` means at least one required check could not finish, for example when the atlas is missing. A successful tool call can still return an incomplete verification. Review visual quality and future editability separately.

## Run the checks directly

Use a trusted, isolated project. Install the [runtime dependencies](../../docs/MANUAL_SETUP.md#run-a-local-check), including Pillow, NumPy and Playwright. Put Node.js and the Aseprite CLI on `PATH`. For a custom browser, set `STUDIO_CHROMIUM` to the executable path. If Playwright is installed elsewhere, set `NODE_PATH` to its parent module directory.

Set `SOL` to the absolute runtime path and `PROJECT` to the directory containing the project's inputs and outputs. Run the following with the virtual environment active.

```sh
cd "$SOL/integrations/visual_verification"
python3 -I verification_checks.py public_tasks/*.md
EVIDENCE="$(mktemp -d)"
python3 -I vfverify.py --ws "$PROJECT" --contracts ./contracts \
  --cjs ./browser_worker.cjs --json "$EVIDENCE/verification.json"
```

The first command exercises contract parsing and synthetic examples. The second inspects the current project. Read `verdict`, `stages` and `first` in the JSON output. The exit code only indicates whether the command ran.

## Pi

From an isolated project, load [the workflow extension](../../ext/studio-tools.js) with the matching schema and server. Keep the evidence directory private.

```sh
export STUDIO_PY="$SOL/.venv/bin/python"
export STUDIO_NATIVE_DIR="$(mktemp -d)"
export STUDIO_SCHEMA="$SOL/integrations/visual_verification/schema.json"
export STUDIO_SERVER_CMD="$SOL/integrations/visual_verification/launch"
cd "$PROJECT"
pi -e "$SOL/ext/studio-tools.js"
```

The extension uses the current project directory. To run the execution service alone, point `STUDIO_SERVER_CMD` at [launch_action](launch_action) and restart Pi.

## Scope

The [contracts](contracts) come from four [public tasks](public_tasks). The project must match exactly one original source asset. Zero matches or multiple matches produce an incomplete result. To inspect a new task in this format, run `python3 -I vfverify.py --parse-task TASK.md` from this directory. Check the paths, canvas, motion and layer rules before saving a contract. Rotated atlas packing, arbitrary layouts and scenes with multiple characters need additional rules.

When copying this adapter, include [the chain tools](kit/chainkit.py) and [the browser worker](browser_worker.cjs). The [Action Fusion adapter](../action-fusion/README.md#visual-example) has a separate set of two contracts.
