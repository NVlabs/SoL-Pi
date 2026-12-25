# Task G008: "Stormlight Relay"

Use Part A for delivery requirements, Part B for gameplay and Part C for controls, observable state and sound names. Where they conflict, Part A takes precedence over Part C, then Part B.

## Part A — Run conditions for this build (these take priority over anything in Part B)

A1. **Platform.** Build a finished, playable desktop game with Godot 4.8 in `game/` (already a Godot project; renderer
    `gl_compatibility`). It must run with `godot --path game` on this Linux machine with no editor steps and no import
    errors, and must also run correctly with the arguments described in `TOOLS.md`. No Windows/Web/mobile export is needed;
    every "Windows", "WebGL", "export" or "package" target in Part B means this Linux desktop build. Any original engine
    named in Part B other than Godot is replaced by Godot 4.8.
A2. **Condition N (text only).** No reference images are provided. Ignore image bindings, `images/...` files and asset
    manifests mentioned in Part B. Every model, texture, animation, sound and visual in the game must be made by you in
    this session (Godot primitives/CSG/meshes built in code, shaders, particles, textures and WAV files generated with code
    or Python, optional headless Blender if present). No downloads, no external services, no copied or licensed assets.
    Part B items such as "text_to_3d / image_to_3d / video / motion generation tasks" mean you create a fitting equivalent
    yourself. **Cutscene "videos" are real-time in-engine sequences** with the same triggers, durations, skip rules and
    state rules; no video files are required.
A3. **Documents not required.** Task lists, manifests, grading documents, exported layouts, logs and
    sample-based latency reports are not deliverables unless the task contract (Part C) asks for them. Latency targets
    are goals for responsive feel; they are not measured statistically. The required observable state is in Part C.
A4. **Content rules.** All names, characters, places, text, art and audio must be original. No weapons, no real violence,
    no copyrighted or trademarked characters, worlds or designs. If Part B contains a combat-like element, the contract
    in Part C gives the nonviolent version to build.
A5. **Records (every task).** At every match/run settlement, append one record (result, the key numbers shown on the
    settlement screen, seed, real timestamp) to `user://records.json` and show the most recent records on the title/menu
    screen. Records must survive quitting and restarting the program. They never change the rules or the starting state
    of a new match. (If Part B or Part C also specifies a save system, that is in addition to this.)
A6. **Seeds.** Without `--seed`, use the fixed seed from Part B (or Part C). `--seed N` must produce a different, valid,
    reproducible variation of exactly the content that Part B/C call seed-driven (same N → same content). Frozen values
    stay frozen.
A7. **Inputs.** The keyboard controls in Part C are mandatory and must work exactly as listed (they are how other people
    will test the game). Mouse controls in Part B should also work where described. Windows of 960×540 and larger must
    be readable and playable.
A8. **Start-up.** Launched without arguments the game opens its title/main menu. With `--role solo|host|client` it opens
    the same menu (two-client games: the role only pre-selects what H/J do; see Part C). Nothing may start without the
    player's input except what Part B says happens automatically.
A9. **Write a short `game/README.md`** (how to start, controls, what is implemented, known gaps). Be honest about gaps.
A10. **Tools.** See `TOOLS.md` for the commands, the token script grammar and the observation contract
    (`sl_state()`, groups `player`/`hud`/`sfx`, time rules, persistence and networking rules). The observation contract is
    mandatory.

## Part B — Game brief: "Stormlight Relay"

An original, nonviolent team sport for two human players on **opposite teams**, each running a separate game process,
with AI teammates. Third-person 3D, Godot 4.8. All names below are part of this brief; everything else (art, audio,
characters, extra names) is yours to create and must be original.

### B1. Fiction and place
The fishing town of Gullhaven holds the **Stormlight Relay** on the evening the autumn storm arrives: two crews race to
light and hold the old signal beacons along the harbour docks so the returning boats can find the harbour. The arena is
one connected dock complex at dusk, with rain, wind, waves and lightning flashes far out at sea (never hitting players).
- Two crews: **Amber Crew** (host's team, home on the west quay) and **Teal Crew** (client's team, home on the east quay).
  Each crew = 1 human captain + 2 AI crewmates. Crew colours must be readable at a glance (clothing, rings, HUD).
- Five beacons on brazier-like iron stands with glass lanterns, each standing in a 4 m capture ring:
  **W** (west quay, Amber home), **NW** (north pier), **C** (centre, end of the long central pier), **NE** (north-east
  boathouse roof deck, reached by a ramp), **E** (east quay, Teal home). Approximate layout: W(−40,0), NW(−18,−22),
  C(0,−34), NE(18,−22), E(40,0); quays along z = 0..10; piers connect quays to C; a boardwalk links NW–C–NE.
- Spawn/shore lines: Amber at x ≈ −46, Teal at x ≈ +46.

