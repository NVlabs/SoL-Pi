---
name: game-rules
description: Model the battery-powered bridge, stones, and terrain on the island.
---

Implement `make_valid(world)` returning `valid(x, z)`. Use coordinates `(x, z)` with `(0, 0)` at the top left. Water `~`, stones and out-of-bounds cells are blocked. The fixed crossing `=` is always passable. The drawbridge `+` rises and becomes passable when `battery_delivered` is true. Preserve `world.json` as an editable input.
