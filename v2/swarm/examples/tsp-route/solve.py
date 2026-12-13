"""Print a visiting order for the cities in cities.txt: one city index per line.

Starting point: nearest neighbour from city 0. Improve it.
"""
import math


def load(path='cities.txt'):
    with open(path) as handle:
        return [tuple(map(float, line.split())) for line in handle if line.strip()]


def nearest_neighbour(cities):
    unvisited = set(range(1, len(cities)))
    route = [0]
    while unvisited:
        last = cities[route[-1]]
        nxt = min(unvisited, key=lambda i: math.dist(last, cities[i]))
        unvisited.remove(nxt)
        route.append(nxt)
    return route


if __name__ == '__main__':
    for index in nearest_neighbour(load()):
        print(index)
