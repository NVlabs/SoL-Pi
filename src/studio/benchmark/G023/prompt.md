# Task G023: "Supply Dispatch for the Alpine Rescue Line"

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

# "Supply Dispatch for the Alpine Rescue Line" | Input Specification for Single-Lane Meeting Transport Dispatch Mechanism

```yaml
case_id: G023
title: Supply Dispatch for the Alpine Rescue Line
category: Strategy / Base Assault
tier: M
engine: godot
paired_conditions: [R, N]
required_real_clients: 1
fixed_seed: 1023
spec_version: v3
```

## 0. Title, Version, and Usage Instructions

- Title: "Supply Dispatch for the Alpine Rescue Line"
- Version: mechanics-v3
- Runtime engine: **Godot 4.8** on Linux, as specified in Part A
- Camera: strategic top-down view with focus and return to the full map
- Input: keyboard and mouse, including click to dispatch or reassign
- Originality Boundary: Public domain mechanisms for transport dispatch may be reused; all names, scenes, copy, and art in this work are original, without using any names, characters, or designs from commercial works.
- Rule Priority: Global values and rules in this document > Mechanism Chapter > Road Network Instances > Generator Free Supplements; unspecified values may serve as explicitly marked configuration defaults and must not be disguised as established requirements of this document.
- This document is for game generation models, aiming to output a playable supply network dispatch game; existence of the document does not equal completed gameplay; static pages or demo videos alone cannot prove playability. fixed_seed=1023 freezes dispatch interruption events and road network.

## 1. Positioning and Complete Flow [S01–S06]

- S01 Type: Single-match supply network scheduling (transport team command), single-player single-match, 600-second rescue window. Capabilities included in this test case: Vehicle dispatch and reassignment, single-line meeting right-of-way reservation, partial unloading and surplus return conservation, road closure and rerouting, deadlock detection and rearrangement recovery, supply interruption and 600-second settlement, opening/interruption/settlement videos, dispatch feel presentation layer.
- S02 Core loop in one sentence: Consumption forecast → Dispatch transport teams → Meeting and right-of-way scheduling → Partial unloading/surplus return → Handle interruptions → Maintain front line until 600 seconds.
- S03 Flow: Title → Start (play C01 before first entry) → Low-intensity maintenance phase → Interruption response phase (road closure at t=180/360 seconds) → Peak consumption phase → 600-second settlement (play C03 before panel) → Restart or return.
- S04 Minimum complete flow: Dispatch interface, right-of-way/meeting visualization, interruption events, inventory panel, 600-second win/loss settlement, restart must all exist with real entry points.
- S05 Failure Recovery Entry: Any node supply interruption timeout or insufficient inventory at 600 seconds results in loss → settlement and restart; in-match interruptions are handled via reassignment/detour (no loss); deadlocks are resolved by system rearrangement (red line); Esc pauses.
- S06 Coupled Edge Overview for This Match: E01 Consumption System → Dispatch System (inventory drives dispatch frequency); E02 Interruption System → Dispatch System (road segment failure changes right-of-way and rerouting); see §6 M01/M03.

## 2. Complete Core Loop and Phases [S07–S12]

- S07 Launch and Title
  - input: System startup loading complete (trigger: system); Player presses Enter/clicks "Start"
  - precondition: Build is launchable and resources are loaded
  - state_change: Enter "Title" state; play opening video per §10 C01 on first start
  - feedback: Title interface presented according to §9 F10
  - next_actions: Enter "Start"
  - outcome: No cross-match state written
- S08 Start (Initial Inventory for Three Nodes)
  - input: Click to dispatch/set destination (Trigger: Player)
  - precondition: In gameplay state
  - state_change: Three transport trucks on standby; Outposts A/B/C initial inventory 20; start dispatch commands enter the dispatch queue
  - feedback: Road network and meeting status panel (F10)
  - next_actions: Enter "Low-Intensity Maintenance Phase"
  - outcome: Consumption begins to accumulate
- S09 Low-Intensity Maintenance Phase
  - input: Dispatch/Reassign/Recall (Trigger: Player); Inventory deducts 1 every 30 seconds (Trigger: System)
  - precondition: In playing state and not paused/settling
  - state_change: Settle each time step according to §6 M01–M04 (G06 order: road events → arrival/unloading → consumption → interruption/settlement check); inventory, right-of-way, and vehicle positions update in real time
  - feedback: According to §9 F05 (route preview, unloading beacon, truck dust)
  - next_actions: t=180 seconds → "Interruption Response Phase"
  - outcome: Conservation ledger reconciled step by step
