# Task G020: "Deciphering Ancient Scripts at the Tidal Ruins"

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

# "Deciphering Ancient Scripts at the Tidal Ruins" | Cross-Room Semantic Puzzle Long-Flow Mechanism Input Specification

```yaml
case_id: G020
title: Deciphering Ancient Scripts at the Tidal Ruins
category: Puzzle / Investigation
tier: L-Regular
engine: ue5
paired_conditions: [R, N]
required_real_clients: 1
fixed_seed: 1020
spec_version: v3
```

## 0. Title, Version, and Usage Instructions

- Title: "Deciphering Ancient Scripts at the Tidal Ruins"
- Version: mechanics-v3
- Runtime engine: **Unreal Engine 5.x**
- Input: keyboard and mouse
- Originality Boundary: All names, ruins, symbols, items, copy, and art in this work must be original; do not use names, scenes, symbol sets, or lines from any commercial or film/TV works.
- Rule Priority: Global values and rules in this document > Mechanism Chapter > Ruin Instance > Generator Free Supplements; unspecified values can serve as explicitly marked configuration defaults.
- This document is for game generation models; the existence of the document does not equate to completed gameplay, and static pages or demo videos alone cannot prove playability.

## 1. Positioning and Complete Flow [S01–S07]

- S01 Type: First-person cross-room evidence-seeking puzzle solving. Capabilities included in this test case: Three-room frozen ruins, six-symbol translation three-state, cross-room evidence chain, item combination, node saving, four-level recovery, Echo Watcher horror event (deterministic trigger), four video segments (Opening/Mechanism/Deep/Unsealing), three result rating expressions.
- S02 Core Loop in One Sentence: Seek evidence → Mark translation hypothesis → Cross-room verification → Confirm/Mistranslation rollback → Unlock mechanism → Unseal and escape.
- S03 Flow and Stage Relationships (stage progression conditions are all deterministic rules):
  - P1 Entry and Survey (Tidal Antechamber): Enter ruins → Discover and register clues (A/D/F evidence) → Assign meaning to symbols to form hypotheses;
  - P2 Deciphering and Unlocking (Inscribed Inner Chamber): Interpret B/C evidence → Activate Tidal Lock mechanism (solvable after confirming A from P1) → Combine items → Open Moon Gate;
  - P3 Depths and Unsealing (Sealed Secret Chamber): Enter deep stone chamber → Echo Watcher event (G07) → E evidence → Six-Slot Seal → Escape Settlement.
  - Stage Progression Chain: P1 Evidence Collection & Meaning Assignment → P2 Mechanism Solvability Flip → P3 Seal Alignment (cross-stage consequences see K01/K02).
- S04 Minimum Complete Flow: Evidence search interaction, meaning board assignment, mechanism interaction, item combination, node save, settlement, and restart must all exist with real entry points.
- S05 Failure Recovery Entry: Mistranslation rollback + node save/load + room reset + full restart four-level recovery; Esc to pause.
- S06 Quick Look at In-Run Coupling Edges: Deciphering System → Mechanism System (confirmation status changes mechanism solvability); Item System → Path System (combined items unlock secret chamber slots).
- S07 Cross-Stage Structure and State Retention: Sequential progression through three rooms; deciphering hypotheses, items, mechanism states, and mistranslation counts persist across rooms; confirmed runes persist across stages (room reset does not revert confirmed symbols); node saves fully preserve the above states and restore them upon loading.

## 2. Complete Core Loop and Phases [S06–S11]

Full Cycle: Launch and Title → Antechamber Survey → Inner Chamber Deciphering → Secret Chamber Unsealing → Escape Settlement → Restart/Return. The six elements for each stage are as follows (referencing corresponding rules in spec §3–§7 and §9):

- S06 Startup and Title
  - input: System startup load complete (trigger: system); player presses Enter/clicks "Enter Ruins"
  - precondition: Build is launchable and scene load complete
  - state_change: Enter "Title" state; trigger opening video per §10 C01 on first entry
  - feedback: Title screen presented per §9 F10 (mission brief: tide countdown 3600 seconds)
  - next_actions: Enter "Antechamber"
  - outcome: No cross-session state writing (see §7 V04)
- S07 Antechamber Survey (P1)
  - input: WASD movement, E search/interact, Tab deciphering board, drag-to-assign meaning, R rollback, Esc pause (trigger: player)
  - precondition: Title completed (default entry to antechamber)
  - state_change: Load antechamber; clue registration via evidence interaction; meaning assignment generates "tentative" hypothesis
  - feedback: Clue collection, error and correct input feedback presented per §9 F05
  - next_actions: Evidence collection and meaning assignment complete → Antechamber Tidal Lock solvable → "Inner Chamber"
  - outcome: Hypotheses/items/clues persist across rooms (V04)
