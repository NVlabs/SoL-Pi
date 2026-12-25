# Task G900: "Island Emergency Routes"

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

## Part B — Game brief: "Island Emergency Routes" (G900, original, Godot 4.8, 3D, two real clients)

### B0. Summary
A cooperative 3D ferry-service game set in a small original archipelago, played over **three in-game days** by **two
real clients**: the **Ferry Captain** (host process, player_id 1) and the **Dispatcher** (client process, player_id 2).
The players keep a single ferry, the *Tern*, carrying individual passengers and cargo between three islands while tide,
fuel, seats, cargo space and money constrain them. On day 2 a storm closes one berth and forces re-routing; on day 3 the
berth is restored depending on what the players delivered earlier. Orders, money, reputation and berth state carry across
days. The game must be a finished, readable, playable 3D scene (camera, controls, HUD, feedback, audio), not a demo.
fixed_seed: 9001.

### B1. World (frozen)
- Three islands on open water, ~600 m × 400 m play area, with original names: **Lantern Quay** (hub, `H`, south-west),
  **Fernholm** (`N`, north), **Saltreach** (`E`, east). Each island has two berths: `H1`, `H2`, `N1`, `N2`, `E1`, `E2`.
  `H1`, `N1`, `E1` are deep berths; `H2`, `N2`, `E2` are shallow berths usable only when the tide is ≥ 0.4 m.
- Sailing distances (berth to berth on the same island pair; berths of one island are ≤ 40 m apart): H↔N ≈ 220 m,
  H↔E ≈ 260 m, N↔E ≈ 300 m. Rocks/shoals between islands must be avoided: the ferry follows a navigation path (e.g.
  NavigationRegion3D / AStar3D over water) — never straight through land or rocks.
- Readable 3D: islands with docks, berth markers with their codes, a harbour office on Lantern Quay, waiting passengers
  as small distinct characters on the docks, crates with item-coloured markings, the ferry with visible seat occupancy
  and cargo, water with visible tide level (dock pilings show the water line), day/night lighting from 06:00 to 18:00,
  storm visuals on day 2 (rain, darker sky, waves, a closed-berth barrier).

### B2. Time, tide and days (frozen)
- A day runs 06:00 → 18:00 of clock time = **300 game-seconds** (25 s per hour). The clock and day number are always visible.
- Tide: sinusoid between 0.0 m and 1.2 m with a period of 120 game-seconds; the phase is seed-driven. The tide value and
  whether shallow berths are usable are visible.
- At 18:00 the day ends (if the ferry is sailing, the day ends when it docks). A **Day Report** settlement follows (B7).
  After both players press Ready the next day starts at 06:00. After day 3 the **Final Report** decides win/loss.
- Esc on either client pauses both (all timers, tide, sailing). Pause panel: Continue / Save (host) / Quit to menu.

### B3. Ferry, fuel, money (frozen)
- Ferry *Tern*: **8 seats**, **6 cargo slots** (1 crate per slot), fuel tank **100 units**, speed 8 m/s (6 m/s during the
  day-2 storm), consumption **1 fuel unit per 10 m** sailed. Fuel can be bought only while docked at Lantern Quay
  (2 coins per unit; buying fills the tank as far as money allows).
- Running out of fuel at sea: the ferry stops, a tow brings it to `H1` after 40 game-seconds, tow fee 150 coins.
- Money starts at **300 coins**. Daily upkeep **60 coins** is charged at each Day Report. Money is shown at all times;
  every change is written to a visible **ledger** (day, kind, amount, reference).
- Reputation starts at 10; on-time passenger +1, late passenger −1, stranded passenger −2, missed cargo order −3.

### B4. Passengers (individually routed; seed-driven lists)
- Each day has its own passenger list (day 1: 12, day 2: 14, day 3: 16 passengers; the list for a day appears at 06:00;
  names are original and generated). Each passenger has: id, name, origin island, destination island, ready time,
  deadline (clock), fare (20–40 coins). Waiting passengers stand on the dock of their origin island.
- A passenger is delivered only through **reservations on specific departures** (seats). A route has 1 leg (direct) or
  2 legs with a transfer at Lantern Quay (e.g. N → H → E); transferring passengers wait on the hub dock.
- When the ferry docks at a berth during a departure's boarding window, passengers reserved on that departure who are on
  that island board automatically (each takes a seat; boarding is visible). At the destination of a leg, passengers whose
  final destination is this island disembark and pay: full fare if before deadline (on time), half fare if late.
- A passenger not delivered by 18:00 of their day is **stranded** (removed, counted, reputation penalty).

### B5. Schedule and reservations
- The **Dispatcher** builds the schedule: departures `{from berth, to berth, departure clock}` (15-minute steps). A departure
  is invalid if a berth is closed, or a shallow berth is predicted to be below 0.4 m tide at the scheduled time (the
  tide forecast is visible). The Captain sails the schedule: at the helm, "sail next" takes the next departure from the
  current berth (not before its scheduled clock time). The Captain may also make an unscheduled repositioning trip
  (no passengers can be reserved on it).
