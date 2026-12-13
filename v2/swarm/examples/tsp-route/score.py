"""Score a solution: run solve.py (60 s limit), check the route, print the closed tour length.

The last output line is JSON: {"score": length, "valid": true/false, "summary": ...}.
"""
import json
import math
import subprocess
import sys

cities = [tuple(map(float, line.split())) for line in open('cities.txt') if line.strip()]
try:
    done = subprocess.run([sys.executable, 'solve.py'], capture_output=True, text=True, timeout=60)
except subprocess.TimeoutExpired:
    print(json.dumps({'score': None, 'valid': False, 'reason': 'solve.py took longer than 60 s'}))
    raise SystemExit(0)
try:
    route = [int(line) for line in done.stdout.split()]
except ValueError:
    route = []
if done.returncode != 0 or sorted(route) != list(range(len(cities))):
    print(json.dumps({'score': None, 'valid': False, 'reason': 'solve.py must print every city index exactly once',
                      'feedback': done.stderr[-1000:]}))
    raise SystemExit(0)
length = sum(math.dist(cities[a], cities[b]) for a, b in zip(route, route[1:] + route[:1]))
print(json.dumps({'score': round(length, 3), 'valid': True, 'summary': f'tour length {length:.1f} over {len(cities)} cities'}))
