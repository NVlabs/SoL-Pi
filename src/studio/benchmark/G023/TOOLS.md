# Tools and observation contract (same for every session)

You work in this folder. Build the game in `game/` (Godot 4.8 project, `project.godot` already present, renderer
`gl_compatibility`). Everything runs on this Linux machine; there is no internet and no package download. A virtual display
(software OpenGL, llvmpipe) is available, so real windows, rendering and screenshots work. Audio output is a dummy device
(audio players still play and are observable).

## Command-line tools on PATH

| command | what it does |
|---|---|
| `godot ...` | the official Godot 4.8 binary (e.g. `godot --headless --path game --import`, `godot --path game`) |
| `sl-play [opts] TOKEN...` | copies `game/` to a scratch folder, starts ONE real game window (`--role solo`), feeds the token script as real input events, prints observed states as JSON |
| `sl-play2 --a "TOKENS" --b "TOKENS" [--b2 "TOKENS"] [opts]` | starts TWO real game processes of the same project: A with `--role host`, B with `--role client`, on this machine's private loopback (`--host 127.0.0.1 --port N`); optional B2 = a fresh client process started after B exits (disconnect/rejoin) |
| `sl-view IMAGE [--crop x,y,w,h] [--scale S]` | crop/scale a screenshot for inspection (open the printed path with your image-capable read tool) |
| `python3` | Python 3.12 with Pillow (e.g. to generate textures or WAV files procedurally) |
| `blender` (only if `command -v blender` finds it) | optional procedural asset creation (headless, `blender -b --python-expr ...`) |

Common options of `sl-play`/`sl-play2`: `--shots DIR` (screenshots from `shot:NAME` tokens), `--seed N` (passed to the game as
`--seed N`), `--timescale X` (the harness sets `Engine.time_scale = X` for the run), `--profile DIR` (persistent per-client
`user://` roots; reuse the same DIR across runs to test saving/loading), `--args "..."` (extra user args), `--full`
(every recorded state), `--resolution WxH` (default 960x540).

Game processes receive user args after `--`: `--role solo|host|client`, `--port N`, `--host 127.0.0.1`, optionally
`--seed N`. Read them with `OS.get_cmdline_user_args()`. When the game is launched without these args (double-click / plain
`godot --path game`) it must still start normally (title/menu screen; for two-client games the menu must allow hosting
and joining by keyboard as specified in the task contract).

## Token script grammar (`sl-play`, `sl-play2`)

- `W`, `E`, `1`, `ENTER`, `SPACE`, `ESC`, `TAB`, `UP`/`DOWN`/`LEFT`/`RIGHT`, `F1`..`F12`, ... : tap a key (press, 2 frames, release)
- `hold:KEY:S` hold a key for S game-seconds; `down:KEY` / `up:KEY` press / release without waiting
- `click:X:Y`, `rclick:X:Y`, `dclick:X:Y`, `move:X:Y`, `wheel:up|down` : mouse in window pixels
- `type:TEXT` : type characters
- `wait:S` wait S game-seconds (scaled by `--timescale`); `rwait:S` wait S real seconds
- `shot:NAME` screenshot (with `--shots`); `state:LABEL` record a state now
- `until:PATH OP VALUE:TIMEOUT` wait (game-seconds) until a value from your `sl_state()` satisfies the comparison; PATH is a
  dotted path (`phase`, `players.0.pos`, `orders.2.state`), OP one of `>= <= != = > <`; e.g. `until:phase=settlement:400`
- `goto:X:Z[:TIMEOUT[:RADIUS]]` steer the local player (3D: world X/Z; 2D: x/y) with W/A/S/D relative to the active camera
- `sync:NAME[:TIMEOUT]` (two-client runs) wait until the other client reaches the same `sync:NAME`
- `focus_out` / `focus_in` simulate the window losing / regaining focus
- `quit` close normally; `kill` terminate the process abruptly (crash / disconnect)

## Observation contract (required in the game; used by your own testing AND by independent checks)

1. **State hook.** Exactly one node in group `sl_state` (or the main scene root) implements `func sl_state() -> Dictionary`
   returning the CURRENT REAL game state as plain JSON-able values (numbers, strings, bools, arrays, dictionaries). It must
   be read-only (no side effects) and computed from the actual simulation, not from a separate fake model. The keys required
   for this task are listed in the task contract (`brief.md`, last section); you may add more.
2. **Players.** Each player character node (Node3D or Node2D) is in group `player`, has meta `player_id` (int) and the one
   controlled by this process has meta `local = true`.
3. **HUD.** Visible HUD Labels/RichTextLabels/Buttons/Label3Ds that show state the brief requires are in group `hud`.
4. **Sound.** Every AudioStreamPlayer(2D/3D) used for a required sound effect is in group `sfx` with meta `event` = the event
   name (see the task contract). Sounds must be real audio streams made by you (e.g. WAV generated procedurally).
5. **Time.** Drive all simulation with frame/physics delta (or timers that respect time scale). Never write
   `Engine.time_scale` yourself; tests may run your game faster. Pausing must use the game's own pause logic.
6. **Persistence.** Saves/records live under `user://` (each client process has its own `user://`).
7. **Network.** Two-client games use Godot high-level multiplayer (ENet) on `--host`/`--port`; the host process is the
   authority. Never contact anything outside 127.0.0.1.

Independent checks will play your game with these same tools (other seeds, other input scripts, two real processes,
abrupt disconnects, restarts and save/load across runs) and look at rendered frames. Nothing else about the checks is
published.