- S08 Inner Chamber Deciphering (P2)
  - input: Same as S07 (Trigger: Player)
  - precondition: Antechamber Tidal Lock opened (A confirmed)
  - state_change: Load inner chamber; collect B/C evidence; Bronze Mirror + Engraving Knife → Reflective Engraved Plate → Seal Key Core combination
  - feedback: Combination and Moon Gate opening presentation
  - next_actions: Moon Gate opens → "Secret Chamber"
  - outcome: Confirmed symbols retained (S07 rule)
- S09 Secret Chamber Unsealing (P3)
  - input: Same as S07 (Trigger: Player)
  - precondition: Moon Gate opened (B confirmed + Key Core)
  - state_change: Load secret chamber; trigger Echo Watcher event per G07 after C03 plays; collect E evidence; align Six-Slot Seal
  - feedback: Watcher presentation (G07 sequence), rune VFX, seal unsealing presentation
  - next_actions: All six symbols confirmed + Key Core + successful alignment → "Escape Settlement" (play C04 first)
  - outcome: Settlement per V01 (rating per G08)
- S10 Escape Settlement
  - input: Enter = Restart / Esc = Return to Title (Trigger: Player)
  - precondition: V01 holds (Six-Slot Seal alignment opened)
  - state_change: Enter "Settlement" state; scene frozen
  - feedback: Settlement panel displays mistranslation count, time used, evidence completion, rating (Pure/Regular/Hasty)
  - next_actions: Restart (full clear) or Return to Title
  - outcome: No cross-match writes
- S11 Pause
  - input: Esc (trigger: player)
  - precondition: Not in settlement state
  - state_change: Pause overlay opens; countdown, watcher presentation timer, and interactions all frozen
  - feedback: Pause panel (Continue/Load Latest Save/Room Reset/Return to Title/Settings)
  - next_actions: Esc or "Continue" → Resume
  - outcome: State after resuming is consistent with state before pausing (G05)

## 3. Numerical Standards and Global Rules [G01–G08]

- G01 Unified Scale: Symbols/items/slots counted by piece; time uses game simulation seconds (frozen on pause).
- G02 Symbols and Deciphering (frozen values in this package): 6 key symbols (A–F), each with a unique true meaning (Tide/Moon/Fire/Water/Star/Gate); deciphering board allows assigning meaning to symbols to form hypotheses; three hypothesis states—Unknown→Tentative (assigned)→Confirmed (verified by interacting with evidence in corresponding room); incorrect assignment is a mistranslation, mechanism rejects and increments mistranslation count, can rollback to reset to Unknown.
- G03 Evidence Distribution and Mapping (frozen values in this package): Each clue uniquely maps to one symbol, registrable and viewable in deciphering board clue notes—Antechamber: Tidal Mural (A=Tide), Water Mark Stele (D=Water), Lintel Carving (F=Gate); Inner Chamber: Moon Phase Chart (B=Moon), Lamp Stand Inscription (C=Fire); Secret Chamber: Star Dome Ceiling Map (E=Star); evidence is interactive only in the corresponding room.
- G04 Items and Combination (frozen values in this package): 5 items—Tidal Compass, Bronze Mirror (Antechamber), Engraving Knife, Moon Phase Disk (Inner Chamber), Seal Key Core (combination product); combination rules—Bronze Mirror + Engraving Knife → Reflective Engraved Plate; Reflective Engraved Plate + Moon Phase Disk → Seal Key Core; Seal Key Core opens secret chamber seal slots.
- G05 Mechanism Dependencies, Time Limits, and Saves (frozen values in this package): Antechamber Tidal Lock = solvable after A confirmed; Inner Chamber Moon Gate = B confirmed + Reflective Engraved Plate; Secret Chamber Six-Slot Seal = all six symbols confirmed + Seal Key Core, six slots aligned by true meaning; mechanisms reject and prompt missing prerequisites if predecessors are not met; soft-lock red line—any state can continue via rollback or load; total time limit 3600 seconds (timeout results in failure); node saves located at each room entrance (auto) + deciphering board (manual), totaling ≥3 locations; Esc pause freezes all timers; window focus loss triggers auto-pause.
- G06 Judgment and Independent Oracle (frozen values in this package): Three-state oracle—Assigning "Tide" to A must transition to Tentative; interacting with Antechamber Tidal Mural must transition to Confirmed; assigning incorrect "Fire" causes Tidal Lock mechanism to reject and count 1 mistranslation, re-assignment after rollback can be verified again. Cross-room oracle—Tidal Lock mechanism in inner room must reject if antechamber evidence is not taken (predecessor not met); same mechanism must open after taking evidence and confirming. Save/Load oracle—Loading a node save results in snapshot diff=0 for hypotheses/items/mechanism states. Any deviation is FAIL. fixed_seed=1020 freezes true symbol meanings and evidence placement.
- G07 Echo Watcher Event (frozen values in this package, part of atmosphere and investigation mechanics, non-combat): Trigger condition = "Number of confirmed symbols ≥3" ∧ "Player is in Sealed Secret Chamber" ∧ "Not triggered in this run" all hold for the first time simultaneously (executed after any ongoing video ends or is skipped); presentation sequence—① Ambient light drops to 15% within 0.8 seconds; ② Water reflection and distant human silhouette emerge for 1.5 seconds; ③ Watcher rapidly approaches camera for 0.6 seconds; ④ Screen flashes white for 0.15 seconds + water mist impact particles; audio—Low-frequency rumble continues for 1.2 seconds from trigger frame → cuts to high-frequency shriek for 0.4 seconds at approach frame → silence for 0.2 seconds; camera—Impact shake for 0.3 seconds (medium amplitude); total presentation duration ≤4.0 seconds, gameplay input locked during this period; after end—`echo_watcher_triggered=true`, player control restored, secret chamber wall lamp group lit (new light source), watcher niche carving appears and registers "Niche Carving" entry in clue notes (pointing to observation location for Star Dome Ceiling Map E evidence); event triggers only once per run; no HP, damage, chase, or combat states generated throughout.
- G08 Settlement Rating (frozen values in this package): Escape settlement provides rating based on mistranslation count and time used—0 mistranslations and time ≤1800 seconds = "Pure Unsealing"; other completions = "Regular Unsealing"; time >3000 seconds = "Hasty Unsealing"; rating only changes settlement text, lighting presentation, and C04 end-frame variant, does not change clear conditions (maintains single escape ending).