### B2. Movement and player actions
- Walk 5 m/s; **sprint** 7.5 m/s while stamina > 0 (stamina 0–100, sprint −25/s, recovery +20/s after 0.5 s).
- **Brace**: hold to plant your feet: you cannot move, but a wave only pushes you 1/3 as far and you are not soaked.
- **Crew calls** to your two AI crewmates: *Hold* (each defends the nearest beacon your crew owns), *Push* (each goes
  for a beacon your crew does not own, preferring uncontested ones), *Follow* (both follow you). Default: Push.
- No player can push, grab, tackle, block-attack or otherwise affect another player. Bodies collide softly only.

### B3. Beacons, capture and scoring
- A beacon is `neutral`, `amber` or `teal`, with capture progress 0–100.
- If members of only one crew stand inside a ring and are not soaked, progress moves toward that crew at **33.4 per
  second** (3.0 s from neutral to owned). If the beacon is owned by the other crew it first drains to neutral at the same
  rate (so a flip from enemy to own takes 6.0 s). More crew members in the ring do not speed it up.
- **Contested**: if both crews have at least one un-soaked member inside the ring at the same simulation tick, progress
  is frozen and the beacon shows "Contested". Simultaneous arrival in the same tick is contested, never "first wins".
- If the ring is empty, progress toward a neutral beacon decays 10 per second back to the owner/neutral state; owned
  beacons stay owned until drained.
- **Scoring**: every full second of play, each crew gains **1 point per beacon it owns**. **Relay bonus**: if a crew owns
  its home beacon and at least two further beacons forming a connected chain W–NW–C–NE–E from that home (Amber: W,NW,C…;
  Teal: E,NE,C…), that crew's points for that second are doubled.
- Points are integers; the score is authoritative on the host.

### B4. Rounds, storm and hazards (timed match)
- A match = **3 rounds of 90 s** of game time, each preceded by a 3 s countdown. Beacons reset to neutral at the start of
  round 1 only; ownership carries over into rounds 2 and 3 (cross-round consequence).
- **Round 1 "Squall"**: wind gusts every 12 s (2 s warning flags), pushing everyone not braced 2 m downwind.
- **Round 2 "Gale"**: gusts + **waves**: the central pier lane (C and the pier leading to it) is swept every 15 s; a
  3.0 s warning (spray, siren light, HUD marker) precedes each sweep. A sweep pushes every non-braced player in the lane
  back along the pier toward its quay by 12 m and **soaks** them for 2.0 s (soaked = cannot capture, moves at 50 %).
- **Round 3 "Tempest"**: gusts + waves on the central lane every 10 s + a **flood** that covers either the NW pier or the
  NE deck ramp (seed-chosen order, alternating every 20 s with a 3 s warning); a flooded area cannot be entered (soft
  barrier), players inside are carried to the nearest dry point and soaked. Waves/floods never remove points or
  beacons; they only move and soak players.
- The wave/flood/gust timing offsets and the flood order are seed-driven; the periods above are fixed.

### B5. Between rounds: crew upgrades (persist for the rest of the match)
- After rounds 1 and 2 a 15 s **Crew Huddle** screen: each crew earns **relay credits** = 1 + number of beacons it owns
  at the end of the round, and may buy at most one upgrade per huddle (unspent credits carry over):
  - **Breakwater** (2 credits): choose one beacon; sweeps/floods no longer soak your crew inside that beacon's ring.
  - **Rope Line** (2 credits): opens a rope bridge shortcut between your home quay and the nearer north beacon (Amber
    W→NW, Teal E→NE) usable by your crew only.
  - **Signal Drill** (1 credit): your AI crewmates react to wave warnings and calls 50 % faster and brace automatically.
- A crew whose human is not connected gets the cheapest affordable upgrade chosen automatically.

### B6. Comeback rules
- **Tailwind**: at the start of rounds 2 and 3, a crew trailing by **≥ 30 points** gets Tailwind for that round: its
  capture rate is 50 per second (2.0 s from neutral). Both crews always see who has Tailwind.
- **Last Light**: in the final 20 s of round 3 all points (including relay bonus) are doubled for both crews.

### B7. Settlement, tie and restart
- After round 3 the crew with more points wins. On a tie: **Sudden Calm** overtime of up to 30 s in which only beacon C
  counts: the first crew to complete a capture of C (from any state) wins; if nobody does, the match is a draw.
- Settlement screen: winner, final points, points per round, beacons owned at each round end, upgrades bought, Tailwind
  rounds, captures per player (humans and AI). A match settles exactly once; reconnecting or reloading never re-awards.
- Both humans can start a rematch from the settlement screen (both must confirm); everything resets except records.
- Records/league (Part A5): each process stores its own match records; a "Gullhaven League" table shows matches, wins,
  draws and captures per crew colour from those records on the title screen.

### B8. Network, disconnect, pause
- The host is authoritative (simulation, AI, scoring, hazards). The client sends only its own inputs/calls/huddle
  choices. Positions, beacon states, score and timers must agree on both processes.