- S10 Interruption Response Phase
  - input: Reassign/Detour/Wait (Trigger: Player); Interruption events triggered by seed (Trigger: System)
  - precondition: t=180 seconds avalanche closes A-B, t=360 seconds landslide closes B-C (each for 30 seconds)
  - state_change: Road segment closed → en-route vehicles allowed to depart, new reservations prohibited during closure; affected vehicles reroute or remain stranded; first interruption triggers playback of interruption video per §10 C02
  - feedback: According to §9 F05 (road closure warning, detour arrows, rearrangement prompt)
  - next_actions: After second interruption at t=360 seconds → "Peak Consumption Phase"
  - outcome: Risk of supply interruption rises, dispatch pressure increases
- S11 Peak Consumption Phase and 600-Second Settlement
  - input: Continue dispatching (Trigger: Player); 600-second endgame judgment (Trigger: System)
  - precondition: In gameplay state
  - state_change: **After settling the 600-second time step in the order specified in G06**: If any outpost inventory ≤0 → immediate insufficient_final_stock failure (do not wait for extra 60 seconds); If all three stations have inventory >0 and no supply interruption was triggered previously → Success
  - feedback: Settlement panel displays inventory at each station, total arrivals, average wait time, and reasons
  - next_actions: Restart or Return
  - outcome: Determined per §7 V01/V02
- S12 Pause
  - input: Esc (Trigger: Player); Window loss of focus auto-triggers (Trigger: System)
  - precondition: In gameplay state
  - state_change: Pause overlay opens, simulation time (including consumption/interruption timers/right-of-way retention) freezes
  - feedback: Pause panel (Continue/Restart/Return/Settings)
  - next_actions: Continue → Return to gameplay
  - outcome: State is consistent field-by-field after resumption

## 3. Numerical Standards and Global Rules [G01–G06]

- G01 Unified Scale: Material units are integers; inventory and capacity are integers; time uses game simulation seconds (frozen when paused); speed in meters/second.
- G02 Frontline and Consumption (Frozen values in this package): Three frontline outposts A/B/C, each consumes **1** every 30 simulation seconds (=2/minute); Initial inventory **20** each, Capacity **40**; Inventory reaches zero and persists for **60 seconds** → Supply interruption results in loss (in-match). See G06 for 600-second settlement exception.
- G03 Transport and Conservation: **Base supply is infinite (local fixture condition)**; 3 transport trucks, capacity **10**, speed 2 meters/second on single-lane segments; Depart from supply base; Node receipt amount = **min(vehicle load, 40−inventory)** (partial unloading); Unloaded portion remains on truck and returns to base ledger upon return; Conservation ledger records actual receipt, actual consumption, remaining cargo, and base recovery—**cannot count planned 10 as all arrived**. Independent conservation oracle example: A node receives 10 in 1 minute, consumes 2 → Inventory +8 (20→28); When inventory is 35 and a truck with 10 arrives → Receive 5, return 5 to base, inventory 35→40.
- G04 Single-Lane Right-of-Way (Frozen values in this package): Only one vehicle may occupy each single-lane segment at a time (mutual exclusion); Opposing vehicles must reserve right-of-way—**reserve only the next edge, release immediately upon departure**; Successful reservers pass, failures yield and wait; Waiting events record wait duration.
- G05 Road Network and Interruptions: Four bidirectional single-lane edges fixed as Base-A 60m, A-B 60m, B-C 60m, C-Base 90m; Nodes can hold multiple vehicles; Interruptions close A-B at **t=180 seconds** and B-C at **t=360 seconds**, each lasting **30 seconds**; En-route vehicles allowed to depart, new reservations prohibited during closure; Reopen after restoration.
- G06 Settlement, Deadlock Red Line, and Same-Frame Ruling: Match duration **600 seconds**; Fixed order for each time step—**first road events and vehicle arrival/unloading, then consumption, then check for supply interruption/600-second settlement**; If any inventory ≤0 at the 600-second time step → immediate insufficient_final_stock failure (do not wait for extra 60 seconds). Deadlock: Circular waiting persisting for **5 seconds** triggers rearrangement—prioritize earlier task time, then sort by vehicle ID, cancel unoccupied reservations; **at least one vehicle gains right-of-way and advances within 10 seconds of trigger**; Permanent deadlock is an implementation defect red line (record FAIL), do not fabricate game victory. fixed_seed=1023 freezes dispatch interruptions and road network. Esc pauses and freezes all simulation timers; Space issues tactical pause orders (allows queuing commands, does not advance state).