## 4. Controls and Input [I01–I07]

- I01 Keyboard/Mouse: W/A/S/D = Move; E = Search/Interact with evidence/mechanisms/saves; Tab = Deciphering Board; Drag = Assign meaning and combine items; R = Rollback current hypothesis; Esc = Pause; Enter on settlement screen = Restart.
- I02 Input Semantic Boundary: Confirmation operations without corresponding evidence are rejected; insufficient combination materials are rejected; mechanisms prompt missing prerequisites without consumption if predecessors are not met; input is invalid during pause/settlement/watcher presentation.
- I03 No controller requirement; Deciphering Board (three states), Item Bar, Mistranslation Count, Current Room, Clue Notes, and Remaining Time must be permanently visible/checkable.
- I04 Input Priority: Pause and settlement states block all gameplay input; gameplay keys do not interfere when panels are open; input locked during Watcher presentation (≤4.0 seconds).
- I05 Focus and Blur Rules: Clicking the canvas captures input focus; panel layers block click-through; window blur automatically pauses.
- I06 UI Must Display States: Current Room, Remaining Time, Mistranslation Count, Rune Hypothesis Status (three states), Clue Note Entry Count, Item Bar; new "Niche Carving" clue entry added after Watcher event.
- I07 Input Latency Target: Movement key to visual feedback ≤ 80 milliseconds; interaction (E/Tab/Drag) feedback ≤ 100 milliseconds.

## 5. Ruins and Content List [L01–L04]

- L01 Generated Objects: Three-room scene (Antechamber/Inner Chamber/Secret Chamber, original designs, including Watcher niche and wall lamp group), 6 symbols and Translation Board, 6 pieces of evidence, 5 items, 3 mechanisms (Tide Lock/Moon Gate/Six-Slot Seal), 3 node saves, HUD, Watcher human silhouette (for event cutscene).
- L02 Level: Single three-room ruin with linear progression (Tidal Antechamber → Inscribed Inner Chamber → Sealed Secret Chamber); true symbol meanings and evidence placement frozen by seed=1020.
- L03 Target Objects/Interactables/Scene/UI Objects: Interface elements referenced in spec §3–§9 (Title/HUD/Deciphering Board/Settlement/Pause/Video Playback Layer) and interactables exist by category and are accessible at runtime; quantity and attributes follow L01 and G series.
- L04 Frozen Requirements vs. Implementation Defaults vs. Generation Freedom: Values and quantities explicitly written in this spec are frozen requirements; decorative styles and color schemes not frozen in §9 are generation freedom and must not be evaluated as missing; implementation defaults must be explicitly marked and comply with core mechanisms.

