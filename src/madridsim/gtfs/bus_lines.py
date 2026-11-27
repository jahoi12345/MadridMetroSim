"""EMT bus line geometry for the map: one simplified polyline per direction of every line.

Source: the EMT GTFS feed (data/gtfs/emt). `trips.txt` says which shape each direction of a route runs,
`shapes.txt` holds the points (about 190k of them, a point every ~30 m), `routes.txt` the line number and
name. The points are thinned with Douglas-Peucker so the whole network is a few hundred kB of JSON.
"""

import csv
import math
from collections import defaultdict
from functools import lru_cache

from madridsim import config

SIMPLIFY_M = 6.0  # a thinned line stays within this many metres of the original
DECIMALS = 5  # ~1 m


def simplify(points: list[tuple[float, float]], tolerance_m: float = SIMPLIFY_M) -> list[tuple[float, float]]:
    """Douglas-Peucker on (lat, lon) points, measuring distances in metres on a local flat projection."""
    if len(points) < 3:
        return list(points)
    k = math.cos(math.radians(points[0][0]))
    xy = [(lon * 111_320 * k, lat * 110_540) for lat, lon in points]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = xy[a], xy[b]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        far, far_d = -1, tolerance_m
        for i in range(a + 1, b):
            px, py = xy[i]
            if seg2 == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
                d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d > far_d:
                far, far_d = i, d
        if far >= 0:
            keep[far] = True
            stack += [(a, far), (far, b)]
    return [p for p, k_ in zip(points, keep) if k_]


def _rows(name: str):
    path = config.GTFS_DIR / "emt" / name
    with open(path, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


@lru_cache(maxsize=1)
def load_bus_lines() -> list[dict]:
    """[{line, name, color, dirs: [{to, path: [[lat, lon], ...]}]}], ordered by line number then name.
    Empty when the EMT feed hasn't been downloaded."""
    if not (config.GTFS_DIR / "emt" / "shapes.txt").exists():
        return []
    routes = {r["route_id"]: r for r in _rows("routes.txt")}
    shapes_of: dict[str, dict[str, str]] = defaultdict(dict)  # route_id -> shape_id -> headsign
    for t in _rows("trips.txt"):
        if t["shape_id"]:
            shapes_of[t["route_id"]].setdefault(t["shape_id"], t["trip_headsign"])
    wanted = {s for d in shapes_of.values() for s in d}
    points: dict[str, list[tuple[int, float, float]]] = defaultdict(list)
    for r in _rows("shapes.txt"):
        if r["shape_id"] in wanted:
            points[r["shape_id"]].append((int(r["shape_pt_sequence"]), float(r["shape_pt_lat"]), float(r["shape_pt_lon"])))
    lines = []
    for route_id, shapes in shapes_of.items():
        route = routes.get(route_id)
        if not route:
            continue
        dirs = []
        for shape_id, headsign in sorted(shapes.items()):
            pts = [(lat, lon) for _, lat, lon in sorted(points.get(shape_id, []))]
            if len(pts) >= 2:
                dirs.append({"to": headsign, "path": [[round(lat, DECIMALS), round(lon, DECIMALS)] for lat, lon in simplify(pts)]})
        if dirs:
            lines.append({"line": route["route_short_name"], "name": route["route_long_name"],
                          "color": "#" + (route.get("route_color") or "0178BC"), "dirs": dirs})
    # Day lines (1, 2, 10 ...) before the letter-prefixed ones (C03, N1, SE704 ...), each in numeric order.
    key = lambda l: (not l["line"].isdigit(), int("".join(c for c in l["line"] if c.isdigit()) or 0), l["line"])  # noqa: E731
    return sorted(lines, key=key)
