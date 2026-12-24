# Task G040: "Durability Race in the Coastal City"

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

## Part B — Game brief

# "Durability Race in the Coastal City" | Multi-stage Durability Racing Mechanism Input Specification

```yaml
case_id: G040
title: Durability Race in the Coastal City
category: Racing / Vehicle
tier: L-Regular
engine: ue5
paired_conditions: [R, N]
required_real_clients: 1
fixed_seed: 1040
spec_version: v3
```

## 0. Title, Version, and Usage Instructions

- Title: "Durability Race in the Coastal City"
- Version: mechanics-v3
- Runtime engine: **Unreal Engine 5**. Package a Windows 64-bit desktop executable that launches directly.
- Display: 1920×1080 reference resolution, usable at 1280×720 or larger.
- Camera: third-person chase camera with an optional cockpit view.
- Input: keyboard and mouse.
- Scope: deliver the full three-stage L-Regular endurance race with tire wear, damage, fuel management, pit stops and checkpoints. Short, reproducible test scenarios may help diagnose failures. A short time trial cannot replace the full race.
- Originality Boundary: All names, tracks, drivers, teams, copy, and art in this work must be original, using no names, drivers, teams, or logos from commercial works.
- Rule Priority: Global values and rules in this document > Mechanism Chapter > Race Instances > Generator Free Supplements; Unspecified values can serve as explicitly marked configuration defaults.
- This document is for game generation models; the existence of the document does not equate to completed gameplay, and static pages or demo videos alone cannot prove playability.

## 1. Positioning and Complete Flow [S01–S07]

- S01 Type: Three-stage point-based endurance racing (3 AI opponents) + Endurance resource management (Tire/Vehicle Damage/Fuel) + Safety Car and Weather Events. Not season management, not open-world driving, not online multiplayer.
- S02 Core Loop in One Sentence: Start → Tire/Vehicle Damage/Fuel Management → Pit Stop Decision → Rank Contest → Stage Settlement Points → Upgrade Exchange → Next Stage → Final Evaluation Summit.
- S03 Flow: Stage 1 (Urban Street·Sunny, 3 laps) → Point Settlement + Upgrade Exchange → Stage 2 (Coastal·Showers, 3 laps) → Settlement + Exchange → Stage 3 (Night Battle Port·Night Rain, 3 laps) → Final Evaluation Summit Determination.
- S04 Minimum Complete Flow: Start, Driving, Pit Stop, Penalty Display, Leaderboard, Upgrade Exchange, Stage Settlement, Final Evaluation, Interrupt Save and Continue, Restart must all exist with real entry points.
- S05 Failure Recovery Entry: In-segment long-process checkpoint reset (timer continues); In-segment interruptible save and exit, continue season restore; No rollback after segment settlement; One-click restart full reset after defeat/DNF; Esc to pause.
- S06 Current Game Coupling Edge Overview: Tire/Fuel Resource System → Pit Stop Decision System (Grip and fuel level jointly determine pit window); Driving Style System → Wear System (Style tier determines wear and fuel consumption per lap); Safety Car State System → Racing Rule System (Speed limit and no-overtaking change ranking window); Points System → Upgrade System (Points exchange changes next segment performance).
- S07 Cross-Stage Structure and State Retention: Three stages progress sequentially; Points, vehicle upgrade status, total penalty time, DNF records persist across stages; Segment settlement saves to disk, no rollback within segment (except interrupt save, see G12).

## 2. Complete Core Loop and Phases [S08–S14]

Full Loop: Main Menu (Start Season/Continue Season) → Stage 1 → Stage Settlement + Upgrade Exchange → Stage 2 → Settlement + Exchange → Stage 3 → Overall Rating Summit Judgment → Restart/Return to Menu; Any stage racing phase can be paused with Esc (including interrupt save). Six elements per phase as follows (referencing corresponding rules in this spec §3–§7):

- S08 Main Menu
  - input: System startup, player selects "Start Season" or "Continue Season" (if interrupt save exists)
  - precondition: Program startup complete; Continue Season requires valid save file (G12)
  - state_change: New game initializes three-stage state (Points 0, no upgrades, full fuel); Continue Season restores to most recent long-process checkpoint snapshot
  - feedback: Main Menu (Start/Continue/Settings/Exit) + Interrupt Save Prompt (F10)
  - next_actions: Enter → S09 (or restore to mid-lap state at interruption)
  - outcome: No cross-match state
- S09 Stage Opening and Start
  - input: System entry (Play C01 before Stage 1; Play corresponding transition before Stage 2/3; Player can skip)
  - precondition: Previous stage settled (Stage 1 is start/resume)
  - state_change: Starting grid determined (Stage 1 fixed 4th place start; Subsequent stages ranked by previous stage position); Fuel automatically refilled to 100%; Grip 100, Damage 0 (Damage does not persist across stages, wear persists across stages with upgrades and status see G03/G06); Starting light countdown
  - feedback: Starting lights and C-series videos (F05/F06)
  - next_actions: Green light → S10
  - outcome: 3-lap timer for this stage starts
- S10 Stage Racing (3 Laps)
  - input: Player driving (I01); Pit stop request P; AI decides according to M05 rule table
  - precondition: Start completed
  - state_change: End of each lap judged by G07 style classifier and settles wear (12/8/6) and fuel consumption (32/27/22%); Grip threshold and slip judgment per G03; Fuel depletion or Damage 100% → DNF (G08/V02); Collision/Cutting corners penalized per G05; Safety car intervenes per G10 state machine; Weather and surface segments take effect per G09
  - feedback: HUD (Grip/Damage/Fuel/Lap Time Difference/Penalty Time/Leaderboard/Rank/Safety Car Status, see I03/I06), F05 Event Table
  - next_actions: Complete 3 laps → S11; DNF → S11 (0 points for this stage, continue); Esc → S14
  - outcome: Lap times, wear, penalties, pit stop records accumulate as basis for stage results