- If the client disconnects during a match, its captain becomes an AI crewmate (same team, Push behaviour) and the match
  continues; the same client can rejoin during the match and takes its captain back (state resynchronised, no score or
  round reset). If the host quits, the client returns to the title with a "host left" notice.
- Pause (either human) pauses the whole match for both; it resumes when the player who paused presses resume or after
  60 s automatically. Window focus loss does not pause.

### B9. Presentation
- Dusk harbour with rain, wet planks with reflections or sheen, fog over the sea, swaying moored boats, lighthouse beam,
  ring decals in crew colours, beacon flames that grow with capture progress, wave spray and warning lights.
- Third-person chase camera with smooth follow; a short in-engine fly-over intro of the docks before round 1 (skippable).
- HUD: score per crew with per-second rate, round and time left, beacon strip (owner/progress/contested), stamina,
  soaked status, hazard warnings with time to impact, current crew call, Tailwind/Last Light banners.
- Distinct audio for capture progress, capture, loss, contested, gust, wave warning, wave impact, round horn, victory
  and defeat, plus storm and harbour ambience loops.
- Win: more points after round 3 or overtime capture. Loss: fewer points. Draw: tie after overtime.

## Part C — Task contract for G008 (controls, state, sounds)

**Menu / lobby (both processes):** `H` host (listens on `--port`, default 24008) · `J` then `ENTER` join (`--host`/`--port`,
default 127.0.0.1:24008; also rejoins a running match) · `R` toggle Ready; when both humans are ready the host starts
(intro fly-over, `ENTER`/`ESC` skips) · `L` league table. Host = Amber captain (player_id 1), client = Teal captain
(player_id 2). AI crewmates have player_ids 11, 12 (Amber) and 21, 22 (Teal).

**Match keys:** `W/A/S/D` move (camera-relative) · `SHIFT` sprint · `SPACE` (hold) brace · `1` call Hold · `2` call Push ·
`3` call Follow · `ESC` pause / resume (see B8) · on the pause panel `M` leave to the title.
**Crew Huddle:** `1` Breakwater (then `LEFT/RIGHT` choose the beacon, `ENTER` confirm) · `2` Rope Line · `3` Signal Drill ·
`ENTER` done (no purchase).
**Settlement:** `ENTER` confirm rematch (starts when both confirmed) · `ESC` back to the title.

**Implementation defaults:** fixed seed **1008** (A6; it drives the gust/wave/flood offsets, the flood order and AI
tie-breaks). World units are metres, layout per B1 (y up). The local captain is in group `player` with
`local = true`; all crew members (human and AI) are in group `player` with their `player_id`.

**`sl_state()` keys:**
- `phase`: `menu` | `lobby` | `intro` | `countdown` | `round` | `huddle` | `overtime` | `settlement` | `host_lost`;
  `paused`; `role`; `local_player_id`; `local_team` (`amber`|`teal`); `peer_connected` (bool); `seed`
- `round` (1..3), `time_left` (s, current round/overtime), `storm`: `{name, next_gust_s, next_wave_s, wave_warning (bool),
  flood_area ("" | `NW` | `NE`), flood_warning (bool)}`, `last_light` (bool)
- `score`: `{amber, teal}`, `rate`: `{amber, teal}` (points per second right now), `round_scores`: list of `{amber, teal}`
- `beacons`: {`W`,`NW`,`C`,`NE`,`E`: `{owner ("" | amber | teal), progress (0..100, toward `toward`), toward ("" | amber |
  teal), contested (bool), members: {amber: n, teal: n}, pos: [x,y,z]}}`; `relay`: `{amber: bool, teal: bool}`
- `crew`: list of `{id, team, human (bool), controller ("human" | "ai"), pos: [x,y,z], stamina, soaked_s, braced, captures}`
- `calls`: `{amber, teal}` (`hold` | `push` | `follow`); `tailwind`: `{amber: bool, teal: bool}`
- `credits`: `{amber, teal}`; `upgrades`: `{amber: [..], teal: [..]}` (e.g. `"breakwater:C"`, `"rope_line"`, `"signal_drill"`)
- `result`: "" | `win` | `loss` | `draw` (local view), `winner`: "" | `amber` | `teal` | `draw`; `settled` (bool)
- `digest`: deterministic hash of round, integer score, beacon owners, upgrades, tailwind, result — identical on both
  processes once synchronised
- `league` (title table) and `records` (Part A5)
- `events`: latest ≤50 `{t, type, ...}` (`capture`, `neutralize`, `contested`, `gust`, `wave_warning`, `wave`, `soaked`,
  `flood`, `call`, `huddle_buy`, `tailwind`, `last_light`, `round_end`, `overtime`, `match_end`, `peer_left`, `peer_joined`,
  `resync`, `pause`, `resume`)

**Sound events** (group `sfx`, meta `event`): `round_horn`, `capture_tick`, `beacon_lit`, `beacon_lost`, `contested`,
`gust`, `wave_warning`, `wave_crash`, `tailwind`, `crew_call`, `victory`, `defeat`, `storm_loop`, `harbour_loop`.