- Reservations: the Dispatcher reserves passengers onto departures from the console; the Captain can also book a
  walk-up passenger standing next to him onto the next departure from the current berth. A departure holds at most
  8 reserved seats minus seats still occupied on board for that leg.
- **Last-seat race (frozen rule):** when both clients request the same last seat at the same time, the host decides by
  the request timestamp (game time of the requesting client), ties by the smaller player_id. Exactly one request wins;
  the other side gets clear "seat taken" feedback and its state is unchanged. Both clients end with identical schedules.
- Cancelling a reservation or deleting a departure frees the seats; affected passengers go back to waiting.

### B6. Cargo orders (multi-day)
- Cargo orders appear at the start of each day (seed-driven; 3–5 per day), each `{id, item, quantity, from island,
  to island, due day, reward, penalty, critical?}` with items `repair_crate`, `medicine`, `fresh_water`, `feed`.
  Some orders are due on a later day (carry-over). Crates for an order appear on the origin dock.
- The Captain carries crates one at a time (pick up / put down) between dock and the ferry's cargo hold (6 slots).
  When docked at the order's destination island, its crates are unloaded by the dock crew automatically and counted.
  A completed order pays its reward once. An order not completed by the end of its due day costs its penalty once and
  is closed. Missing a **critical** order (every medicine order is critical) loses the game at the Final Report.

### B7. Weather, closure and restoration (cross-day coupling)
- At 12:00 on day 1 a storm forecast appears naming the berth that will close on day 2 (seed chooses one of `N1`, `E1`,
  `H2`). On day 1 a critical-chain cargo order "Storm prep" asks for 3 `repair_crate` to the island of that berth.
- **Day 2:** storm all day (slower ferry, storm visuals); the named berth is closed: no departures can be scheduled from
  or to it, and every existing reservation on a departure that uses it becomes invalid and those passengers must be
  re-routed (via the other berth of the island, which may be shallow and tide-limited, or via the hub).
- **Day 3 restoration:** if the "Storm prep" crates were delivered by the end of day 2, the berth reopens at 06:00 on
  day 3; otherwise it reopens at 12:00 on day 3. This is visible on the berth and in the state.

### B8. Day Report and Final Report (settlement)
- Day Report: delivered on time / late / stranded passengers, orders completed / missed, income, expenses, upkeep, money,
  reputation. Settlement is **idempotent**: each day is settled exactly once even across save/load and reconnects (no
  duplicate upkeep, fares, rewards or penalties).
- Final Report after day 3: **Win** if money ≥ 300 (the starting money), at least 70 % of all passengers were delivered
  on time, and no critical order was missed. **Loss** otherwise; also immediate **bankruptcy loss** if money < 0 after
  any Day Report. The report states the exact reason. `ENTER` starts a new game (records kept).

### B9. Two clients, disconnects and saves
- Host-authoritative simulation over Godot high-level multiplayer (ENet). The host creates the session; the client joins.
  Both clients see the same world, schedule, money and passengers at all times (latency allowed).
- **Midway handoff:** if the Dispatcher disconnects (process closed or killed), the game does not end: the host is told
  "Dispatcher offline" and the Captain covers dispatch through his own console until someone rejoins. A new client
  process that joins the running session receives the full current state (resynchronisation) and takes back the
  Dispatcher role. If the host disappears the client shows "Captain lost" and returns to the menu safely (no crash).
- **Saves (host):** autosave at every Day Report; quick save `F5`, quick load `F9`; "Continue" on the main menu loads the
  latest save. Loading restores day, clock, money, ledger, reputation, passengers, reservations, schedule, cargo, crates,
  ferry, berth states and which days are already settled. Loading never duplicates money, deliveries or settlements.

### B10. Presentation and audio
- Captain view: third-person camera following the captain (and the ferry while sailing), mouse wheel zoom. Dispatcher
  view: overhead harbour map camera with the console panels. Both views show day, clock, tide, weather, money.
- Feedback for boarding, unloading, payment, seat taken, invalid action, closure, tow, settlement.
- Sounds (made by you): `horn` (departure), `board` (passenger boards), `coin` (payment), `crate` (load/unload),
  `deny` (invalid / seat taken), `storm_loop` (day-2 ambience), `sea_loop` (normal ambience), `report` (day report),
  `win_sting`, `loss_sting`.

## Part C — Task contract for G900 (controls, state, sounds)