## 6. Mechanism System [M01–M05]

- M01 Deciphering Hypothesis Three States (Core Mechanism)
  - input: Deciphering board assignment / Evidence interaction
  - precondition: Assignment = on deciphering board and symbol not confirmed; Confirmation = holding corresponding clue and interacting in corresponding room
  - state_change: Unknown→Tentative→Confirmed; Mistranslation→Mechanism rejection + Rollback possible→Unknown
  - observable: Hypothesis state machine events (only legal three-state transitions pass; illegal transitions rejected); Clue note registration events
  - invalid_case: Illegal transitions (Unknown→Confirmed, Confirmed→Tentative without rollback) rejected with no side effects
  - recovery: R rollback resets current hypothesis to Unknown
- M02 Cross-Room Evidence Chain
  - input: Clues/evidence carried across rooms (system)
  - precondition: Clue already registered in notes
  - state_change: Clues in one room change solvability of mechanisms in another room
  - observable: Cross-room dependency events (mechanism rejects and prompts missing prerequisites if predecessor not met)
  - invalid_case: Direct mechanism interaction without registered clue → Rejected
  - recovery: Return to evidence collection path to proceed
- M03 Item Dependency
  - input: Item combination/use
  - precondition: Combination materials complete; usage scenario matches (Key Core used only for secret chamber seal slots)
  - state_change: Combination → New Item → Unlock paths and slots
  - observable: Combination events and dependency graph assertions
  - invalid_case: Combination rejected due to insufficient materials without consumption
  - recovery: Replenish materials and retry
- M04 Progress Saving
  - input: Room node saving (automatic/manual)
  - precondition: Player is at a save point or the Interpretation Board is open
  - state_change: Save hypotheses/items/mechanism states/mistranslation counts/clue notes → Load to restore
  - observable: Snapshot diff=0 before and after save/load
  - invalid_case: Loading corrupted save → Reject and retain original text (do not clear progress)
  - recovery: Loading immediately restores state
- M05 Echo Watcher (Atmospheric Event, G07)
  - input: Trigger conditions met (system determination)
  - precondition: "Confirmed Symbols ≥ 3" ∧ "Located in Sealed Chamber" ∧ "Not triggered in current session", and no video in progress
  - state_change: Execute G07 performance sequence (ambient light → reflection and silhouette → approach → flash white); after completion set `echo_watcher_triggered=true`, illuminate wall lamp group, register "Niche Carving" clue
  - observable: `echo_watcher` event (including trigger time, performance stage timestamps, end state); new entry event in clue notes
  - invalid_case: Must not trigger if conditions are not met; must not trigger again in the same session after being triggered
  - recovery: Automatically restore player control after performance ends (input locked for ≤ 4.0 seconds); no failure state, no combat state

Cross-stage consequence table (at least 1 explicit A→B→C chain, early state observable in later stages):