## 4. Controls and Input [I01–I07]

- I01 Keyboard/Mouse: Click base/node + vehicle = dispatch and destination setting; Click vehicle = reassign/recall; Space = issue tactical pause order (queue commands); Esc = pause; Enter on settlement screen = restart.
- I02 Input Semantic Boundary: Reassigning a vehicle while cargo is unloaded only changes subsequent route; Reservation requests for interrupted road segments automatically fail and switch to waiting; Illegal clicks (no vehicle/no road) are rejected with no side effects; Input is invalid during pause/settlement.
- I03 Keyboard and mouse are the complete input methods; Road network and meeting status must have a visible panel.
- I04 Input Priority: Pause and settlement states block all gameplay input; Multiple inputs in the same frame are settled in the order declared by each mechanism in §6.
- I05 Focus and Blur: Click canvas to capture input focus; Panel layer blocks click-through; Window blur auto-pauses.
- I06 UI mandatory display states: Inventory at three stations (integers), load and status of each vehicle (loaded/empty return/waiting/right of way), currently occupied and reserved edges, interruption status and remaining recovery time, match time (600-second countdown), deadlock rearrangement prompt.
- I07 Input Latency Target: Click to visual feedback ≤150 milliseconds (WebGL standard, P95, ≥30 samples/category).

## 5. Road Network and Content List [L01–L04]

- L01 Generated Objects: 1 Supply Base (per A01 reference image); 3 Frontline Outposts (per A02 reference image); 3 Transport Trucks (procedural vehicle animation); 4 Single-lane road surface modules (60/60/60/90 meters); 2 Rockfall obstacle modules (avalanche/landslide interruption points); Mountain decorations are presentation layer.
- L02 Road network (code block frozen scope):

```text
Road Network: Base + Three Nodes (A/B/C) + Four Bidirectional Single-Lane Edges
Edge Lengths: Base-A 60m, A-B 60m, B-C 60m, C-Base 90m; Nodes can hold multiple vehicles
Single-Lane Mutual Exclusion: Only one vehicle occupies each edge at a time; Reserve only the next edge, release immediately upon departure
Interruptions (frozen by seed=1023): t=180s close A-B (avalanche), t=360s close B-C (landslide), each lasting 30 seconds
En-route vehicles allowed to depart; New reservations prohibited during closure; Reopen after restoration
Vehicle capacity 10, speed 2m/s; Node capacity 40, initial 20
```

- L03 Targets/Interactables/Scene/UI Objects: Interface elements referenced in §3–§9 (dispatch/road network/inventory/settlement panels) and interactables (base, outposts, vehicles, road segments) exist by category and are accessible at runtime; Quantity and attributes correspond to respective G·M entries.
- L04 Frozen Requirements vs. Implementation Defaults vs. Generation Freedom: Values and quantities explicitly written in this spec are frozen requirements; decorative styles, color schemes, particle parameters, and sound tones without specified values are generation freedom and must not be evaluated as missing; implementation default values must be clearly marked and comply with core mechanics. Deliver layout_manifest.json (instance IDs, coordinates, colliders, passability relations, script event tables, seed and hash; diff=0 for restarts with same version and seed; decorative scene.glb does not replace numerical levels, navigation maps, or colliders).

## 6. Mechanism System [M01–M04]

- M01 Consumption and Supply Reconciliation (Core Mechanism)
  - input: System settles step by step (Trigger: System)
  - precondition: In gameplay state
  - state_change: Outposts deduct 1 every 30 seconds; Arrivals replenish; Time step order follows G06 (road events → arrival/unloading → consumption → check)
  - observable: Step-by-step conservation ledger of "actual receipt/actual consumption/inventory increment/remaining cargo return/base recovery" (tolerance 0)
  - invalid_case: Receipt exceeding capacity is clamped (min(vehicle load, 40−inventory)); Negative inventory is unreachable
  - recovery: Dispatch resupply; Supply interruption follows V02