**Menu / lobby (both processes):** `H` host (listens on `--port`, default 24900 without args) · `J` then `ENTER` join
(`--host`/`--port`, default 127.0.0.1:24900; works also while a session is running = rejoin) · `C` Continue = host loads
the latest save and opens the session · `R` toggle Ready; when both are ready the host starts day 1 (a short in-engine
intro, Esc/Enter skips). The host is the Captain (player_id 1); the joined client is the Dispatcher (player_id 2).
Day Report: `R` ready for the next day (both). Final Report: `ENTER` new game. `Esc` pause both; on the pause panel
`Esc` Continue, `M` quit to menu.

**Captain keys:** `W/A/S/D` walk (camera-relative) · `E` interact: pick up / put down a crate (dock or cargo hold), book a
walk-up passenger next to you onto the next departure from this berth, or take the helm · at the helm: `N` sail the next
scheduled departure from this berth, `1`..`6` choose a berth (`H1 H2 N1 N2 E1 E2`) then `ENTER` for an unscheduled
repositioning trip, `G` buy fuel (Lantern Quay only), `E` leave the helm · `TAB` open/close the dispatch console (always
allowed; needed when the Dispatcher is offline) · `F5` quick save · `F9` quick load.

**Console keys (Dispatcher always; Captain when the console is open):** `TAB` cycles panels `requests` → `schedule` →
`cargo` · `UP/DOWN` select a row · in `schedule`: `A` add departure (then `1`..`6` from-berth, `1`..`6` to-berth,
`LEFT/RIGHT` time ±15 min, `ENTER` confirm, `ESC` cancel the form), `X` delete the selected departure · in `requests`:
`LEFT/RIGHT` choose a valid departure for the selected passenger's next leg, `ENTER` reserve, `X` cancel that passenger's
reservations. While a console is open on the Captain's process, walking/helm keys are inactive; `ESC` inside the
add-departure form cancels the form (it does not pause).

**Implementation defaults:** world units are metres; Lantern Quay is centred near (0, 0, 0) with Fernholm toward −Z and
Saltreach toward +X. The 3D captain character is in group `player` (player_id 1); the dispatcher's avatar (in the harbour
office) is in group `player` (player_id 2). Each process marks its own avatar `local = true`.

**`sl_state()` keys:**
- `phase`: `menu` | `lobby` | `intro` | `day` | `day_report` | `final` | `host_lost`; `paused`; `role`
  (`host`|`client`|`solo`); `local_player_id`; `peer_count`; `dispatcher_online` (bool); `seed`
- `day` (1..3), `clock` (`"HH:MM"`), `day_time_s` (0..300), `tide_m`, `shallow_usable` (bool), `weather`:
  `{storm, forecast_berth, closed_berths: [...], reopen_clock}`
- `berths`: {`H1`..`E2`: {`island`, `shallow`, `closed`, `usable`}}
- `ferry`: {`berth` ("" at sea), `sailing`, `dest`, `pos`: [x, y, z], `fuel`, `seats_used`, `seats_total`, `cargo`: [crate ids],
  `cargo_slots`, `passengers`: [ids], `towing`}
- `captain`: {`pos`: [x, y, z], `carrying`: crate id or "", `at_helm`}
- `money`, `reputation`, `ledger`: list of `{day, kind, amount, ref}`
- `passengers`: list of `{id, name, day, origin, dest, ready, deadline, fare, state, legs, location}` with `state` in
  `waiting` | `reserved` | `aboard` | `transfer` | `delivered` | `late` | `stranded`, `legs` = departure ids
- `departures`: list of `{id, from, to, clock, reserved: [passenger ids], state}` with `state` in `scheduled` | `boarding` |
  `sailing` | `done` | `cancelled` | `invalid`
- `orders`: list of `{id, item, qty, from, to, due_day, delivered, reward, penalty, critical, state}` (`open` | `done` |
  `missed`); `crates`: list of `{id, item, order, location}` (location = berth/island code, `ferry`, `captain`, `delivered`)
- `settled_days`: list of day numbers already settled; `reports`: list of Day Report dicts; `result`: "" | `win` |
  `loss_bankrupt` | `loss_critical` | `loss_service` | `loss_money`
- `save`: {`exists`, `day`, `settled_days`} (host); `digest`: deterministic hash of the authoritative state (day, clock
  rounded to the minute, money, ledger length, passenger states, departures, orders, berths) — equal on both clients once
  synchronised
- `events`: latest ≤50 `{t, type, ...}` (`reserve`, `reserve_denied`, `cancel`, `depart`, `arrive`, `board`, `disembark`,
  `pay`, `load`, `unload`, `order_done`, `order_missed`, `fuel`, `tow`, `close`, `reopen`, `invalid_departure`,
  `peer_left`, `peer_joined`, `resync`, `save`, `load`, `day_report`, `win`, `loss`)
- `records` (Part A5)

**Sound events** (group `sfx`, meta `event`): `horn`, `board`, `coin`, `crate`, `deny`, `storm_loop`, `sea_loop`, `report`,
`win_sting`, `loss_sting`.
