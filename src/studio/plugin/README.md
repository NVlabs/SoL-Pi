# SoL-Studio plugin

The plugin adds `/sol-studio:build` to Claude Code and `$build` to Codex CLI. See the [main README](../README.md#getting-started) for installation and a first build.

## What a build does

1. The agent finds the skills that fit your task, or uses the exact list you pass with `--skills`.
2. It shows which skills it chose, how their outputs connect, and which files it will edit. It waits for your confirmation.
3. It writes one build script, runs it with `chain_start()` and returns the preview.
4. After an edit, `look()` rebuilds if a watched file changed and returns the new preview. If the build fails, it returns `STALE` with the error.

Your original skill files are not edited. Your client may also ask for permission before each tool runs.

## Choose the skills

`--skills` takes names or paths, separated by commas. Without a prefix, project skills come first, then user skills, then plugin skills. Use `plugin:skill` or a path to pick one exactly.

Automatic selection compares words and does not translate. If your request and the skill descriptions are in different languages, add a few keywords in the language of the descriptions.

## Requirements

- Linux or macOS, Python 3.9 or newer on `PATH`, and a recent Claude Code or Codex CLI. The build tools and the island example need no other packages.
- Previews can be PNG, JPEG, WebP, text or JSON. HTML previews use an installed Chrome, Chromium or Edge, or show the page's text if none is found.
- The `blender`, `web` and `mujoco` tools need Python 3.10 or newer and their own engine. They check for missing parts on first use and print the install command. Set `SOL_STUDIO_ENGINE_PYTHON` to use a different Python for them.

The build script sets its own interpreter and environment, because Codex does not pass on the whole shell environment. A `.py` build runs with the plugin's Python. Use a `.sh` build for another interpreter.

## Safety

A build runs local code with your permissions, and `look()` can run it again. Review the script and use only projects you trust. Path checks are not a sandbox. Logs are in `.studio/` in your project. Settings of the last build are in `~/.local/share/sol-studio`; set `SOL_STUDIO_DATA` to change this.

After a restart, the agent can see the last build but runs nothing until it is linked again.

## Troubleshooting

If the tools are missing, restart the client, open `/mcp` and look for `sol-studio`. Check pending or denied tool approvals.

## Tests

```sh
(cd plugin && python3 -m unittest tests/test_server.py)
sh plugin/tests/validate_install.sh   # needs the claude and codex commands
```

`plugin/runtime/server` is a copy of the engine code in `server/`, because clients install only the plugin directory. Change both together.