- M02 Single-Lane Meeting and Right-of-Way (Core Mechanism)
  - input: Opposing vehicles enter the same single-lane segment (system reservation judgment) (Trigger: System)
  - precondition: Target edge is unoccupied and not closed
  - state_change: Reserve only the next edge; Successful reservers pass, failures yield and wait; Release right-of-way immediately upon departure; Single-lane mutual exclusion is not broken
  - observable: Right-of-way reservation ledger (including edge ID, vehicle ID, reservation result) and wait duration events
  - invalid_case: New reservations for occupied edges automatically fail and switch to waiting; No side effects
  - recovery: Re-reserve after opposing vehicle departs
- M03 Road Interruption and Rerouting (Core Mechanism)
  - input: Seed-scheduled events (t=180/360 seconds) (Trigger: System)
  - precondition: Corresponding edge exists and is currently open
  - state_change: Road segment closed for 30 seconds → En-route vehicles allowed to depart, new reservations prohibited; Affected vehicles reroute (detour) or remain stranded; Reopen after restoration and allow new reservations
  - observable: Interruption/restoration events and rerouting trajectories (reroute_arrow)
  - invalid_case: Reservations for this edge automatically fail during closure
  - recovery: Detour via unclosed edges or wait for restoration
- M04 Deadlock Detection and Rearrangement (Core Mechanism)
  - input: Circular waiting detection (Trigger: System)
  - precondition: Existence of a reservation cycle of mutual waiting
  - state_change: Persisting for 5 seconds triggers rearrangement—prioritize earlier task time, then sort by vehicle ID, cancel unoccupied reservations; At least one vehicle gains right-of-way and advances within 10 seconds of trigger; Permanent deadlock is a defect red line
  - observable: Deadlock detection and resolution events (including involved vehicles and sorting basis)
  - invalid_case: Non-circular waiting does not trigger
  - recovery: Continue dispatching after rearrangement; Settlement and restart is the final outlet

System coupling edges (gameplay-required, reproducible):

- E01 from_system=Consumption System → to_system=Dispatch System; changed_state=Frontline consumption rate and inventory determine the necessary frequency and volume of dispatch (supply interruption forces dispatch); Verification method=Stop dispatch and compare against consumption curve, state_before (inventory) and state_after (interruption moment) are predictable.
- E02 from_system=Interruption System → to_system=Dispatch System; changed_state=Road segment failure alters available right-of-way, reservation results, and rerouting decisions; Verification method=Compare the reservation sequence of the same dispatch plan before and after the interruption (state_before/after).

## 7. Success, Failure, and Recovery [V01–V06]

- V01 Success Condition: At the end of the 600-second settlement time step, inventory at all three nodes is >0 (no supply cut-off) → Victory Settlement (display inventory per station, total arrivals, and average wait time).
- V02 Failure Condition: Inventory at any node in the game drops to zero and remains there for 60 seconds → Supply Cut-off Defeat (specify node); **At the 600-second time step, if any inventory ≤0 → immediate insufficient_final_stock failure (do not wait for an additional 60 seconds)**; Permanent irrecoverable deadlock is a defect red line (record FAIL, do not fabricate victory).
- V03 Recovery Semantics: Interruptions handled via reassignment/detour (in-game); deadlocks resolved by system rearrangement; one-click restart after defeat resets everything.
- V04 persistent_state: None (full clear on restart; inventory/road conditions/team status are retained only within the session).
- V05 persistent_state lifecycle: Action-level instant settlement; session-level state retained within session, cleared on restart; no cross-session retention.
- V06 Soft lock and unreachable handling: Deadlock reordering guarantees at least one vehicle advances within 10 seconds via red line; automatic recovery after 30 seconds of interruption; 600-second cap provides a clear endgame; restart from the settlement screen serves as the final recovery path; missing recovery entry points must not be interpreted as normal failure.

## 8. World Setting and Creative Baseline [W01–W08]

