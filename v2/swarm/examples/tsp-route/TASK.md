# Shortest round trip through 400 cities

`solve.py` prints an order in which to visit the 400 cities in `cities.txt` (one index per line,
each index exactly once); the tour returns to its start. The score is the total tour length:
lower is better. `python3 score.py` computes it the same way the scorer does.

Rules: change `solve.py` (and add helper modules if you like); do not change `cities.txt` or
`score.py`. `solve.py` must finish within 60 seconds on one CPU, use only the Python standard
library, and compute the route itself (no hard-coded route).
