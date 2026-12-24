# Island demo

Open this directory as its own project in either client. The top-level `rules.py`,
`pathfinding.py`, and `animation.py` are intentionally incomplete. Discover the
three descriptions in `.agents/skills` or name the skills explicitly. The wiring is
`world.json → make_valid(world) → valid(x,z) → find_route(…) → route[0] → frames(…)`.

To try the **finished reference** without writing the code, link `reference/build.py`
with `watch: ["world.json", "reference/*.py", "draw_png.py"]` and
`preview: ["preview.png", "preview.txt"]`. The PNG shows the route and sampled
robot positions; the text shows each step.
Or run `python3 reference/build.py` from this directory. The first path uses
the raised `+` bridge. Add `[3, 2]` to `stones` in `world.json`; one `look()`
reroutes over the fixed `=` crossing and updates the robot frames. Set
`battery_delivered` to `false` to see the drawbridge block traffic without a stone.