- K01 Phase A (Obtain tidal mural evidence in the Antechamber and tentatively assign meaning "Tide" to A) → Phase B (Tidal lock in the Inner Chamber changes from rejected to solvable, A transitions from hypothesized to confirmed upon verification) → Phase C (Slot A of the six-slot seal in the Sealed Chamber aligns with "Tide", final seal unlocking sequence depends on A's confirmed status); Verification method = Cross-phase backtracking probe: Record hypothesis snapshot at end of Phase A → Check tidal lock state flip in Phase B → Check six-slot seal alignment and opening in Phase C.
- K02 Phase A (Obtain bronze mirror in the Antechamber) → Phase B (Obtain carving knife in the Inner Chamber, combine to create reflective carving shard, then combine to form seal key core) → Phase C (Seal slots in the Sealed Chamber require key core to open, escape route depends on combination chain); Verification method = Item chain dependency assertion (if any predecessor is missing, sealed chamber slots cannot be opened).

## 7. Success, Failure, and Recovery [V01–V05]

- V01 Success Condition: All 6 symbols confirmed and aligned according to true translation to complete the six-slot seal → Open seal escape → Results (display mistranslation count, time used, evidence completion, rating).
- V02 Failure Condition: 3600 seconds timeout results in failure (rising tide submersion results); soft-lock is a red line (should not exist—FAIL immediately upon discovery and record defect).
- V03 Recovery Semantics: Four-level recovery—① Mistranslation Rollback (reset that symbol's hypothesis); ② Node Save/Load (automatic at each room entrance + manual at Translation Board); ③ Room Reset (reset current room mechanism and hypothesis states, retain items, do not revert confirmed symbols); ④ One-click Restart clears all.
- V04 persistent_state: Cross-room persistence (interpretation hypotheses, items, mechanism states, mistranslation counts, clue notes, echo_watcher_triggered flag persist across rooms; node save/load; full reset on restart).
- V05 persistent_state Lifecycle: Current action-level state settles immediately; current session-level state (progress/rating materials) persists within session; cross-room state persists per V04; no cross-session persistence (full reset on restart).
- V06 Soft-lock and Unreachable Handling: No permanent soft-locks—key objectives can be achieved through normal operations, or trigger V02 failure path to settlement; when determined unreachable, settle according to V02 failure semantics rather than waiting indefinitely.

## 8. World Setting and Creative Baseline [W01–W08]

- W01 World and Era Background: The fictional sea area of "Xiyu Atoll"; whenever the great tide recedes, an ancient ruin submerged below the tide line is briefly exposed; the Epigraphy Society sends stationed scholars to complete rubbings and unsealing before the next high tide.
- W02 Scene Location: The Moon Tide Ruins of Tide Whisper Atoll—Tidal Antechamber (entrance and murals), Inscribed Inner Chamber (lunar phases and lampstands), Sealed Secret Chamber (star dome and six-slot seal altar, the deepest layer).
- W03 Player Identity and Current Mission: The player is the epigraphy scholar "Lin"; Current mission: Decipher the true meanings of six tidal runes, activate three mechanisms, and unlock the ruin's seal before the tide rises.
- W04 Failure Cost and Ending Expression: Timeout = Tide submerges the ruin (settlement text "The tide returns, the ruin sleeps again"); Completion shows C04 presenting rising tidal light as the seal opens, with rating (Pure/Standard/Hasty) expressing unsealing quality.
- W05 Narrative Source: Six symbols (Tide/Moon/Fire/Water/Star/Gate) = Core vocabulary of the ancients' tidal calendar records; Three mechanisms = Three stages of the sealing ritual; "Echo Watcher" = Legend of the guardian carved by ancients in niches—a "living inscription" in the depths of the ruin used to warn intruders; it is part of the atmosphere and investigation mechanics, not an enemy.
- W06 Visual Style and Color/Material: Stylized realistic first-person ruins; Main colors = Cool Tide Teal (#2E5A66 series) + Stone Carving Gray (#8A8F8C series) + Rune Tide Gold (#D9B96A glowing); Materials mainly include wet stone, water reflections, moss, and glowing inscriptions; the secret chamber is overall darker than the antechamber (low illumination before the Watcher event serves the atmosphere).
- W07 Environmental Atmosphere and Sound Language: Silent ruin surrounded by tidal sounds—constant low-frequency tides, water drops, and stone hall echoes; sound effect language consists of "water drops + stone carving friction + rune resonance + watcher low-frequency rumble", all sound effects delivered according to the §9 F06 freeze list.
- W08 Story Expression Method: Opening video (C01) introduces the ruin and mission → Mechanism activation (C02) and deep entry (C03) carry phase narrative → Watcher event (G07 performance) deepens the "living inscription" legend and provides new clues → Unsealing settlement video (C04) concludes based on rating; story serves only as packaging and does not change mechanic values.

## 9. Presentation, Camera, and Feedback [F01–F10]

- F01 Perspective and Camera: First-person; mouse yaw ±180°, pitch ±85°; no automatic camera recentering; camera boundaries = ruin wall colliders; after loading/resetting room, camera returns to frozen orientation of that node.
- F02 Key Operation Camera Changes: Slight zoom in 3% (0.5 seconds) at the moment of mechanism activation; Watcher event shakes for 0.3 seconds (medium amplitude) + flash white per G07; brief slow motion 1.0 seconds (time scale 0.3×) at the moment of unsealing, then resume.
- F03 Input and latency: See I07.
- F04 Constant Environmental Effects: Tidal line water glow and mist in the Antechamber, flickering candle flames on lamp stands in the Inner Chamber, faint glow of the starry dome in the Sealed Chamber; tidal mist particles do not obscure runes and mechanism hitboxes (low density).
- F05 Event Feedback Table (Event → Presentation → End Condition, all are frozen requirements):

| Event | Visual Effect | Sound Effect | End Condition |
|---|---|---|---|
| Clue Collection | Clue highlight outline + note entry flies into HUD | Stone carving friction sound + paper rustling | Stops upon registration completion |
| Tentative Assignment | Symbol tidal gold faint glow + three-state label update | Rune resonance (low) | State remains lit |
| Confirmation Success | Rune golden light pulse + note entry freezes | Rune resonance (high) + confirmation sound | Remains lit |
| Mistranslation Rejection | Symbol red flash + HUD mistranslation count jumps | Stone door abrupt rejection sound | Ends in 0.5s |
| Rollback | Symbol light effect reverse playback feel + label returns to "Unknown" | Rewind sound | Complete |
| Item Combination | Two item light threads intertwine to synthesize + product pops out | Stone-jade collision sound | Complete |
| Mechanism Rejection (Missing Predecessor) | Mechanism gap icon + text prompt for missing item | Low-pitched rejection sound | 0.5s |
| Mechanism Activation | Stone door slowly rises + light leaks through crack + dust falls | Stone door friction sound | Activation complete |
| Watcher Event | Follow G07 sequence (lights out → reflection and silhouette → approach → flash white + water mist) | Low-frequency rumble → high-frequency screech → silence (G07) | Resume after ≤ 4.0s performance |
| Niche Illumination | Wall lamp group gradually brightens + carvings emerge + new note entry | Stone carving resonance | Remains lit |
| Six-Slot Alignment | Six slot runes light up sequentially + central light column rises | Six-note ascending resonance | Unsealing complete |
| Unsealing Escape | Seal light curtain disperses + tidal light rises | Tidal sound intensifies + finale sound | Fade out to settlement |
| Timeout Failure | Water level rises quickly to cover screen + HUD turns gray | Rising tide rumble | Enter failure panel |

- F06 Key Sound Effect List: Stone carving friction, paper rustling, rune resonance (low/high), rejection sound, rewind, stone-jade collision, stone door friction, six-note scale, finale sound, rising tide rumble; Watcher specific: low-frequency rumble, high-frequency screech; Ambient sound: tidal low frequency + water drops + stone hall echoes (constant loop, mute on pause); Loop sound start/end: ambient sound starts with Antechamber load, fades out 0.5s with settlement; no voiceover required.
- F07 VFX Information and Occlusion Constraints: Rune three-state light colors (unknown gray/tentative tidal gold semi-bright/confirmed gold bright) convey interpretation information; mechanism gap icons convey predecessor information; Watcher water mist particles ≤ 60 per frame and exist only during performance; tidal mist does not obscure runes, interpretation board, and mechanism interaction points.
- F08 Audio-Visual Sync: Rune resonance syncs with state event frames; Watcher low-frequency rumble starts 1.2 seconds from trigger frame, screech syncs with approach frame (G07); six-note scale syncs frame-by-frame with six-slot lighting.
- F09 Screen Shake: Watcher event medium amplitude 0.3 seconds; stone door opening small amplitude 0.1 seconds; settings interface provides "Camera Shake On/Off" and "Jumpscare Performance Reduction Mode" (reduction mode retains event but lowers volume and flash white intensity, does not change trigger conditions and state changes).
- F10 Front-end Interface: Title (Mission Briefing/Enter Ruin/Settings/Exit) → HUD (Room, Time Remaining, Mistranslation Count, Rune Three-State Bar, Clue Notes Button, Inventory) → Interpretation Board (Three-state/Clue Notes/Assignment Dragging/Manual Save) → Settlement (Mistranslations/Time Used/Evidence Completion/Rating/Restart/Return) → Pause Panel (Continue/Load Latest Save/Room Reset/Return to Title/Settings); key states attached with icons + text (three-state labels, gap prompts), not relying solely on color distinction; window loss of focus automatically pauses.

## 10. Cutscene Videos [C01–C04]

- C01 Opening Exploration (Opening, 10 seconds, 1280×720@24fps)
  - Trigger Timing: Once per session, before first entering the Antechamber from the title
  - Content and Character Scene: Xiyu Atoll exposed by receding tide, scholar "Lin" steps into the Moon Tide Ruin with a lantern, tidal runes on the mural gradually glow
  - Asset Correspondence: Ruin Antechamber, lantern, mural runes share source design with in-game models
  - Skippable: Esc/Enter to skip → Directly enter Antechamber; Natural completion → Enter Antechamber
  - State Consistency: Countdown does not advance during playback; Entry state = 0/6 confirmed
- C02 First Mechanism Activation (Event, 6 seconds, 1280×720@24fps)
  - Trigger Timing: Briefly inserted in the next frame after the first opening of the Antechamber tidal lock (once per session)
  - Content and Character Scene: Tidal lock rune ring rotates into place, stone door rises, moon phase diagram faintly glows from the carved inner chamber behind the door
  - Asset Correspondence: Tidal lock, stone door, inner chamber consistent with in-game assets
  - Skippable: Esc to skip → Return to Antechamber to continue; Natural completion → Return to Antechamber to continue
  - State Consistency: Triggers only after actual mechanism activation, mechanism state remains unchanged upon return
- C03 Deep Area Transition (Transition, 8 seconds, 1280×720@24fps)
  - Trigger Timing: Loading transition when first entering the Sealed Chamber after opening the Moon Gate (once per session)
  - Content and Character Scene: Descending slippery stone steps, faint glow of stars appears on the starry dome, six-slot seal platform reveals its silhouette in the darkness
  - Asset Correspondence: Sealed Chamber, starry dome, seal platform consistent with in-game assets
  - Skippable: Esc to skip → Directly enter Sealed Chamber; Natural completion → Enter Sealed Chamber
  - State Consistency: If G07 trigger conditions are met after completion/skip, Watcher event triggers in the next frame
- C04 Final Unsealing (Ending, 12 seconds, 1280×720@24fps, final frame has three variants per G08 rating)
  - Trigger Timing: After successful six-slot seal alignment, before settlement panel, once per session
  - Content and Character Scene: Six rune light columns converge, seal light curtain disperses, tidal light rises from the depths of the ruin, "Lin" looks back with lantern; final frame displays inscription "Pure Unsealing/Standard Unsealing/Hasty Unsealing" based on rating
  - Asset Correspondence: Seal platform, runes, ruin consistent with in-game assets
  - Skippable: Esc/Enter Skip → Directly enter settlement panel; Natural completion → Enter settlement panel
  - State Consistency: Triggers only after actually achieving V01; rating matches actual mistranslation count/time used

## 11. Scope and Positive Capability List [N01–N06]

- N01 Gameplay Capabilities Included in This Test Case: Three-room frozen ruin, six-symbol interpretation three-states and clue mapping, cross-room evidence chain, two-step item combination, triple mechanism dependency, node saving and four-level recovery, Echo Watcher deterministic horror event, settlement rating expression.
- N02 Processes and Interfaces Included in This Test Case: Title, Antechamber/Inner Chamber/Sealed Chamber progression, Interpretation Board, Clue Notes, Settlement and Timeout Failure, Pause (including auto-pause on loss of focus).
- N03 Performance Capabilities Included in This Test Case: Four video segments Opening/Mechanism/Deep/Unsealing (C01–C04), all event feedback and sound effects from §9 F04–F09, Watcher performance, ruin atmosphere and "Jumpscare Performance Reduction Mode" setting.
- N04 Input Scope: Keyboard + Mouse (WASD/E/Tab/Drag/R/Esc/Enter); no touch, controller, or multiplayer requirements.
- N05 Audio Scope: §9 F06 frozen sound effect list (including Watcher specific sounds) + tidal ambient sound; no voiceover or background music track requirements.
- N06 Presentation Layer Freedom: Ruin decorations, color scheme details, and particle parameters not frozen in §9 are generation freedoms, handled by L04, and not evaluated as missing.

## 12. Reference Image Binding [A01]

- This task has no reference images. Use the descriptions in the brief.

## Additional task requirements

Follow the requirements below. You may choose unspecified decorative details. Include every listed asset and lifecycle.

### Minimum Contract for Story and Flow
- **Player Identity and Current Conflict**: Use characters/world/conflict from §1, §8 as the sole narrative entry; start must let player know "who I am, what problem to solve now".
- **Phased Goals**: Must have actionable phased goals, at least one state change/upgrade, and close the loop in §7 victory, defeat, and restart entries; cannot generate only a resultless scene demo.
- **Result Continuity**: Victory/Defeat must have clear result text or presentation, and return to restart, pause, or title entry; video, audio, and VFX must not advance incomplete gameplay states.

### Required assets and tasks
- scene: 1; must generate a coherent playable space, no bottom-half text, collage panels, object lineups, or UI.
- object: 5 items (text-to-3D 2, image-to-3D 3); object task assets are: glyph_scholar, echo_watcher, rune_tablet, seal_altar, tidal_compass. Only one object allowed per item; combined objects must be split into independent tasks.
- motion: 3 items; covering actions: idle, walk, rub_interaction.
- video/audio/mechanic/UI: 4/13/1/1 tasks respectively; if any item is 0, it must be explicitly N/A as defined in this case, not silently omitted.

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

## Part C — Task contract for G020 (content changes, controls, state, sounds)

**Adaptation notes.** Unreal C++/Blueprint/Enhanced Input map to GDScript and Godot input actions; first-person 3D.
All Part B numbers and rules (6 symbols A–F with true meanings, evidence placement, 3 hypothesis states, item
combinations, mechanism prerequisites, 3600 s limit, ≥3 node saves, four-level recovery, Echo Watcher trigger and
sequence, ratings) are mandatory.
**Content change (A4):** the item "Engraving Knife" is replaced by the **Engraving Stylus** (a blunt bronze scribing
tool); combination rules are otherwise unchanged (Bronze Mirror + Engraving Stylus → Reflective Engraved Plate). The Echo
Watcher is a non-combat apparition: it never touches, harms or chases the player beyond the scripted 0.6 s approach, and
its event only changes lighting/sound/atmosphere as in Part B.

**Keys:** `W/A/S/D` move · mouse look, and also `LEFT`/`RIGHT` turn, `UP`/`DOWN` look up/down · `E` search/interact ·
`TAB` open/close the deciphering board · `I` open/close the item panel · `ESC` pause. Title: `ENTER` new game, `C`
continue from the latest node save. Settlement: `ENTER` restart. Cutscenes: `ESC` skips.
- **Board:** `UP`/`DOWN` select symbol A–F · `LEFT`/`RIGHT` choose a meaning · `ENTER` assign (→ Tentative) · `R`
  roll back the selected symbol (→ Unknown) · `F5` manual node save · clue notes for the selected symbol are shown.
- **Items:** `UP`/`DOWN` select · `ENTER` mark the item; marking a second item combines them (invalid pairs are rejected
  with feedback) · `ESC`/`I` close. Using a combined item on a mechanism happens with `E` while it is selected.
- **Pause:** `ESC` resume · `L` load the latest node save · `T` reset the current room · `N` full restart · `M` title.

**Implementation defaults:** rooms are `antechamber`, `inner`, `secret`. The player is in group `player` (player_id 1).
Mechanism ids `TIDAL_LOCK`, `MOON_GATE`, `SIX_SEAL`. Evidence ids `tidal_mural`, `water_stele`, `lintel_carving`,
`moon_chart`, `lamp_inscription`, `star_dome`. Item ids `tidal_compass`, `bronze_mirror`, `engraving_stylus`,
`moon_disk`, `reflective_plate`, `seal_key_core`.

**`sl_state()` keys:**
- `phase`: `title` | `intro` | `explore` | `board` | `items` | `cutscene` | `settlement`; `paused`; `seed`; `room`;
  `time_used_s` (counts toward the 3600 s limit; frozen only while paused or in a cutscene, not while the board is open)
- `player`: `{pos: [x, y, z], yaw, pitch}`; `focus`: id of the object currently targeted for `E` or ""
- `symbols`: {`A`..`F`: `{state ("unknown" | "tentative" | "confirmed"), meaning ("" or the assigned meaning)}`};
  `mistranslations` (count)
- `evidence_found`: list of evidence ids; `items`: list of held item ids; `combined`: list of produced item ids
- `mechanisms`: {`TIDAL_LOCK`, `MOON_GATE`, `SIX_SEAL`: `{state ("locked" | "open"), last_reject ("" or reason)}`}
- `watcher`: `{triggered (bool), t}`; `saves`: list of `{slot, room, t}`; `snapshot_digest` (hash of symbols/items/
  mechanisms/evidence/mistranslations — equal before save and after load)
- `result`: "" | `escaped` | `timeout`; `rating`: "" | `pure` | `regular` | `hasty`
- `records` (A5); `events`: latest ≤50 `{t, type, ...}` (`evidence`, `assign`, `confirm`, `rollback`, `mistranslation`,
  `reject`, `combine`, `combine_fail`, `mechanism_open`, `save`, `load`, `room_reset`, `restart`, `watcher`, `escape`,
  `timeout`)

**Sound events** (group `sfx`, meta `event`): `stone_rub`, `paper`, `rune_low`, `rune_high`, `reject`, `rewind`,
`stone_jade`, `stone_door`, `six_notes`, `finale`, `tide_rumble`, `watcher_rumble`, `watcher_screech`, `ruins_amb_loop`.
