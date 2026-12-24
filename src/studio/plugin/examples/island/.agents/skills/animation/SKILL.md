---
name: animation
description: Show the robot crossing the island as a route PNG and step-by-step text frames.
---

Implement `frames(world, route)` returning a text preview: draw the island, rocks and route; then draw one labelled robot frame per step. In frame zero the robot is at `route[0]`. An empty route means no crossing, not an exception.

Also implement `draw_island(world, route, path)` in `animation.py`. Use the supplied `draw_png.Canvas(width, height, color)` (standard library only: `struct` and `zlib` for PNG). It has `rect(x, y, width, height, rgb)`, `circle(x, y, radius, rgb)`, `line(start, end, width, rgb)` and `save(path)`. Use RGB tuples and integer pixel coordinates. Map `(x, z)` to tile centres; paint water blue, land green, bridges as tan planks, stones grey, and connect consecutive route centres with a contrasting line. Put distinct robot markers at the start, end, and a couple of intermediate steps. Use clear flat colours and a canvas at least 700 px wide; draw the map even if there is no route. The linked build writes one `preview.png` plus `preview.txt` and returns both previews. Include `draw_png.py` among the watched inputs.