- S11 Stage Settlement and Upgrade Exchange
  - input: Player clicks exchange (optional) and "Continue"
  - precondition: 3 laps of this stage completed (or DNF)
  - state_change: Rank points (10/8/6/4, based on rank after penalties) credited and persist across stages; Available points exchanged for upgrades (max 1 time per item per game, G06); Settlement saved to disk, no rollback
  - feedback: Leaderboard and Upgrade Panel (F10); C-series transition prompt
  - next_actions: After Stage 1/2 → Next Stage S09; After Stage 3 → S12
  - outcome: Points and upgrade status persist to next stage
- S12 Overall Rating Summit Judgment
  - input: System settlement
  - precondition: Stage 3 settlement completed
  - state_change: Ranked by cumulative points (ties broken by total penalty time, then by number of DNF stages, G12); Display stage ranks, total penalty time, upgrade list, DNF records
  - feedback: C04 Endgame Video (Summit/Not Summit/DNF Imagery) + Overall Rating Panel
  - next_actions: Enter to restart full reset → S08; Return to menu → S08
  - outcome: Determine and settle according to V01/V02
- S13 DNF Settlement (In-Segment)
  - input: System settlement (Damage 100% scrapped / Fuel zero shutdown / Player actively quits via pause menu)
  - precondition: Withdrawal event is valid (G08)
  - state_change: This stage scores 0 points and is treated as an unfinished rank; the vehicle can continue to subsequent stages after repair (vehicle damage and fuel are reset for the next stage)
  - feedback: Withdrawal banner and C04 withdrawal imagery (F05/F06)
  - next_actions: Enter to continue → Subsequent stage S09 (or if stages are exhausted → S12)
  - outcome: V02 branch: Overall ranking is still based on accumulated points
- S14 Pause and Interrupt Save
  - input: Player presses Esc
  - precondition: In any stage phase of S09–S10
  - state_change: Pause freezes racing, wear, fuel, AI, and safety car states (G12); the pause menu provides "Continue / Interrupt Save and Exit / Withdraw from this Stage / Restart"
  - feedback: Pause panel (F10)
  - next_actions: Continue → Return to original state; Interrupt Save and Exit → S08 (save retained); Withdraw from this Stage → S13; Restart → S08
  - outcome: Interrupt save writes the most recent long-process checkpoint snapshot (4 checkpoints per lap, seed frozen); after restoration, snapshot diff=0 (G12)

## 3. Numerical Standards and Global Rules [G01–G12]