- W01 World and Era Background: Snowline supply must not be interrupted—the four single-lane mountain roads of the high-altitude rescue line are the only passage in winter, and every closure during avalanche season may cause outposts to run out of food.
- W02 Scene Location: Mountain supply network (base at the foot of the mountain, three high-altitude outposts, four single-lane mountain roads, with mist swirling above the snowline).
- W03 Player identity and current mission motivation: The player is a supply dispatcher; the motivation is to allocate three transport trucks within a 600-second rescue window to maintain supplies for three stations amidst road interruptions and limited inventory.
- W04 Failure cost and ending expression: Success = Three stations survive 600 seconds, rescue window closes (C03 Victory Imagery); Failure = Supply cut-off/settlement inventory insufficient, snow line blockade (C03 Failure Imagery); Deadlock reordering implements the red line guarantee without narrative packaging.
- W05 Narrative source: Transport trucks = Modified trucks from high-altitude mule teams; Outposts = Rescue lookout posts; Single-lane edges = Cliff-side plank roads; Interruption = Avalanches and landslides; Right-of-way = Passing reservation signal lights. All original.
- W06 Visual Style and Color/Material: High-altitude snowline style; Main colors = Snow White #EAF2F8, Rock Blue-Grey #4A6F8C, Signal Orange #E4762C, Pine Green #6E8F5A, Warning Red #C0392B; Materials include weathered rock, anti-slip chains, and canvas cargo boxes.
- W07 Environmental atmosphere and sound language: Mountain wind and distant muffled avalanche sounds as background; Sound effect language consists of "dispatch signal + route closure warning + detour prompt + unloading beacon + deadlock reorder alarm"; all sound effects delivered per the §9 F06 frozen list; Mixing priority: Supply cut-off/deadlock alarms > Interruption/detour > Unloading/dispatch > Environmental mountain wind.
- W08 Storytelling method: Opening video (C01) explains the snow line and rescue objectives → Interruption video (C02) carries the narrative process of road closure → Settlement video (C03) concludes; Narrative prompts do not block control or change values; Early failure allows direct entry to the failure ending.

## 9. Presentation, Camera, and Feedback [F01–F10]

- F01 Perspective and camera: Strategic top-down camera supports line focusing and returning to global view; Detour preview uses smooth paths without flickering (FEEL01); Camera reset occurs only during explicit scene cuts/resets.
- F02 Key operation camera changes: Interruption events slightly zoom in on the corresponding road segment for 0.05s; Deadlock reordering causes slight shake; Provides "Camera Shake On/Off" and "Reduce Motion Effects" settings (disabling does not affect judgment or values).
- F03 Input and Latency: See I07 (≤150ms WebGL P95); frame stalls do not change timing metrics.
- F04 Persistent environmental effects: Snow drifting on mountain paths, flowing clouds and mist, outpost chimneys, vehicle anti-skid chain dust. Purely presentational, not involved in judgment.
- F05 Event Feedback Table (Event → Visual Effect → Sound Effect → End Condition, all frozen requirements):

| Event | Visual Effect | Sound Effect | End Condition |
|---|---|---|---|
| Dispatch confirmation (dispatch) | Route preview lights up + vehicle departure dust | Dispatch signal sound | Vehicle enters road segment |
| Right-of-way reservation success | Green light on edge + reservation line | None (light conveys) | Departure releases |
| Passing wait | Vehicle stops to yield + wait bubble | None (panel conveys) | Gains right-of-way |
| Road closure (route_blocked) | Red X on edge + falling rock dust curtain | Closure warning sound | 30-second recovery |
| Detour confirmation (reroute_arrow) | New path arrow expands smoothly | Detour prompt sound | Arrival or re-detour |
| Unloading (delivery_beacon) | Outpost beacon rises + inventory number jumps | Unloading beacon sound | Unloading complete |
| Remaining cargo return | Vehicle turns around + base recovery number | Return soft chime | Returned to account |
| Deadlock reorder (deadlock_warning) | Involved vehicles marked + sorting prompt | Deadlock alarm sound | Advance within 10 seconds |
| Supply cut-off alarm | Outpost red light pulse + edge warning | Supply cut-off alarm sound | Judgment failure settlement |
| 600-second settlement | Three-station inventory settlement banner | Victory/Failure sound | Enter settlement |

