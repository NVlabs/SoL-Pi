# Working in this repository

- `server/` holds the MCP server and the launcher, `workflows/` the profiles, `integrations/` the Action Fusion and verification adapters, `ext/` the Pi extensions, `schema/` the tool definitions, `plugin/` the Claude Code and Codex plugin.
- Install with `./install.sh`, then run `python3 tests/check_connection.py` in the virtual environment. Report a failed check; do not skip it.
- Tool definitions in `schema/` must match what the server returns; `tests/smoke_studio.py` compares them.
- Never print or commit credentials, and never commit `.studio/`, `.local/` or build outputs.