- G01 Unified Scale: Grip/Vehicle Damage/Fuel in percentages, Lap Time in seconds, Points in points, Penalties in seconds; time uses game simulation seconds (frozen during pause); speed in km/h.
- G02 Vehicles and Track (Frozen values for this package): Player car 1 + AI opponents 3 (Kestrel/Albatross/Gull, strategies identifiable per M05 rule table); each stage has 3 laps, track length 2 km; starting grid determined by previous stage rank (first stage fixed at 4th position start); each track has 12 corner sections per lap, 4 long-process checkpoints per lap, and 2 unpaved short sections (approx. 80 meters), positions frozen by seed=1040.
- G03 Tire Wear and Sliding (Frozen values for this package): Grip starts at 100; wear per lap—Aggressive 12, Balanced 8, Conservative 6 (determined by G07 classifier for that lap's style, settled and applied at end of lap); Durability upgrade reduces wear by −20%; Grip <40 → Lap time +2 seconds/lap; Grip <20 → Lap time +5 seconds/lap and triggers sliding risk—sliding event occurs when entry speed in corner sections ≥ sliding threshold **120 km/h** (loss of control for 1.5 seconds, deviation from racing line); **Aerodynamic upgrade (cornering +5%) effect variable = sliding threshold × 1.05 (120→126 km/h)** (G06).
- G04 Pit Stop Maintenance (Frozen values for this package): Pit stop tire change takes 6 seconds + vehicle damage repair adds 2 seconds per 10% + **refueling to full +2 seconds**; grip returns to 100 after tire change; pit stop timing is optional (early pit to protect rank vs. late pit to gamble on window); pit stops only allowed within the pit lane (P request invalid outside the lane).
- G05 Overtaking and Collisions (Frozen values for this package): Both vehicles in a collision receive +10% vehicle damage and a mutual 3-second penalty (counted in stage results); cutting corners for advantage incurs a 5-second penalty; overtaking during safety car period incurs a 3-second penalty (G10); Vehicle damage 100% → Scrapped and withdrawn (0 points for the stage, V02/S13).
- G06 Stage Points and Upgrades (Frozen values for this package): Rank points—1st place 10, 2nd place 8, 3rd place 6, 4th place 4 points (rank after penalties); after each stage settlement, points can be exchanged for 1 upgrade (limit 1 per item per session)—Engine (Top Speed +5%: Top Speed 200→210 km/h, costs 10 points), Aerodynamics (Sliding threshold ×1.05: 120→126 km/h, costs 8 points), Durability (Wear −20%, costs 6 points); points accumulate across stages, overall ranking based on accumulated points.
- G07 Driving Style Classifier (Frozen values for this package): After each lap, classified by two measurable counts—A = "High-load cornering count" for the lap (number of times entry speed ≥140 km/h in the 12 corner sections); B = "Collision + Corner-cutting penalty count" for the lap; **Aggressive = A ≥4 or B ≥2; Conservative = A=0 and B=0 and average lap speed ≤110 km/h; Balanced = Others**; average lap speed = track length 2000 m ÷ lap time conversion. The lap's style determines wear and fuel consumption for that lap (G03/G08); AI vehicle styles are constant (Kestrel Aggressive, Albatross Conservative, Gull Balanced, used for their wear/fuel consumption and decision tables).
- G08 Fuel (Frozen values for this package): Fuel starts at 100% (automatically refilled each stage); consumption per lap = base 22% + style bonus (Aggressive +10%, Balanced +5%, Conservative +0%)—i.e., Aggressive 32%/lap, Balanced 27%/lap, Conservative 22%/lap; Fuel <15% triggers yellow fuel warning on HUD (fuel_warning sound); Fuel reaches zero → Engine shutdown and withdrawal (0 points for the stage, V02/S13); Refueling to full in pit stop +2 seconds (G04). Fuel oracle: Aggressive style running 3 consecutive laps consumes 96% fuel (barely feasible), Conservative 3 laps consume 66% (ample margin); multiple sliding corrections mid-race increase distance and approach the limit—fuel constitutes a real motive for pit stops.
- G09 Weather and Road Surface (Frozen values for this package, seed frozen): Stage 1 (City Street · Sunny) Dry; Stage 2 (Coastal · Showers) Wet throughout—Grip −10%, wiper/rain curtain effects; Stage 3 (Night Battle Port · Night Rain)—Grip −10% + night lighting. Each stage has 2 unpaved short sections (approx. 80 meters, positions frozen by seed): Grip further −15%; Stage 3 waterlogged sections also reduce sliding threshold by −10 km/h (110 km/h, or 115.5 if aerodynamic upgrade is present). Weather and road surface changes only affect grip and sliding threshold, not wear and fuel consumption formulas.
- G10 Safety Car State Machine (frozen values in this package): State = green (normal) → deployed (safety car leading: full-course speed limit 80 km/h, overtaking prohibited, wear halved, lap times still counted) → pit_exit (enter pits after 1 lap under safety car) → green. Trigger conditions (satisfy one): ① Seed script window – deploy when passing Turn 3 on Lap 2 of Stage 2 (once per session); ② Cumulative collision events in the current lap within any stage ≥2 (including AI-to-AI collisions; this takes priority over the script window). During deployed state, overtaking incurs a 3-second penalty (G05), pit stops incur no penalty, and both AI and player are subject to the same restrictions; racing rules resume after exit.
- G11 Judgments and Independent Oracles (Frozen values for this package): Wear oracle—Balanced style running 1 consecutive lap must reduce grip by −8, Conservative −6, Aggressive −12; Penalty oracle—Cutting corners for advantage must incur a 5-second penalty counted in stage results; Pit stop oracle—2nd place entering pits takes 6 seconds (tire change) + 2 seconds (refueling), rank difference matches track position; Style oracle—A lap with A=5, B=0 and average lap speed 120 km/h must be judged Aggressive; A lap with A=0, B=0 and average lap speed 105 km/h must be judged Conservative. Any deviation is FAIL. fixed_seed=1040 freezes AI decision rhythm, track event scripts (including safety car script window), weather, and road surface sections.
- G12 Interrupt Recovery and Final Ranking (Frozen values for this package): 4 long-process checkpoints per lap (positions frozen by seed); Esc pause menu "Interrupt Save and Exit" writes a snapshot (lap number, position of nearest checkpoint in current lap, grip, vehicle damage, fuel, points, penalties, upgrade list, rank, safety car state, weather/event script progress, AI state) and returns to main menu; "Continue Season" restores to that checkpoint (snapshot diff=0 after restoration, stage settlement records unaffected); Cannot roll back after stage settlement is written to disk. Overall ranking = Descending order of accumulated points; ties broken by fewer total penalties; further ties broken by fewer withdrawn stages.

## 4. Controls and Input [I01–I07]

- I01 Keyboard/Mouse: W/A/S/D = Throttle/Steering/Brake; P = Pit request (enter pit lane at next corner); Space = Handbrake; Esc = Pause (includes interrupt save/withdraw from stage/restart); Settlement screen Enter = Continue; Restart screen R = Restart.
- I02 Input Semantic Boundaries: Pit request invalid outside pit lane; Cannot skip settlement before settlement; Input invalid during pause/settlement; Throttle invalid after fuel reaches zero (shutdown state).
- I03 No controller required; HUD always displays: Grip, Vehicle Damage, Fuel (% and warning color), Lap time delta, Penalties, Leaderboard (four cars), Current Rank, Current Lap (x/3), Safety Car State (green/deployed).
- I04 Input Priority: Pause and settlement states block all gameplay inputs; gameplay keys do not interfere when panels are open; multi-inputs in the same frame are settled in the order declared by each mechanism in §6.
- I05 Focus and Click-Through Rules: Clicking canvas captures input focus; Panel layer blocks click-through; Window losing focus automatically pauses (G12 pause semantics).
- I06 UI Required Display States: Display states required by various rules in this spec according to §3 G01 scales and §7 settlement fields (Grip/Vehicle Damage/Fuel/Penalty Time/Points/Rank/Lap Number/Safety Car).
- I07 Input Latency Target: Key press to visible vehicle feedback ≤100 milliseconds (Desktop P95, ≥30 samples per input type).

## 5. Event and Content List [L01–L04]

- L01 Generated Objects: 4 vehicles (player car + 3 AI, distinguishable by original shapes and liveries), 1 safety car, three tracks (Urban Street/Coastal/Night Battle Port), pit lane buildings and pit equipment (tire stacks/jacks/fuel pumps), starting light gantry, podium, leaderboard and upgrade panel, HUD.
- L02 Levels (Frozen layout): Three stages in fixed order; each track 2 km, 12 corner sections/lap, 4 long-process checkpoints/lap, 2 unpaved short sections; AI strategy rhythm, safety car script window, weather and road surface sections frozen by seed=1040; Pit lane entrance/exit positions frozen.
- L03 Targets/Interactables/Scene/UI Objects: Interface elements cited in this spec §3–§7 (menus/HUD/leaderboard/upgrade panel/settlement panel) and interactables (pit lane trigger volume, pit entry trigger, long-process checkpoints, corner section markers, safety car guide points) exist by category and are accessible at runtime; Collisions and trigger volumes are constructed by engine program objects, decorative models must not replace trigger volumes; Quantities and attributes follow corresponding G·M entries.
- L04 Frozen Requirements vs. Implementation Defaults vs. Generation Freedom: Numerical values and quantities explicitly stated in this spec are frozen requirements; presentation-layer aspects without specified values (decorative styling, color schemes, particle parameters, timbre) are generation freedom and must not be evaluated as missing; implementation default values must be clearly marked and comply with core mechanics. Sound effects are frozen requirements (delivered item by item per the F06 list; missing items count as FAIL).

## 6. Mechanism Systems [M01–M09]

- M01 Tire Wear and Style Classification (Core Mechanic)
  - input: Driving behavior (wear model accumulates A/B counts within lap, system)
  - precondition: In stage racing phase (S10)
  - state_change: End of lap, determine style via G07 classifier and settle wear (12/8/6, durability upgrade −20%); Grip thresholds and sliding judgments apply per G03
  - output: Change grip and lap time penalties per G03
  - observable: Per-lap style judgment events (A/B counts, average lap speed, classification), wear curve and lap time correlation stream
  - invalid_case: Unfinished laps do not settle wear (withdrawn stage records 0 points, no deduction); Classifier uses only intra-lap events, does not accumulate across laps
  - recovery: Pit stop tire change returns grip to 100 (M02); Reset/interrupt recovery retains settled wear
- M02 Pit Stop Maintenance and Refueling
  - input: Pit request P (effective within lane)
  - precondition: Vehicle is within pit lane trigger volume
  - state_change: Tire change 6 seconds + 2 seconds per 10% vehicle damage + refueling 2 seconds; Grip returns to 100 after tire change, fuel refilled to full; Position changes naturally based on time spent
  - output: Settle time spent and position difference per G04
  - observable: Pit stop events (details, time spent, entry/exit ranks) and position difference
  - invalid_case: P request outside lane invalid; No penalty for pit stops during safety car period (G10)
  - recovery: Pit stop restores tire/fuel/vehicle damage resources
- M03 Overtaking and Collision Rules
  - input: Distance judgment (system)
  - precondition: Racing phase
  - state_change: Both parties in collision receive +10% vehicle damage + mutual 3-second penalty; Cutting corners for advantage incurs 5-second penalty; Overtaking during safety car period incurs 3-second penalty
  - output: Count penalties and vehicle damage in stage per G05
  - observable: Penalty events (type, responsible vehicle, seconds) and collision count (Safety Car trigger condition B)
  - invalid_case: Light touch (relative speed <2 km/h) incurs no penalty and is not counted as collision
  - recovery: Vehicle damage can be repaired in pits; Penalties are not reduced by pit stops
- M04 Stage Points and Upgrades
  - input: Stage settlement (system) + Exchange click (player)
  - precondition: Stage completed (or withdrawal counts as 0 points)
  - state_change: Rank → Points (10/8/6/4) → Persistent across stages; Exchange upgrades (limit 1 per item per session) change next stage performance (Engine top speed 210/Aero threshold 126/Durability wear ×0.8)
  - output: Settle per G06
  - observable: Point settlement and upgrade list snapshot (evidence of cross-stage persistence)
  - invalid_case: Insufficient points rejects exchange; Duplicate exchange of same item rejected
  - recovery: Settlement written to disk cannot be rolled back; Interrupt recovery does not affect settled stages
- M05 AI Opponent Behavior (Fixed decision rules)
  - input: AI scheduling (evaluate rule table every tick, rhythm frozen by seed)
  - precondition: Racing phase
  - state_change: Execute per rule table—Kestrel (Aggressive): Pit threshold grip <30; Overtake condition = straight section ≥200 m and distance to car ahead ≤15 m and own vehicle damage <50%. Albatross (Conservative): Pit threshold grip <50; Brake point advanced by 10%; Only overtake if car ahead speed is below 70% of own speed. Gull (Balanced): Pit threshold grip <40; Overtake condition = straight section ≥200 m and distance to car ahead ≤10 m. All three obey safety car rules and fuel lower limit (refill to full at next pit stop if fuel <25%)
  - output: AI wear/fuel consumption per their constant styles (12/6/8 and 32/22/27%)
  - observable: AI decision logs (rule trigger details, strategy identifiable)
  - invalid_case: AI does not violate safety car no-overtaking rule; AI collisions also count towards safety car trigger conditions
  - recovery: AI does not return after withdrawal, ranks calculated based on finishers
- M06 Fuel Management
  - input: Driving behavior (fuel consumption settled per lap, G08)
  - precondition: Racing phase
  - state_change: Deduct fuel per style at end of lap (32/27/22%); Yellow warning at <15%; Shutdown and withdrawal at 0%
  - output: Settle fuel level and withdrawal per G08
  - observable: Fuel curve (end-of-lap settlement points) and warning events
  - invalid_case: Throttle invalid in shutdown state; Pit stop refueling is the only way to replenish fuel
  - recovery: Refill to full in pits; Withdrawal results in 0 points for the stage
- M07 Weather and Road Surface Changes
  - input: Stage/Section entry (system, seed frozen)
  - precondition: Positions frozen per L02
  - state_change: Stage-level weather (Sunny/Showers/Night Rain) Grip −10%; Unpaved short sections further −15%; Stage 3 waterlogged sections reduce sliding threshold by −10 km/h
  - output: Correct grip and sliding judgment per G09
  - observable: Weather and section event stream (entry/exit timestamps)
  - invalid_case: Weather and road surface do not change wear/fuel consumption formulas (only grip and threshold)
  - recovery: Leaving short section restores stage-level grip
- M08 Safety Car
  - input: Trigger condition judgment (system, G10)
  - precondition: Racing phase and conditions met (script window or lap collisions ≥2)
  - state_change: green→deployed (speed limit 80, no overtaking, wear halved) → lead for 1 lap → pit_exit → green
  - output: Change racing rules per G10
  - observable: Safety car state events (trigger condition, state, lap count, penalties)
  - invalid_case: Overtaking during deployed state must incur 3-second penalty; Pit stops unaffected
  - recovery: Rules resume after pit_exit; Interrupt recovery retains safety car state
- M09 Interrupt and Recovery (Long-process Checkpoints)
  - input: Player "Interrupt Save and Exit" / "Continue Season" (I01)
  - precondition: Pause menu (S15) or Main Menu (S08)
  - state_change: Save/Restore G12 snapshot (including safety car state and script progress); Restore to position of most recent long-process checkpoint
  - output: Verify snapshot diff=0 per G12
  - observable: Save/Restore events (checkpoint ID, snapshot field list)
  - invalid_case: Interrupt save invalid after stage settlement is written to disk (cannot roll back settled stages)
  - recovery: Corrupted save prompts restore options, does not silently clear

Cross-stage Consequence Table (L-tier special section; early states remain observable in later stages):

- K01 Phase A (Stage 1: Secure 1st place with an aggressive style: high points and high wear/high fuel consumption records saved to disk) → Phase B (Stage 2: Forced early pit stop due to low grip/low fuel, rank fluctuations, points continue to accumulate) → Phase C (Stage 3: Final ranking determination relies entirely on accumulated points from the previous two phases; early aggressive gains remain observable at the endgame); Verification method = Cross-phase retrospective probes: Stage 1 points/wear/fuel consumption snapshots → Stage 2 pit stop position differentials → Stage 3 final ranking comparison.
- K02 Phase A (Stage 1 settlement exchanges points for "Durability" upgrade) → Phase B (Stage 2/3 wear −20% per lap takes effect immediately, difference between lap time curve and wear curve is measurable) → Phase C (Upgrade benefit determines pit window and final rank in low-grip night battle environment); Verification method = Wear difference before/after upgrade + Night battle pit window comparison.

## 7. Success, Failure, and Recovery [V01–V05]

- V01 Success Condition: Ranked first in cumulative points after three stages (ties decided by G12) → Final ranking settlement (displays stage ranks, total penalty time, upgrade list, retirement records).
- V02 Failure Conditions: Final evaluation not reaching summit → Failure settlement; Vehicle damage 100% scrapped or fuel zero engine shutdown → 0 points for stage, retire but continue subsequent stages (if stages exhausted, enter final evaluation based on accumulated points); Player voluntary retirement has same semantics.
- V03 Recovery Semantics: Out of bounds/loss of control within stage → Reset to nearest long-flow checkpoint (timing continues, penalties not waived, wear/damage/fuel retained); Interrupt save and continue season within stage (G12); No rollback after stage settlement; Defeat triggers one-click restart with full reset (seed reproduction).
- V04 persistent_state: Persistent across stages (Points, upgrade status, total penalties, withdrawal records retained across stages; Stage settlement written to disk; Interrupt save stores intra-stage snapshots; Restart clears all).
- V04 Soft Lock and Unreachability Handling: no permanent soft lock — all key objectives can be reached through normal operations (pit stops restore resources, retiring skips the difficult segment), or the V02 failure path is triggered to enter the results; restarting from the results screen is the final recovery route.
- V05 persistent_state lifecycle: current action-level state settles immediately; current lap-level state (wear/damage/fuel/position) settles at lap end; current run-level state (points/upgrades/time penalties/retirement records) persists across race stages; restart clears everything.

## 8. World Setting and Creative Baseline [W01–W08]

- W01 World and Era Background: "Huantao Endurance Race" — the coastal city of Taolan Bay's annual three-day street endurance championship, where independent teams and city roads together write the endurance legend; only teams as fast in tires, fuel, and patience can reach the top.
- W02 Scene Location: Taolan Bay's three-stage course — Stage 1 through old town streets (dry afternoon), Stage 2 along the coastal boulevard (rain just stopped, wet reflections), Stage 3 night battle in the port area (night rain, lights and standing water); the pit area is set beside the coastal straight.
- W03 Player Identity and Current Mission Motivation: the player is a contracted driver of the independent team "White Sail Team", driving the No. 07 endurance race car, competing against three distinctly styled AI teams (Kestrel/Albatross/Grey Gull) for the cumulative points championship across the three stages.
- W04 Failure Cost and Ending Expression: not reaching the top＝the podium lights shine on others, the No. 07 car stops in the rain (C04 failure imagery); reaching the top＝podium spray, the team lifts the trophy (C04 victory imagery); retirement＝the race car is pushed back to the pit area, the lights go out (C04 retirement imagery).
- W05 Narrative Source: No. 07 Endurance Race Car＝White Sail Team's self-made LMP-style prototype; Kestrel/Albatross/Grey Gull＝totem liveries of the three AI teams; safety car＝the race organization's lemon-yellow lead car; pit area＝portable cabins and tire walls beside the coastal straight. All original, no naming after commercial works.
- W06 Visual Style and Color/Material: Urban endurance style with alternating sun and rain; Main colors = Tāolán Teal #2E6E7E, White Sail White #F2F4EF, Race Committee Gold #E8B84B, Warning Red #D9553F; Materials include asphalt wet-ground reflections, guardrail steel, tire wall rubber, and port night lights.
- W07 Environmental Atmosphere and Sound Language: sea breeze and low port hum as the base, switching to rain curtain in the night rain segment; sound language＝engine, tires, pit wrenches, fuel pumps, penalty prompts, radio prompts (F06 frozen list); mix priority: penalty/alarm ＞ radio ＞ pit ＞ engine ＞ rain ambience.
- W08 Story Expression Method: C01 race opening establishes the three stages and teams → C02/C03 process events (pit stops/safety car and weather) carry the endurance rhythm → C04 final imagery closes; narrative only packages, it does not change values.

## 9. Presentation, Camera, and Feedback [F01–F10]

- F01 Perspective and Camera: third-person chase camera (distance 7 meters, height 2.5 meters, FOV 62°), cockpit view as an optional presentation layer; C key resets the camera; in corner sections the camera slightly pre-looks toward the turn-in direction (0.3-second smoothing); the camera does not enter the guardrail; at 1920×1080 the HUD does not block the track ahead or the braking points, and at 1280×720 it stays readable (I03).
- F02 Key Operation Camera Changes: collision 0.3-second medium shake; during pit stops the camera switches to a top-down view of the pit area (skippable); when the safety car deploys the camera briefly switches to the safety car for 1 second; slip events swing the camera with the car for 1.5 seconds; can be disabled in settings (F09).
- F03 Input and Latency: See I07 (≤100ms P95); hit-stop does not change timing standard.
- F04 Environmental Persistent Effects: segment-level weather presentation (clear/rain curtain/night rain), sea surface reflections, port crane silhouettes, grandstand flags, pit area human figures; all are pure presentation layers.
- F05 Event Feedback Table (Event → Visual Effect → Sound Effect → End Condition, all frozen requirements):

| Event | Visual Effect | Sound Effect | End Condition |
|---|---|---|---|
| Start lights | Red lights light up in sequence → green light | start_light_beep | Start on green light |
| Lap completed | Lap number banner ＋ lap time delta | lap_complete_chime | Banner retracts |
| Grip <40 | HUD grip gauge turns orange | wear_warning (merged into the radio_alert pre-prompt tier) | Pit stop for tire change |
| Slip event | Rear swings ＋ smoke ＋ camera swing 1.5 seconds | tire_squeal_loop peak | Ends after 1.5 seconds of losing control |
| Fuel <15% | HUD fuel gauge turns yellow and flashes | fuel_warning | Pit stop for refueling |
| Fuel reaches zero | Engine sound cuts out ＋ car coasts | engine_loop fades out | Stops and retires |
| Corner cutting penalty | Penalty banner (+5 seconds) | penalty_beep | Banner retracts |
| Collision | Sparks ＋ 0.3-second medium shake | collision_crash | Ends after 0.3 seconds |
| Pit stop | Top-down pit camera ＋ tire change/refuel actions (skippable) | pit_wrench | Exits pit |
| Safety car deployed | Yellow flag full-screen banner ＋ camera switches to safety car 1 second | radio_alert | Yellow flag corner marker persists during deployed |
| Safety car exits | Green flag corner marker flashes twice | radio_alert (green flag tier) | green restored |
| Retirement | Retirement banner ＋ C04 retirement imagery | defeat_sting (retirement tier) | Enter in-segment retirement results |
| Overall results | C04 playback (reached top/not reached top imagery) ＋ overall results panel | victory_sting / defeat_sting | Enter overall results panel |

- F06 Key Sound Effect List (one_shot 9 items ＋ ambient loops 3 items, all frozen requirements): start_light_beep, lap_complete_chime, collision_crash, penalty_beep, radio_alert (shared by safety car/yellow flag/green flag/pit prompts, timbre tier switched per event), fuel_warning, pit_wrench, victory_sting, defeat_sting, timeout class merged into penalty_beep and not listed separately; ambient loops: engine_loop (pitch varies with speed), rain_loop (segments 2/3), tire_squeal_loop (slip/hard turning). No voice-over requirement (radio prompts are expressed with prompt-tone tiers).
- F07 VFX Informativeness and Occlusion Constraints: penalty banners, yellow/green flag corner markers, and fuel/grip alarm colors are informational VFX and must be clearly distinguishable; rain curtains and sparks must not occlude the HUD or braking points; a single full-screen occlusion outside of results ≤0.5 seconds.
- F08 Audio-Visual Sync: penalty sound and banner on the same frame; yellow flag sound and corner marker on the same frame; pit wrench sound and tire change action on the same frame; fuel alarm sound and yellow fuel gauge on the same frame.
- F09 Screen Shake: collision 0.3-second medium amplitude (6 px equivalent); slip 1.5-second slight sway; pause/results cancels unfinished shakes; can be disabled in settings (camera shake on/off).
- F10 Front-end Interface: title (Start Season/Continue Season/Settings/Quit) → racing HUD (grip/damage/fuel/lap time delta/time penalty/points table/position/lap number/safety car status, see I03/I06) → pause panel (Resume/Interrupt, Save and Quit/Retire This Segment/Restart/Settings) → segment results panel (position, points, time penalty, three exchange items and point costs) → overall results panel (each segment's position, total time penalty, upgrade list, retirement records, final ranking; Enter to restart); key state icons ＋ text used together; window focus loss auto-pauses.

## 10. Cutscene Videos [C01–C04]

- C01 Race Opening (Opening, 8 seconds, 1280×720@24fps)
  - Trigger timing: before the start of stage one when entering a stage for the first time in a new game, once per run
  - Content and character scenes: morning at Taolan Bay, four original race cars line up and appear, the pit area is cleared, three flash cuts of old town streets/coastal boulevard/port night view, finally stopping at the start light gantry
  - Asset correspondence: player car, three AI cars, safety car, and start light gantry share the same source as the in-game models
  - Skippable: Esc/Enter skips → goes directly into the start light countdown; playing through naturally → enters the start light countdown
  - State Consistency: Initial state consistent after skipping or natural completion; no game timer advances during playback
- C02 Pit Stop Event (Event, 5 seconds, 1280×720@24fps)
  - Trigger timing: inserted once when the player's first pit stop of the run completes (picture-in-picture, does not interrupt operations), at most once per run
  - Content and character scenes: top-down view of the pit area, jack lifting the car, tire change and fuel nozzle actions, exiting the pit and merging into traffic
  - Asset correspondence: pit area buildings and equipment, player car share the same source
  - Skippable: Esc/Enter to skip → immediately return to driving view; natural completion → auto return
  - State Consistency: Does not interrupt driving control; game timer progresses normally during playback
- C03 Safety Car and Weather Event (Event, 5 seconds, 1280×720@24fps)
  - Trigger timing: inserted once when the safety car is deployed for the first time in the run (picture-in-picture), at most once per run
  - Content and character scenes: yellow flag waving, safety car driving out to lead, rain curtain sweeping across the coastal track, traffic bunching into a line
  - Asset correspondence: safety car, track share the same source as the in-game models
  - Skippable: Esc/Enter skips → returns immediately; playing through naturally → returns automatically
  - State Consistency: Does not interrupt driving control; game timer progresses normally during playback
- C04 Final Settlement (Ending, 7 seconds, 1280×720@24fps, multiple imageries share the entry)
  - Trigger timing: when V01/V02 hold, before the overall results panel appears, once per run
  - Content and character scenes: reaching the top imagery＝podium spray, White Sail Team raising the cup; not reaching the top imagery＝podium lights shining on others, the No. 07 car stopped in the rain; retirement imagery＝the race car pushed back to the pit area, lights going out (play one according to the actual final state)
  - Asset correspondence: podium, player car, pit area share the same source
  - Skippable: Esc/Enter skips → goes directly into the overall results panel; playing through naturally → enters the overall results panel
  - State Consistency: Triggers only after actual V01/V02; no game timing advances during playback

## 11. Scope and Positive Capability List [N01–N06]

- N01 Gameplay Capability: the player can drive the endurance race car through the three stages (M01–M03/M07), manage tires/damage/fuel and decide on pit stops (M02/M06), compete for position under safety car and weather events (M08), and exchange points for upgrades that change performance in later stages (M04), reaching the top of the overall results by cumulative points (V01).
- N02 Flow and Interface Capability: main menu (including continue season), start, racing, pit stop, segment settlement and exchange, overall results, retirement settlement, pause (including interrupt save and continue season), one-key restart all have real entry points.
- N03 Presentation Capability: C01–C04 videos, F04 persistent environment, all rows of the F05 event feedback table, F06's 12 sound effects, F09 shake and settings toggle.
- N04 Input Scope: Keyboard is complete input method; Mouse is menu auxiliary; Gamepad/touch are presentational layer extensions, not included in acceptance denominator.
- N05 Audio Scope: F06 Frozen Sound Effect List (9 one_shot + 3 ambient loops); no voiceover required.
- N06 Presentation Layer Freedom: Non-frozen decorative styles, color schemes, particle parameters, and timbres are generation freedoms, handled by L04, and not evaluated as missing.

## 12. Reference Image Binding [A01–A02]

- A01 Binding Principle: reference images only constrain the shape, color scheme, and proportions of the corresponding asset, not the track layout (corner sections/checkpoints/unpaved areas follow this spec's L02 and the seed); R conditions provide images/ reference images, N conditions have only text descriptions, and evaluation must not add extra deductions because an N condition has no visible reference.
- A02 Binding Table (File → Object):

| Reference Image | Bound Object | Usage |
|---|---|---|
| images/ref_endurance_car_player_sketch.png | No. 07 player endurance race car | 3D_object image_to_3d |
| images/ref_pit_lane_sketch.png | Coastal pit area building group | 3D_object image_to_3d |
| images/ref_safety_car_sketch.png | Race organization safety car | 3D_object image_to_3d |
| images/ref_scene_coast_track1_sketch.png | City street track (clear) | 3D_scene image_to_scene |
| images/ref_scene_coast_track2_sketch.png | Coastal boulevard track (showers) | 3D_scene image_to_scene |
| images/ref_scene_coast_track3_sketch.png | Night port track (night rain) | 3D_scene image_to_scene |

The reference images are 1024×1024 concept sketches without text. Repainted versions may replace the original sketches at the same paths.

## Additional task requirements

Follow the requirements below. You may choose unspecified decorative details. Include every listed asset and lifecycle.

### Minimum Contract for Story and Flow
- **Player Identity and Current Conflict**: Use characters/world/conflict from §1, §8 as the sole narrative entry; start must let player know "who I am, what problem to solve now".
- **Phased Goals**: Must have actionable phased goals, at least one state change/upgrade, and close the loop in §7 victory, defeat, and restart entries; cannot generate only a resultless scene demo.
- **Result Continuity**: Victory/Defeat must have clear result text or presentation, and return to restart, pause, or title entry; video, audio, and VFX must not advance incomplete gameplay states.

### Required assets and tasks
- scene: 3; must generate coherent playable spaces, no lower-half text, collage panels, object lineups, or UI.
- object: 9 (text-to-3D 6, image-to-3D 3); object task assets are: endurance_car_player, endurance_car_red_kite, endurance_car_albatross, endurance_car_gull, safety_car_lemon, pit_building_kit, pit_equipment_set, start_light_gantry, podium_stage. Only one object is allowed per item; composites must be split into separate tasks.
- motion: 1; covered action: pit_stop_service.
- video/audio/mechanic/UI: 4/12/1/1 tasks respectively; if any item is 0, it may only be an N/A explicitly stated in this case, and must not be silently omitted.

### Video / Motion / Audio Lifecycle
- For each Video item, `trigger`, `start_condition`, `duration_sec`, `skippable`, `skip_behavior`, `end_condition`, and the next game state to enter must be clearly specified; timers must not be secretly consumed or combat/quest values altered during playback.
- For each Motion item, `source_asset`, `trigger`, `start_condition`, `duration_sec`, `loop`, `end_condition`, and `cancel_behavior` must be clearly specified; motions must be bound to corresponding input/mechanic events and cannot simply be labeled as "walk animation".
- For each Audio item, trigger event, duration, `loop`, `stop_condition`, priority, and ducking must be clearly specified; key hit/feedback sounds must be synchronized with event frames, and handling during pause/resolution must follow §9.

### Mechanic / UI / Game Feel
- Mechanic JSON pairs with §1–§7: every input must have precondition, state_change, feedback, and next_state; failure/disabled branches must be explained.
- UI JSON pairs with §9/F10: HUD, menus, resolution, pause, and error/disabled states must have state binding; key states cannot be expressed by color alone.
- Game Feel Freeze: camera follow/composition, FOV, collision/occlusion, camera adjustments, and camera shake must be described in §9; vibration feedback must specify trigger, intensity, and duration, provide a disable setting, and not affect hit detection.

### VFX Timing Contract
Each visual effect must clearly specify `trigger event`, wind-up/anticipation, active window, duration, end condition, interrupt/cancel conditions, and synchronization relationships with camera shake, sound effects, and UI; hit effects, failure effects, and victory effects cannot simply be described as "has particles".

## Part C — Task contract for G040 (controls, state, sounds)

**Adaptation notes.** Unreal C++/Enhanced Input/Behavior Trees map to GDScript, Godot input actions and your own AI
state machines/decision tables. All Part B numbers (3 stages × 3 laps × 2 km, 12 corners, 4 checkpoints, wear 12/8/6,
grip thresholds, sliding thresholds, pit timings, fuel rates, collision/corner-cut/safety-car penalties, points
10/8/6/4, upgrades and costs, style classifier, safety-car state machine, weather/surface effects, interrupt save) are
mandatory. Stage 3 may be called **"Night Harbour"**. Collisions are racing contact only (no crashes with injuries, no
fire, no explosions); a scrapped car simply retires to the pit with a tow flag.

**Keys:** `W` throttle · `S` brake · `A`/`D` steer · `SPACE` handbrake · `P` pit request · `C` cycle camera
(chase/bumper) · `ESC` pause. Pause panel: `ESC` resume · `I` interrupt save and exit to title · `Q` withdraw from the
stage (0 points for it) · `R` restart the season.
Title: `ENTER` new season · `C` continue season (from the interrupt save) · stage settlement: `ENTER` continue ·
upgrade exchange: `1` Engine · `2` Aerodynamics · `3` Durability · `ENTER` continue without (one purchase per screen) ·
final evaluation/restart screen: `R` restart.

**Implementation defaults:** units metres and km/h on the HUD; the player car is in group `player` (player_id 1);
AI cars `Kestrel`, `Albatross`, `Gull` (styles aggressive/conservative/balanced). Use your own original team livery names.

**`sl_state()` keys:**
- `phase`: `title` | `intro` | `grid` | `race` | `pit` | `stage_result` | `upgrade` | `final`; `paused`; `seed`;
  `stage` (1..3), `lap` (1..3), `weather` (`dry` | `showers` | `night_rain`), `safety_car` (`green` | `deployed` | `pit_exit`)
- `car`: `{pos: [x,y,z], speed_kmh, grip, damage_pct, fuel_pct, style_last_lap, sliding (bool), in_pit_lane, pit_requested,
  checkpoint, corner_entries: [last lap's entry speeds], penalties_s, laps_done, retired ("" | "scrapped" | "fuel" |
  "withdrawn")}`
- `ai`: list of `{name, style, pos: [x,y,z], lap, grip, fuel_pct, damage_pct, retired, penalties_s}`
- `standings`: list of `{name, rank, gap_s}` (live); `lap_log`: list of `{stage, lap, time_s, style, high_load_corners,
  penalty_events, avg_kmh, wear, fuel_used}`
- `points`: {name: points}; `upgrades`: list (`engine` | `aero` | `durability`); `stage_results`: list per finished stage of
  `{stage, ranks: {name: rank}, points: {name: n}, penalties: {name: s}}`
- `save`: `{exists, stage, lap, checkpoint, snapshot_digest}`; `state_digest` (hash of the interrupt-snapshot fields)
- `result`: "" | `win` (first in cumulative points after 3 stages, ties per G12) | `loss`; `final_rank`; `overall`: list of `{name, points, penalties_s, withdrawn}`
- `records` (A5); `events`: latest ≤50 `{t, type, ...}` (`lap`, `style`, `collision`, `penalty`, `corner_cut`, `slide`,
  `pit_in`, `pit_out`, `fuel_warning`, `safety_car`, `overtake`, `retire`, `stage_end`, `upgrade`, `save`, `load`,
  `final`)

**Sound events** (group `sfx`, meta `event`): `start_beep`, `lap_chime`, `collision`, `penalty_beep`, `radio_alert`,
`fuel_warning`, `pit_wrench`, `victory_sting`, `defeat_sting`, `engine_loop`, `rain_loop`, `tire_squeal_loop`.