- F06 Key sound effect list (9 one_shot + 1 ambient loop, all frozen requirements): Dispatch signal sound, closure warning sound, detour prompt sound, unloading beacon sound, remaining cargo return sound, deadlock alarm sound, supply cut-off alarm sound, victory horn, failure bass tone; Ambient loop: High-altitude mountain wind. No voiceover requirements. Vibration events to dispatch log ≤50ms, log contains source_event_id/monotonic time/amplitude/duration_ms/channel/device_available; When no vibration hardware is present, verify dispatch and disable behavior, do not claim physical motor has vibrated.
- F07 VFX informativeness and occlusion constraints: Route preview, reservation green light, closure red X, inventory numbers, and deadlock markers are informational VFX and must be clearly distinguishable; Particles must not occlude vehicles or road segment judgment; Non-settlement single full-screen occlusion ≤0.5 seconds.
- F08 Audio-visual synchronization: Closure warning sound and red X on the same frame; Unloading sound and beacon on the same frame; Deadlock alarm and marker on the same frame; Settlement sound and banner on the same frame.
- F09 Screen shake: Slight shake for interruption/deadlock reorder (≤ 1.5% of screen height); Pause/settlement/restart cancels ongoing shake and effects; Settings can disable (FEEL04).
- F10 Front-end interface: Title (Start/Settings/Exit) → Dispatch HUD (I06 full items + road network panel) → Settlement panel (station inventory/total arrivals/average wait/reason/restart/return) → Pause panel (Continue/Restart/Return/Settings, Space for tactical pause queue); Key status icons combined with text; Window loss of focus auto-pauses; Narrative beat prompts do not block control.

## 10. Cutscene Videos [C01–C03]

- C01 Snow Line Supply Order (Opening, 5 seconds, 1280×720@24fps)
  - Trigger timing: Once per session, before entering the start from the title screen for the first time
  - Content and character scene: Panoramic view of the snow line mountain path—lights at the base camp and chimneys of three outposts echo each other in the distance, a team of modified trucks attaches anti-skid chains, camera pushes along the single-lane plank road towards the outposts in the mist
  - Asset correspondence: Supply base, transport trucks, outposts share source design with in-game models/textures
  - Skippable: Enter/Space or Skip button → Directly enter start; Natural completion → Enter start
  - State Consistency: Hash of initial state is identical after skip or natural completion; no game timing advances during playback
- C02 Avalanche Road Closure (Event, 5 seconds, 1280×720@24fps)
  - Trigger timing: Once per session, at the first road closure of the session (t=180 seconds avalanche)
  - Content and character scene: Avalanche cascades down the mountainside engulfing the A-B plank road, red X warning lights up, en-route trucks turn around after leaving to find a detour, detour arrows expand along alternate edges
  - Asset correspondence: Single-lane road surface, rockfall obstacles, transport trucks share source with in-game models
  - Skippable: Esc/Enter to skip → Directly continue dispatching (closure state maintained); Natural completion → Continue dispatching
  - State Consistency: Simulation time freezes during playback, restores to pre-freeze state instantly upon completion
- C03 Rescue Window (Ending, 6 seconds, 1280×720@24fps, shared dual imagery for win/loss)
  - Trigger Timing: Once per run, after V01 or V02 is established, before settlement panel appears
  - Content and character scene: Victory imagery = 600-second window closes, three station beacons light up simultaneously, convoy honks in the snow glow; Failure imagery = Outpost red lights extinguish, snow line blockade, dispatch desk lamp retracts
  - Asset correspondence: Outposts, transport trucks, base share source with in-game models
  - Skippable: Esc/Enter to skip → Directly enter corresponding settlement panel; Natural completion → Enter corresponding settlement panel
  - State Consistency: Triggers only after actual V01/V02; no game timing advances during playback

## 11. Scope and Positive Capability List [N01–N06]

- N01 Gameplay capabilities: Players can dispatch/reassign/recall three transport trucks (M02), manage right-of-way reservations in single-lane passing (G04), maintain conservation through partial unloading and returning remaining cargo (G03), detour or wait during road closures (M03), rely on system deadlock reordering to ensure progress (M04), and maintain three-station inventory until the 600-second settlement (V01).
- N02 Process and interface capabilities: Dispatch interface, right-of-way/passing visualization panel, interruption event presentation, inventory panel, 600-second win/loss settlement, pause (including tactical pause queue), one-click restart.
- N03 Presentation capabilities: C01–C03 videos, F04–F09 all event feedback and sound effects (route preview/closure red X/detour arrow/unloading beacon/deadlock marker), snow line mountain path atmosphere layer.
- N04 Input Scope: Keyboard and mouse are the complete input method; controller/touch are presentation layer extensions, not included in acceptance denominator.
- N05 Audio Scope: §9 F06 frozen sound effect list (9 one_shot + 1 environmental loop); no voiceover requirements.
- N06 Presentation layer freedom: Unfrozen decorative styles, color schemes, particle parameters, and timbres are generation freedoms, handled by L04, not evaluated as missing; Global economic simulation, multi-map campaigns, full weather systems, combat, vehicle modification upgrade trees, and multiplayer are not in the acceptance denominator for this round (original convergence list scope bears this positively).

## 12. Reference Image Binding [A01–A02]

- A01 `images/generated_ref_01.png` → Input for image-to-3D of supply base and architectural appearance reference.
- A02 `images/generated_ref_02.png` → Input for image-to-3D of frontline outpost and architectural appearance reference.

## Additional task requirements

Follow the requirements below. You may choose unspecified decorative details. Include every listed asset and lifecycle.

### Minimum Contract for Story and Flow
- **Player Identity and Current Conflict**: Use characters/world/conflict from §1, §8 as the sole narrative entry; start must let player know "who I am, what problem to solve now".
- **Phased Goals**: Must have actionable phased goals, at least one state change/upgrade, and close the loop in §7 victory, defeat, and restart entries; cannot generate only a resultless scene demo.
- **Result Continuity**: Victory/Defeat must have clear result text or presentation, and return to restart, pause, or title entry; video, audio, and VFX must not advance incomplete gameplay states.

### Required assets and tasks
- scene: 1; must generate a coherent playable space, no bottom-half text, collage panels, object lineups, or UI.
- object: 5 items (text-to-3D 3, image-to-3D 2); Object task assets are: supply_base_depot, frontline_outpost, supply_truck, single_lane_road, rockfall_blockage. Only one object allowed per item; composite objects must be split into independent tasks.
- motion: 1 item; Covers action: crate_recovery.
- video/audio/mechanic/UI: 3/10/1/1 tasks respectively; if any item is 0, it must be explicitly N/A as defined in this case, not silently omitted.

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

## Part C — Task contract for G023 (controls, state, sounds)

**Keys** (mouse clicking as in Part B must also work): `ENTER` = Start on the title (C01 plays first time; Esc/Enter skips)
and Restart on the settlement panel · `1`/`2`/`3` select truck 1/2/3 · `Q`/`W`/`E` dispatch the selected truck to outpost
A/B/C (it loads at the base if it is there; a truck already en route is reassigned — only its subsequent route changes) ·
`R` recall the selected truck to the base · `T` toggle the selected truck's route direction (via A-side or via C-side of the
loop; used for detours) · `SPACE` tactical pause (state stops advancing, commands are queued and applied on resume) ·
`Esc` pause panel (`Esc` again = Continue, `ENTER` on the pause panel = Restart, `M` = Return to title). Window focus loss
auto-pauses.

**Implementation defaults added for this build:** trucks start parked at the base, empty; dispatching from the base loads
min(10, capacity) instantly. Positions: the road network is drawn in 3D or 2D (your choice) with a readable panel.

**`sl_state()` keys:**
- `phase`: `title` | `cutscene` | `playing` | `settlement`; `paused` (bool, Esc/focus pause); `tactical` (bool); `time_s`
  (match seconds, frozen while paused); `seed`
- `outposts`: {`A`|`B`|`C`: {`stock` (int), `zero_since` (seconds or -1)}}
- `trucks`: list of `{id, load, state, node, edge, target, route, progress}` with `state` in `idle` | `loaded` | `returning` |
  `waiting` | `moving`, `node` = current node name or "" , `edge` = current edge id or "", `progress` 0..1 along it
- `edges`: {`Base-A`|`A-B`|`B-C`|`C-Base`: {`length_m`, `occupant` (truck id or -1), `reserved_by` (truck id or -1),
  `closed` (bool), `reopen_in` (seconds or 0)}}
- `ledger`: {`received` (per outpost), `consumed` (per outpost), `returned_to_base`, `loaded_at_base`}
- `waits`: list of `{truck, edge, seconds}`; `deadlock`: {`active` (bool), `resolutions` (count)}
- `result`: "" | `victory` | `supply_cut` | `insufficient_final_stock` | `deadlock_fail`; `result_detail` (e.g. outpost id)
- `events`: latest ≤50 `{t, type, ...}` (`dispatch`, `reserve_ok`, `reserve_fail`, `release`, `arrive`, `unload`, `consume`,
  `close`, `reopen`, `reroute`, `deadlock`, `rearrange`, `victory`, `defeat`)
- `records` (Part A5)

**Sound events** (group `sfx`, meta `event`; Part B §9 F06 in this order): `dispatch_signal`, `closure_warning`,
`detour_prompt`, `unload_beacon`, `cargo_return`, `deadlock_alarm`, `supply_cut_alarm`, `victory_horn`, `failure_tone`,
`mountain_wind_loop`.
