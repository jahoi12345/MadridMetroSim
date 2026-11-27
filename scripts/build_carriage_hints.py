"""Which part of the train to ride in, so you get off closest to your exit or line change: per station, line,
direction and target, the best position along the train and the time it saves.

    uv run python scripts/build_carriage_hints.py

Writes src/madridsim/routing/carriage_hints.json, read by src/madridsim/routing/carriage.py (`hint`).

For every station with a walking graph (the 121 that scripts/build_exit_times.py lists in GRAPHS: 9 from Albert
Guillaumes's 3D models, 112 hand-authored on his drawings, 26 of them the Line 7 batch, 26 the Line 12 batch and 22
the Line 9 batch of 2026-10-28; 119 get rows, Chamartin's drawn platforms being too short for its trains, and San
Nicasio held back by NO_HINTS: a station listed there gets no rows and no estimate until its doubt is cleared):
1. The walking graph is rebuilt from frontend/lab/<station>.graph.json: the file keeps every walkable point and its
   kind but not the links, so they are made again with station_graph_gltf.py's rules (neighbours within 1.6 m and a
   walkable step or slope, authored flights joined end to end, lifts between their stops). Checked against the
   routes the file stores: 97.7% of the 3235 platform-to-exit and platform-to-platform routes come out within
   1.5 s (Goya, Moncloa, Manuel Becerra and Sainz de Baranda are off by 5-20 s on some routes, near an entrance
   or a passage, which shifts every train position about equally; the per-station error is in "checks").
2. Direction: CRTM's track segments (data/layers/metro_tramos.geojson) give each line's itineraries (per direction,
   SENTIDO 1 or 2, stations in order) and the track itself; the heading at the station is the track's tangent
   there. The front of the train is the platform end the train is heading for.
3. Platform: Metro de Madrid runs on the left (checked on CRTM's own platform points: in all 269 stations with one
   platform per direction, the platform for a direction lies to the left of the other one). So the platform for a
   heading is the line's leftmost platform; with three or more platforms (Spanish solution: side platforms and an
   island) the two leftmost, doors opening on both sides, so the nearer one counts. At a terminus a train can come
   in on either track: the times are the mean over the line's platforms. With one platform (an island), it.
   A terminus shared by two sections of a line (Estadio Metropolitano: Line 7 from Pitis, CRTM branch 7a, and 7B
   from Hospital del Henares, 7b; the network calls both "7") uses each section's own platform, from
   SECTION_PLATFORMS (read off the drawing), not the mean; a station on two sections not listed there gets no rows
   for that line rather than mixed ones.
4. Train: placed with its front at the platform's head end. Lengths per line from the number of cars (es.wikipedia
   "Metro de Madrid", line table: composition per line; en.wikipedia "Madrid Metro" agrees) times the car length
   (narrow profile, lines 1-5 and R: 14.72 m, es.wikipedia; wide profile, lines 6-12: "approximately 18 metres",
   en.wikipedia, so wide-profile train lengths are approximate). On lines with short trains on long platforms
   (8: 4 cars, 11 and 12: 3 cars, all on 115 m platforms) never a car number, because where those trains stop
   along the platform is not known.
   The drawn (or modelled) platform is the floor alongside the rails, which can take in a corridor or landing at an
   end (Gregorio Marañón's line 7 platforms are drawn 170-190 m long against 115 m built), so where the real
   platform, and the train, starts is not known to better than that: placements() slides the train over every
   position the drawn platform allows (plus PLACEMENT_JITTER_M either way). A car is named only where every
   placement picks the same car, a zone only where every placement picks the same zone (else no advice), and
   the savings are the least over the placements.
5. Each position along the train (0 = front, 1 = rear, 101 steps) gets the time from there to the target: a straight
   walk along the platform to any platform point, then the graph's time from that point on (stairs and
   escalators; for a lift exit, lifts too). Targets: each named street exit, each other line in the graph ("line:X",
   mean over its platforms, the direction you leave in being unknown) and, for Metro lines, each direction of it
   ("line:X/<direction id>", the platform it leaves from, by the same rules).
6. Advice is given only when riding in the best position saves at least MIN_SAVING_S over the worst one, at every
   placement of the train.
7. Checks on the platform (optional: --checks, the API's data/carriage_checks.sqlite or a JSON export of GET
   /api/carriage/checks; src/madridsim/api/carriage_checks.py): each says the way to a target is (or isn't) at a car
   or in a zone. A first pass times those targets with the train's front set back by every STOP_GRID_M from the
   drawn head end (within the drawing's placements, PLACEMENT_JITTER_M more either way) and keeps the set-backs
   each check agrees with (estimate_stops()). Then the train's set-back is narrowed from "anywhere the drawing
   allows" to:
   - at a station and direction with its own checks: the set-backs at least AGREE_SHARE of them agree with;
   - elsewhere on a line with MIN_LINE_CHECKS checks at MIN_LINE_STATIONS stations or more, AGREE_SHARE of them
     agreeing (checks no set-back can explain are left out: they say the drawing, not the stop, is off): the
     set-backs they agree with, within what that station's drawing allows (if none, the drawing's own range).
   Checks that every set-back agrees with say nothing and are not used. With the stop known this way, a car is
   named on lines 8, 11 and 12 too where it holds. --dry-run prints what would change against the shipped table.
8. Stations without a walking graph get a rough estimate instead, in its own part of the table ("estimates",
   geometry_source "estimate"; estimates()): for each train into the station, CRTM's platform point for it
   (tramos.CODIGOANDEN -> andenes), the track's heading there, and how far ahead of that point each named street
   exit and its ticket hall (accesos -> vestibulos) are. Both more than EST_ZONE_M ahead: the front; both that far
   behind: the rear; never a car and never the middle. Checked against the graph stations' own rows (where they
   advise an exit, full-length trains; the 47 graph stations of 2026-10-27): the plain rule answers 73% of 610 rows, the same zone in 81% and the
   opposite one in 7%. Two extra rules hold back what went wrong most there: at a station with more than one hall,
   exit and hall must both be EST_MULTI_HALL_M away (14% opposite at 20-30 m), and no estimate at a terminus that
   is also an interchange (24% opposite). With them: 65% answered, 83% the same zone, 6% opposite (0% at the 1-hall
   and 1-line stations, which most stations without a graph are). Short trains on long platforms (8, 11, 12 and
   the branches) stop at a point we don't know, so they get no estimate, until checks on the platform say where
   the way off is (apply_estimate_checks(): a check's zone holds for every exit through the same hall, at that
   station and direction). The graph's part of the table is the same with or without the estimates, and a station
   that gets a graph (GRAPHS in build_exit_times.py) loses its estimates on the next build.
Times are estimates at the graph's walking speeds (1.34 m/s on the flat); there is no crowding in them.
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "src/madridsim/routing/carriage_hints.json"
LAB = ROOT / "frontend/lab"

MIN_SAVING_S = 20.0   # advise only when the best position beats the worst by this much
GOOD_WITHIN_S = 5.0   # positions this close to the best time make up the "good" stretch of the train
N_POS = 101           # positions sampled along the train
MIN_PLATFORM_SHARE = 0.75  # a drawn platform shorter than this share of the train is too incomplete to use
MIN_ALIGNMENT = 0.7   # |cos| between the platform's axis and the track heading, below which we don't trust either
SIDE_GAP_M = 3.0      # platforms closer than this across the track can't be told apart by side
PLACEMENT_JITTER_M = 4.0  # how far a drawn or modelled platform end may be from the real one, either way
PLACEMENT_STEP_M = 2.0    # set-backs of the train tried between the extremes (placements())
# Checks on the platform (estimate_stops()).
STOP_GRID_M = np.arange(-20.0, 100.0 + 1e-9, PLACEMENT_STEP_M)  # set-backs of the train's front tried against checks
MIN_LINE_CHECKS = 3       # checks on a line (that some set-back explains) before its stop is estimated from them
MIN_LINE_STATIONS = 2     # ... at this many stations at least (one station's drawing could be off on its own)
AGREE_SHARE = 0.8         # share of the checks a set-back must agree with
# Estimates for stations without a walking graph (estimates()): from CRTM's platform point, exits and halls alone.
EST_ZONE_M = 20.0         # exit and hall both this far ahead of (behind) the platform point along the track: front (rear)
# Extra rules against the opposite zone, from the check on the 47 graph stations of 2026-10-27 (docstring, section 8):
EST_MULTI_HALL_M = 30.0   # with more than one ticket hall at the station, exit and hall at least this far (20-30 m:
                          # 14% opposite there)
EST_POSITION = {"front": 0.17, "middle": 0.5, "rear": 0.83}  # an estimate's position: the middle of its third

# Graph rules (scripts/station_graph_gltf.py).
LINK_M, MAX_STEP, MAX_SLOPE = 1.6, 0.35, 0.9
SPEEDS = {"walk": 1.34, "stairs_up": 0.55, "stairs_down": 0.70, "escalator": 0.50}
LIFT = {"wait_s": 30, "doors_s": 10, "speed": 1.0}

NARROW_CAR_M = 14.72  # es.wikipedia "Metro de Madrid": narrow-profile cars "14,72 m de largo"
WIDE_CAR_M = 18.0     # en.wikipedia "Madrid Metro": wide-profile cars "approximately 18 metres" long
# Cars per train (es.wikipedia "Metro de Madrid", line table: composition per line), profile, and whether the
# train fills its platforms (90 m for 6 narrow cars, 60 m for 4, 110-115 m for 6 wide cars).
TRAINS = {
    "1": (6, "narrow", True), "2": (4, "narrow", True), "3": (6, "narrow", True), "4": (4, "narrow", True),
    "5": (6, "narrow", True), "R": (4, "narrow", True),
    "6": (6, "wide", True), "7": (6, "wide", True), "9": (6, "wide", True), "10": (6, "wide", True),
    "8": (4, "wide", False), "11": (3, "wide", False), "12": (3, "wide", False),
}
# Branches run with shorter trains (7B: 3 cars; 9B: 2-3; 10B: 3-4). The MetroEste graph stations (Barrio del Puerto
# to Hospital del Henares, 7b, since 2026-10-28) use the 7b entry: 3 cars on 90 m platforms, so zone only, and only
# where every placement agrees. The Arganda section's graph stations (Rivas Urbanizaciones to Arganda del Rey, and 9B's
# trains at Puerta de Arganda, since 2026-10-28) use the 9B entry: 3 cars on 115 m platforms, zone only at best; 10b
# has no graph station yet.
BRANCH_TRAINS = {"7b": (3, "wide", False), "9B": (3, "wide", False), "10b": (4, "wide", False)}
# Termini shared by two sections of a line, which the network calls by one number (Estadio Metropolitano: Line 7 from
# Pitis, CRTM branch 7a, and 7B from Hospital del Henares, 7b; Puerta de Arganda: Line 9 from Paco de Lucia, 9A, and
# the Arganda section from Arganda del Rey, 9B). Each section's trains use their own face of the platform, so "mean
# over the line's platforms" would mix them: per station, CRTM branch -> the graph's platform ids its trains use, read
# off the drawing (scripts/authored/<station>.json names each face's section). At Puerta de Arganda Line 9's terminus
# track has a platform on each side (side platform L9-S and the central platform's north-east face L9-C), so 9A's
# trains take the mean over those two, as at any terminus; 9B uses the central platform's south-west face (L9B-C). A
# station on two sections of a line (Tres Olivos: no graph yet) that is not listed here gets no hints for that line
# (side() skips it) rather than a mixed one.
SECTION_PLATFORMS = {"ESTADIO METROPOLITANO": {"7a": ["L7-C"], "7b": ["L7B-C"]},
                     "PUERTA DE ARGANDA": {"9A": ["L9-S", "L9-C"], "9B": ["L9B-C"]}}
CIRCULAR = {"6", "12"}
# Stations whose geometry is known to be out of date (memory/docs: Albert's Sol model is the 2009-2021 layout).
LAYOUT_CAVEATS = {"SOL": "the station model shows the 2009-2021 layout"}
# Graph stations that get no carriage hints at all, neither the graph's rows nor an estimate, until the reason is
# cleared. Their walking graph still gives the exit and change times (build_exit_times.py). San Nicasio (Line 12
# batch, 2026-10-28): Albert's drawing puts the platforms on the opposite side of the vestibule from CRTM's and OSM's
# platform points, about 60 m off, so the graph could send riders to the wrong end of the train.
NO_HINTS = {"SAN NICASIO": "placement doubtful: the drawing's platforms lie on the other side of the vestibule from "
                           "CRTM's and OSM's platform points (~60 m), so which end is nearer the exits is not known",
            # Line 10 batch, 2026-11: the drawing puts the hall at the platforms' north-east end, ~150 m from CRTM's
            # platform points.
            "AVIACION ESPANOLA": "placement doubtful: the drawn hall lies ~150 m from CRTM's platform points, so "
                                 "which end is nearer the exits is not known"}


def train_for(line: str, branch: str) -> dict:
    cars, profile, fills = BRANCH_TRAINS.get(branch) or TRAINS[line]
    return {"cars": cars, "profile": profile, "fills_platform": fills,
            "length_m": round(cars * (NARROW_CAR_M if profile == "narrow" else WIDE_CAR_M), 1)}


# ---------- walking graph, rebuilt from the stored points ----------

def pairs_within(P: np.ndarray, r: float) -> list[tuple[int, int]]:
    """Index pairs (i < j) of 2D points at most r apart (scipy's cKDTree.query_pairs, without scipy)."""
    cell = np.floor(P / r).astype(np.int64)
    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, (a, b) in enumerate(map(tuple, cell)):
        buckets[(a, b)].append(i)
    arr = {k: np.array(v) for k, v in buckets.items()}
    out = []
    for (a, b), I in arr.items():
        for da in (-1, 0, 1):
            for db in (-1, 0, 1):
                J = arr.get((a + da, b + db))
                if J is None:
                    continue
                d = np.linalg.norm(P[I][:, None, :] - P[J][None, :, :], axis=2)
                ii, jj = np.where(d <= r)
                out += [(int(x), int(y)) for x, y in zip(I[ii], J[jj]) if x < y]
    return out


def _cost(kinds, i, j, d, dy) -> float:
    length = math.hypot(d, dy)
    k = kinds[i] if kinds[i] in ("stairs", "escalator") else kinds[j]
    if k == "escalator":
        return length / SPEEDS["escalator"]
    if k == "stairs" and abs(dy) > 0.05:
        return length / (SPEEDS["stairs_up"] if dy > 0 else SPEEDS["stairs_down"])
    return length / SPEEDS["walk"]


def chain_parts(X: np.ndarray, kinds: list[str], tol: float = 0.03) -> list[list[int]]:
    """Authored links: runs of stair, escalator or passage points evenly spaced along a straight line (one link
    each: a flight, or a ramp drawn as a passage), which station_graph_gltf.build joins end to end whatever their
    slope. (Level passages come out in pieces, which is harmless: their points are joined anyway.)"""
    out, n, i = [], len(X), 0
    while i < n:
        if kinds[i] not in ("stairs", "escalator", "passage"):
            i += 1
            continue
        e = i
        while e + 1 < n and kinds[e + 1] == kinds[i]:
            e += 1
        k = i
        while k < e:
            m = k + 1  # extend the flight while every point so far sits on an even spacing from X[k] to X[m + 1]
            while m + 1 <= e:
                j = np.arange(m + 2 - k)[:, None]
                if np.abs(X[k:m + 2] - (X[k] + j * (X[m + 1] - X[k]) / (m + 1 - k))).max() > tol:
                    break
                m += 1
            out.append(list(range(k, m + 1)))
            k = m + 1
        i = e + 1
    return out


def rebuild(g: dict) -> tuple[np.ndarray, list[str], list[list[tuple[int, float, str]]]]:
    """Points, kinds and links (u -> [(v, seconds, "walk" | "lift")]) of a stored walking graph."""
    X, kinds = np.array(g["nodes"], float), g["node_kind"]
    n = len(X)
    real = [i for i in range(n) if kinds[i] != "street"]
    adj: list[list] = [[] for _ in range(n)]

    def link(i, j, d, dy):
        adj[i].append((j, _cost(kinds, i, j, d, dy), "walk"))
        adj[j].append((i, _cost(kinds, j, i, d, -dy), "walk"))

    for a, b in pairs_within(X[real, :2], LINK_M):
        i, j = real[a], real[b]
        d, dy = math.hypot(*(X[i, :2] - X[j, :2])), X[j, 2] - X[i, 2]
        on_stairs = kinds[i] in ("stairs", "escalator") or kinds[j] in ("stairs", "escalator")
        if abs(dy) <= (MAX_SLOPE * d if on_stairs else MAX_STEP):
            link(i, j, d, dy)
    if str(g.get("model", "")).startswith("scripts/authored"):
        for part in chain_parts(X, kinds):
            if kinds[part[0]] == "passage" and len(part) < 3:
                continue  # two points of a passage's grid, or of two passages: not a drawn ramp
            for i, j in zip(part, part[1:]):
                d, dy = math.hypot(*(X[i, :2] - X[j, :2])), X[j, 2] - X[i, 2]
                if d <= 1.0:  # a link's points are under 1 m apart in plan (every 0.5 m, at least two)
                    link(i, j, max(d, abs(dy) / 0.58), dy)
    ff = np.array([i for i in real if kinds[i] in ("floor", "passage")], int)
    street = iter(i for i in range(n) if kinds[i] == "street")
    for lift in g.get("lifts", []):
        c = np.array([lift["x"], lift["z"]])
        near = ff[(np.linalg.norm(X[ff, :2] - c, axis=1) <= 3.5) & (X[ff, 2] >= lift["bottom"] - 1.5) & (X[ff, 2] <= lift["top"] + 1.5)] if len(ff) else []
        stops: dict[float, int] = {}
        for k in near:
            lvl = round(X[k, 2] * 2) / 2
            if lvl not in stops or math.dist(X[k, :2], c) < math.dist(X[stops[lvl], :2], c):
                stops[lvl] = int(k)
        merged: list[int] = []
        for k in sorted(stops.values(), key=lambda k: X[k, 2]):
            if not merged or X[k, 2] - X[merged[-1], 2] > 2:
                merged.append(k)
        for a in merged:
            for b in merged:
                if a != b:
                    adj[a].append((b, LIFT["wait_s"] + LIFT["doors_s"] + abs(X[b, 2] - X[a, 2]) / LIFT["speed"], "lift"))
        if lift.get("to_street"):
            k = next(street, None)
            if k is None:
                continue
            for s in merged:
                t = LIFT["wait_s"] + LIFT["doors_s"] + abs(X[s, 2]) / LIFT["speed"]
                adj[k].append((s, t, "lift"))
                adj[s].append((k, t, "lift"))
    return X, kinds, adj


def reverse(adj):
    r: list[list] = [[] for _ in adj]
    for u, es in enumerate(adj):
        for v, w, how in es:
            r[v].append((u, w, how))
    return r


def times_to(radj, targets: list[int], lifts: bool) -> tuple[np.ndarray, np.ndarray]:
    """Seconds from every point to the nearest of `targets` (Dijkstra on the reversed links), and each point's next
    point on that way (-1 at a target or where unreachable)."""
    n = len(radj)
    dist, nxt = np.full(n, np.inf), np.full(n, -1, int)
    heap = [(0.0, t) for t in targets]
    for t in targets:
        dist[t] = 0.0
    heapq.heapify(heap)
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist[u]:
            continue
        for v, w, how in radj[u]:
            if how == "lift" and not lifts:
                continue
            nd = d + w
            if nd < dist[v]:
                dist[v], nxt[v] = nd, u
                heapq.heappush(heap, (nd, v))
    return dist, nxt


# ---------- platforms and the train on them ----------

def platform_geometry(X: np.ndarray, nodes: list[int]) -> dict:
    P = X[nodes, :2]
    c = P.mean(0)
    axis = np.linalg.svd(P - c, full_matrices=False)[2][0]
    across = np.array([-axis[1], axis[0]])
    t, o = (P - c) @ axis, (P - c) @ across
    t0, t1 = np.percentile(t, [1, 99])
    return {"nodes": np.array(nodes), "centre": c, "axis": axis, "t": t, "o": o, "t0": float(t0), "t1": float(t1),
            "o_mid": float(np.median(o)), "length_m": float(t1 - t0), "y": float(np.median(X[nodes, 2]))}


def train_positions(pg: dict, heading: np.ndarray, train_m: float, back_m: float = 0.0) -> np.ndarray:
    """Along-platform coordinate of each sampled train position (0 = front ... 1 = rear): the front at the platform
    end the train is heading for, set back from it by `back_m` (negative: past the drawn end, for a drawn platform
    shorter than the train). The train keeps its length; a position beyond the drawn platform walks on to it."""
    ahead = float(heading @ pg["axis"]) > 0
    sign = 1 if ahead else -1
    head = (pg["t1"] if ahead else pg["t0"]) - sign * back_m
    u = np.linspace(0, 1, N_POS)
    return head - sign * u * train_m


def placements(lengths: list[float], train_m: float) -> np.ndarray:
    """Set-backs of the train's front from the drawn head end (metres) that the drawing can't tell apart: a train
    shorter than the drawn platform may stop anywhere along it (where a short train stops, and where a full one's
    real platform lies in a drawn floor that also takes in a corridor or landing, are not known), a train longer
    than it may overhang either end; and the drawn ends themselves are good to PLACEMENT_JITTER_M."""
    lo = min(min(0.0, L - train_m) for L in lengths) - PLACEMENT_JITTER_M
    hi = max(max(0.0, L - train_m) for L in lengths) + PLACEMENT_JITTER_M
    return np.unique(np.r_[np.arange(lo, hi, PLACEMENT_STEP_M), hi, 0.0])


def position_times(pg: dict, s: np.ndarray, T: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Seconds from each train position to the target, given `T` (seconds from each graph point): a straight walk
    along the platform to the best platform point, then on from there. Also which platform point (index into
    pg["nodes"]) each position goes through."""
    Tp = T[pg["nodes"]]
    ok = np.isfinite(Tp)
    if not ok.any():
        return np.full(len(s), np.inf), np.zeros(len(s), int)
    walk = np.hypot(pg["t"][None, ok] - s[:, None], pg["o"][None, ok] - pg["o_mid"]) / SPEEDS["walk"]
    tot = walk + Tp[ok][None, :]
    k = np.argmin(tot, axis=1)
    return tot[np.arange(len(s)), k], np.where(ok)[0][k]


ZONES = {"front": (0.0, 1 / 3), "middle": (1 / 3, 2 / 3), "rear": (2 / 3, 1.0)}


def _zone(pos: float) -> str:
    return "front" if pos < 1 / 3 else "rear" if pos > 2 / 3 else "middle"


def summarise(times: np.ndarray, train: dict, alternatives: list[np.ndarray] | None = None, slide_m: float = 0.0,
              stop: dict | None = None) -> dict:
    """Best position, its stretch and label, and the times, from seconds per sampled position (the train at the
    drawn head end). `alternatives`: the same for the other placements of the train the drawing allows
    (placements()). The best position's car (or zone) holds only if, at every placement, riding in it is within
    GOOD_WITHIN_S of that placement's best; a car is named only where it holds (and the train fills its platform),
    else the zone where that holds, else nothing is advised. The savings are those of riding in the named car (or
    zone), the least over the placements. `stop`: where checks on the platform put the train (estimate_stops()):
    then a car is named even on a short train, and placement.stop says so."""
    u = np.linspace(0, 1, N_POS)
    b = int(np.argmin(times))
    lo = hi = b
    while lo > 0 and times[lo - 1] <= times[b] + GOOD_WITHIN_S:
        lo -= 1
    while hi < N_POS - 1 and times[hi + 1] <= times[b] + GOOD_WITHIN_S:
        hi += 1
    pos = float(u[b])
    zone = _zone(pos)
    cars = train["cars"]
    car = min(cars, int(pos * cars) + 1)
    every = [times] + list(alternatives or [])

    def holds(a: float, z: float) -> bool:
        m = (u >= a - 1e-9) & (u <= z + 1e-9)
        return all(float(t[m].min()) <= float(t.min()) + GOOD_WITHIN_S for t in every)

    car_holds = holds((car - 1) / cars, car / cars)
    zone_holds = holds(*ZONES[zone])
    name_car = (train["fills_platform"] or stop is not None) and car_holds
    a, z = ((car - 1) / cars, car / cars) if name_car else ZONES[zone]
    m = (u >= a - 1e-9) & (u <= z + 1e-9)
    saving = min(float(t.max() - t[m].min()) for t in every)
    saving_avg = min(float(t.mean() - t[m].min()) for t in every)
    return {"position": round(pos, 2), "good_range": [round(float(u[lo]), 2), round(float(u[hi]), 2)],
            "zone": zone, "car": car if name_car else None, "cars": cars,
            "label": f"car {car} of {cars} ({zone})" if name_car else zone,
            "seconds_best": round(float(times[b])), "seconds_worst": round(float(times.max())),
            "seconds_average": round(float(times.mean())),
            "saving_s": round(saving), "saving_vs_average_s": round(saving_avg),
            "placement": {"slide_m": round(slide_m, 1), "car_holds": car_holds, "zone_holds": zone_holds,
                          **({"stop": stop} if stop is not None else {})},
            "advise": bool(saving >= MIN_SAVING_S and zone_holds)}


def side_candidates(pgs: dict[str, dict], heading: np.ndarray, terminus: bool) -> tuple[list[str], str, list[str]]:
    """Platforms a train with this heading stops at, how to combine their times ("min": doors open on both, or
    "mean": we don't know which one), and flags. Metro de Madrid runs on the left."""
    ids = sorted(pgs)
    if len(ids) == 1:
        return ids, "min", []
    if terminus:
        return ids, "mean", ["terminus: arrival platform unknown, mean over the line's platforms"]
    left = np.array([heading[1], -heading[0]])  # in the graph frame (x east, z south): 90 degrees anticlockwise on the map
    off = {i: float(pgs[i]["centre"] @ left) for i in ids}
    order = sorted(ids, key=lambda i: -off[i])
    if off[order[0]] - off[order[1]] < SIDE_GAP_M:
        return ids, "mean", ["platforms not apart across the track: side unknown, mean over the line's platforms"]
    if len(ids) == 2:
        return order[:1], "min", []
    return order[:2], "min", ["spanish solution: side and island platform, doors on both sides, nearer one counts"]


# ---------- itineraries from CRTM's track segments ----------

def local(lat0: float, lon0: float):
    kx, kz = 111_320 * math.cos(math.radians(lat0)), 110_540
    return lambda lon, lat: np.array([(lon - lon0) * kx, (lat0 - lat) * kz])


def itineraries() -> list[dict]:
    """Per line branch and direction: stations in order (the first one, where no segment arrives, found at the
    start of the first segment) and the track segment arriving at each of the others."""
    from madridsim import config
    from madridsim.gtfs.network import layer_line, load_network, station_key
    net = load_network()
    feats = json.loads((config.LAYERS_DIR / "metro_tramos.geojson").read_text())["features"]
    groups: dict[tuple, list] = defaultdict(list)
    for f in feats:
        p = f["properties"]
        if f.get("geometry"):
            groups[(p["NUMEROLINEAUSUARIO"], str(p["SENTIDO"]), p["CODIGOITINERARIO"])].append(f)
    out = []
    for (branch, sentido, itin), fs in sorted(groups.items()):
        fs.sort(key=lambda f: f["properties"]["NUMEROORDEN"])
        line = layer_line("metro", branch)
        lon, lat = fs[0]["geometry"]["coordinates"][0][:2]
        origin = min(net.stations.values(), key=lambda s: math.hypot((s.lon - lon) * 84_000, (s.lat - lat) * 111_000)
                     if s.mode == "metro" else math.inf)
        keys = [origin.key] + [station_key("metro", f["properties"]["DENOMINACION"]) for f in fs]
        circular = line in CIRCULAR
        # GTFS direction_id: sentido - 1 (Metro feed: line 1 direction 0 heads for Valdecarros, CRTM's sentido 1);
        # on the circular lines both itineraries are sentido 1 and the GTFS shapes 6_1 / 6_2 are directions 0 / 1.
        gtfs_dir = (int(branch.split("-")[1]) - 1) if circular and "-" in branch else int(sentido) - 1
        out.append({"id": f"{branch}/{sentido}", "branch": branch, "line": line, "sentido": sentido, "circular": circular,
                    "gtfs_direction_id": gtfs_dir, "stations": keys,
                    "segments": [None] + [f["geometry"]["coordinates"] for f in fs],
                    # CRTM's platform (andenes CODIGOANDENCTM) the train stops at, per station (estimates() uses it).
                    "andenes": [None] + [f["properties"].get("CODIGOANDEN") for f in fs]})
    return out


def heading_at(itin: dict, i: int, xy, centre: np.ndarray) -> np.ndarray | None:
    """Unit direction of travel (graph frame) at station i of an itinerary: the track's tangent at the point
    nearest the platforms, over the segment arriving there and the one leaving."""
    pts = []
    if itin["segments"][i]:
        pts += [xy(*c[:2]) for c in itin["segments"][i]]
    nxt = i + 1 if i + 1 < len(itin["stations"]) else (1 if itin["circular"] else None)
    if nxt is not None and itin["segments"][nxt]:
        pts += [xy(*c[:2]) for c in itin["segments"][nxt]][1:]
    if len(pts) < 2:
        return None
    P = np.array(pts)
    seg = np.diff(P, axis=0)
    L = np.r_[0, np.cumsum(np.linalg.norm(seg, axis=1))]
    k = int(np.argmin(np.linalg.norm(P - centre, axis=1)))

    def at(s):
        s = min(max(s, 0), L[-1])
        j = min(int(np.searchsorted(L, s, side="right")) - 1, len(seg) - 1)
        f = (s - L[j]) / (L[j + 1] - L[j]) if L[j + 1] > L[j] else 0
        return P[j] + f * seg[j]
    h = at(L[k] + 40) - at(L[k] - 40)
    n = np.linalg.norm(h)
    return h / n if n > 0 else None


# ---------- the table ----------

def station_hints(key: str, g: dict, origin: tuple[float, float], exits: list[dict], net_lines: set[str],
                  itins: list[dict], names: dict[str, str], X=None, kinds=None, adj=None,
                  stops: dict | None = None, probe: dict | None = None) -> tuple[dict, dict]:
    """Hints for one station from its walking graph `g` (its lab file's origin, the station's CRTM exits and lines).
    Returns ({line: {direction id: entry}}, checks).
    stops: where checks on the platform put the train here, {(line, direction id) or line: {"window_m": [lo, hi],
    "from": "station" | "line", "checks": n}} (estimate_stops()). probe: {(line, direction id, target key): None}
    to fill in with {"backs": set-backs, "times": seconds per position at each, "cars", "range": the drawing's}."""
    if adj is None:
        X, kinds, adj = rebuild(g)
    radj = reverse(adj)
    xy = local(origin[1], origin[0])
    plats = {p["id"]: p for p in g["platforms"]}
    geo = {pid: platform_geometry(X, p["nodes"]) for pid, p in plats.items()}
    by_line: dict[str, list[str]] = defaultdict(list)
    for pid, p in plats.items():
        by_line[p["line"]].append(pid)
    # Targets: named exits (the station's CRTM street exits, matched to the graph's entrances by name or alias,
    # as build_exit_times.graph_times does).
    from build_exit_times import graph_entrance
    exit_targets = {}
    for ex in exits:
        if ex["name"] in exit_targets:
            continue
        e = graph_entrance(key, ex, g["entrances"], xy)
        if e is not None:
            exit_targets[ex["name"]] = (e["nodes"], bool(e["lift"]))
    cache: dict = {}

    def dist(tkey, nodes, lifts):
        if (tkey, lifts) not in cache:
            cache[(tkey, lifts)] = times_to(radj, nodes, lifts)
        return cache[(tkey, lifts)]

    # How far the rebuilt graph's times are from the stored routes (platform to exit, without lifts).
    errs = []
    ent_nodes = {e["id"]: e["nodes"] for e in g["entrances"]}
    for r in g["routes"]:
        if r["from"] in plats and r["to"] in ent_nodes and r["no_lift"] and r["no_lift"].get("grid_seconds") is not None:
            T, _ = dist(("ent", r["to"]), ent_nodes[r["to"]], False)
            m = float(T[plats[r["from"]]["nodes"]].min())
            if math.isfinite(m):
                errs.append(abs(m - r["no_lift"]["grid_seconds"]))
    checks = {"route_error_s_median": round(float(np.median(errs)), 1) if errs else None,
              "route_error_s_max": round(float(max(errs)), 1) if errs else None, "skipped": []}

    def directions(line: str, departing: bool):
        """(itinerary, index of this station) for each direction of `line` through it: arriving (alighting) or
        leaving (boarding)."""
        for it in itins:
            if it["line"] != line or key not in it["stations"]:
                continue
            last = len(it["stations"]) - 1
            for i, k in enumerate(it["stations"]):
                # A circular itinerary starts and ends at the same station: arrive at the end, leave from the start.
                if k == key and ((departing and i < last) or (not departing and i > 0)):
                    yield it, i

    # Sections (CRTM branches, not circular) of each line through this station: a terminus they share is handled by
    # SECTION_PLATFORMS, or skipped.
    sections: dict[str, set[str]] = defaultdict(set)
    for it in itins:
        if key in it["stations"] and not it["circular"]:
            sections[it["line"]].add(it["branch"])

    def side(line, it, i, departing):
        pids, section_flags = by_line[line], []
        faces = SECTION_PLATFORMS.get(key, {})
        if it["branch"] in faces:
            pids = [p for p in faces[it["branch"]] if p in plats and plats[p]["line"] == line]
            if not pids:
                return None, None, None, f"section {it['branch']}: platforms {faces[it['branch']]} not in the graph"
            section_flags = [f"shared terminus: section {it['branch']}'s own platform ({', '.join(pids)})"]
        elif len(sections[line]) > 1:
            return None, None, None, (f"two sections of line {line} ({', '.join(sorted(sections[line]))}): "
                                      "which platforms each uses is not known (SECTION_PLATFORMS)")
        centre = np.mean([geo[p]["centre"] for p in pids], axis=0)
        h = heading_at(it, i, xy, centre)
        if h is None:
            return None, None, None, "no track heading"
        align = min(abs(float(h @ geo[p]["axis"])) for p in pids)
        if align < MIN_ALIGNMENT:
            return None, None, None, f"platform axis and track heading disagree (|cos| {align:.2f})"
        end_of_line = (i == 0) if departing else (i == len(it["stations"]) - 1)
        cands, how, flags = side_candidates({p: geo[p] for p in pids}, h, end_of_line and not it["circular"])
        return h, cands, how, section_flags + flags

    # Departure platforms of other Metro lines, per direction (for "line:X/<direction>" targets).
    departures: dict[str, list[tuple[str, list[str], str]]] = defaultdict(list)
    for line in by_line:
        if line not in TRAINS:
            continue
        for it, i in directions(line, departing=True):
            h, cands, how, flags = side(line, it, i, True)
            if cands:
                departures[line].append((it["id"], cands, how))

    out: dict[str, dict] = {}
    for line in sorted(by_line):
        if line not in TRAINS or line not in net_lines:
            continue
        for it, i in directions(line, departing=False):
            h, cands, how, flags = side(line, it, i, False)
            if cands is None:
                checks["skipped"].append(f"{line} {it['id']}: {flags}")
                continue
            train = train_for(line, it["branch"])
            short = [p for p in cands if geo[p]["length_m"] < MIN_PLATFORM_SHARE * train["length_m"]]
            cands = [p for p in cands if p not in short]
            if not cands:
                checks["skipped"].append(f"{line} {it['id']}: drawn platform {', '.join(short)} shorter than "
                                         f"{MIN_PLATFORM_SHARE:.0%} of a {train['length_m']} m train")
                continue
            # The train with its front at the drawn head end, and the other placements the drawing allows; or
            # where checks on the platform put it.
            backs = drawn = placements([geo[p]["length_m"] for p in cands], train["length_m"])
            stop = (stops or {}).get((line, it["id"])) or (stops or {}).get(line)
            if stop:
                lo, hi = stop["window_m"]
                if stop["from"] == "line":  # another station's checks: within what this drawing allows
                    lo, hi = max(lo, float(drawn.min())), min(hi, float(drawn.max()))
                if lo <= hi:
                    backs = np.unique(np.r_[np.arange(lo, hi, PLACEMENT_STEP_M), hi])
                    stop = {**stop, "window_m": [round(lo, 1), round(hi, 1)]}
                else:
                    stop = None
            ref = 0.0 if stop is None else float(backs[np.argmin(np.abs(backs - (backs.min() + backs.max()) / 2))])
            slide_m = float(backs.max() - backs.min())
            pos_at = {float(b): {p: train_positions(geo[p], h, train["length_m"], float(b)) for p in cands} for b in backs}
            pos = pos_at[ref]
            probing = {t_ for (l_, d_, t_) in (probe or {}) if l_ == line and d_ == it["id"]}
            if probing:
                pmin, pmax = float(drawn.min()) - PLACEMENT_JITTER_M, float(drawn.max()) + PLACEMENT_JITTER_M
                probe_backs = [float(b) for b in STOP_GRID_M if pmin - 1e-9 <= b <= pmax + 1e-9]
                probe_at = {b: {p: train_positions(geo[p], h, train["length_m"], b) for p in cands} for b in probe_backs}

            def u_of(p, t):
                """Train position (0 front .. 1 rear) at along-platform coordinate t of platform p."""
                s_, u_ = pos[p], np.linspace(0, 1, N_POS)
                return float(np.interp(t, s_[::-1], u_[::-1]) if s_[0] > s_[-1] else np.interp(t, s_, u_))

            def profile(target_sets, tkey=None):
                """Seconds per position (combined over the candidate platforms, then the mean over target sets),
                and the access the best position uses. A target being probed (`tkey` in `probe`) is also timed at
                every probed set-back."""
                def per_targets(P):
                    out_ = []
                    for tkey, nodes, lifts in target_sets:
                        T, nxt = dist(tkey, nodes, lifts)
                        per_c = {p: position_times(geo[p], P[p], T) for p in cands}
                        stack = np.array([per_c[p][0] for p in cands])
                        comb = stack.min(0) if how == "min" else stack.mean(0)
                        if np.isfinite(comb).all():
                            out_.append((comb, per_c, T, nxt))
                    return out_
                per_target = per_targets(pos)
                if not per_target:
                    return None, None
                times = np.mean([c for c, *_ in per_target], axis=0)
                alts = []
                for b_, P in pos_at.items():
                    if b_ != ref:
                        pt = per_targets(P)
                        if len(pt) == len(per_target):
                            alts.append(np.mean([c for c, *_ in pt], axis=0))
                if tkey in probing:
                    got = {b_: per_targets(P) for b_, P in probe_at.items()}
                    got = {b_: np.mean([c for c, *_ in pt], axis=0) for b_, pt in got.items() if len(pt) == len(per_target)}
                    probe[(line, it["id"], tkey)] = {"backs": list(got), "times": list(got.values()), "cars": train["cars"],
                                                     "range": [float(drawn.min()), float(drawn.max())]}
                b = int(np.argmin(times))
                # Access: from the nearest target set, the platform point the best position walks to, then along
                # the route to where it first climbs (stairs, escalator, lift, or a change of level).
                comb, per_c, T, nxt = min(per_target, key=lambda x: x[0][b])
                p = min(cands, key=lambda q: per_c[q][0][b])
                node = int(geo[p]["nodes"][per_c[p][1][b]])
                kind = "level walk"  # the target is reached without leaving the platform's level
                while nxt[node] >= 0:
                    v = int(nxt[node])
                    if any(w == v and how_ == "lift" for w, _, how_ in adj[node]):
                        kind = "lift"
                        break
                    if kinds[v] in ("stairs", "escalator") or abs(X[v, 2] - geo[p]["y"]) > 1.0:
                        kind = kinds[v] if kinds[v] in ("stairs", "escalator") else "level change"
                        break
                    node = v
                t_acc = float((X[node, :2] - geo[p]["centre"]) @ geo[p]["axis"])
                extra = {"access": {"platform": p, "position": round(min(max(u_of(p, t_acc), 0.0), 1.0), 2), "kind": kind},
                         "_alternatives": alts}
                if how == "mean" and len(cands) > 1:
                    # Which platform the train comes in at is unknown: advise only where each platform's own best
                    # position falls in the combined good stretch.
                    u = np.linspace(0, 1, N_POS)
                    extra["per_platform_best"] = {q: round(float(u[np.argmin(np.mean([pc[q][0] for _, pc, _, _ in per_target], axis=0))]), 2)
                                                  for q in cands}
                return times, extra

            def entry(times, extra, **more):
                extra = dict(extra)
                row = {**summarise(times, train, extra.pop("_alternatives"), slide_m, stop), **extra, **more}
                if "per_platform_best" in extra:
                    lo, hi = row["good_range"]
                    row["platforms_agree"] = all(lo <= b <= hi for b in extra["per_platform_best"].values())
                    row["advise"] = row["advise"] and row["platforms_agree"]
                return row

            targets = {}
            for name, (nodes, lift) in sorted(exit_targets.items()):
                times, extra = profile([(("ent", name), nodes, lift)], f"exit:{name}")
                if times is not None:
                    targets[f"exit:{name}"] = entry(times, extra, lift_exit=lift)
            for other in sorted(by_line):
                if other == line:
                    continue
                sets = [(("plat", q), plats[q]["nodes"], False) for q in by_line[other]]
                times, extra = profile(sets, f"line:{other}")
                if times is not None:
                    targets[f"line:{other}"] = entry(times, extra)
                for dir_id, dcands, dhow in departures.get(other, []):
                    # Doors on both sides (or one platform): the nearer platform, one target; else the mean.
                    sets = ([(("plats", tuple(dcands)), [n for q in dcands for n in plats[q]["nodes"]], False)] if dhow == "min"
                            else [(("plat", q), plats[q]["nodes"], False) for q in dcands])
                    times, extra = profile(sets, f"line:{other}/{dir_id}")
                    if times is not None:
                        targets[f"line:{other}/{dir_id}"] = entry(times, extra)
            # The ways off the platform the targets' routes use (position along the train, kind).
            accesses = sorted({(r["access"]["platform"], r["access"]["position"], r["access"]["kind"]) for r in targets.values()},
                              key=lambda a: (a[1], a[0], a[2]))
            accesses = [{"platform": q, "position": u, "kind": k} for q, u, k in accesses]
            nxt_key = it["stations"][i + 1] if i + 1 < len(it["stations"]) else (it["stations"][1] if it["circular"] else None)
            out.setdefault(line, {})[it["id"]] = {
                "towards": it["stations"][-1], "towards_name": names.get(it["stations"][-1], it["stations"][-1]),
                "next": nxt_key, "branch": it["branch"], "sentido": it["sentido"],
                "gtfs_direction_id": it["gtfs_direction_id"], "circular": it["circular"],
                "platforms": cands, "platforms_combined": how, "flags": flags,
                "platform_length_m": round(float(np.mean([geo[p]["length_m"] for p in cands])), 1),
                "train": train, "accesses": accesses, "targets": targets,
            }
    return out, checks


# ---------- checks on the platform ----------

def load_checks(path: str | Path) -> list[dict]:
    """Checks from the API's SQLite file (data/carriage_checks.sqlite) or a JSON export of GET /api/carriage/checks
    ({"checks": [...]}, or the list itself)."""
    path = Path(path)
    if path.suffix in (".sqlite", ".db", ".sqlite3"):
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM checks ORDER BY at, id")]
        finally:
            conn.close()
    data = json.loads(path.read_text())
    return data["checks"] if isinstance(data, dict) else data


def check_claim(c: dict) -> tuple[str, object] | None:
    """What a check says about where the way to its target is along the train: ("at", car) / ("not", car) /
    ("zone", zone) / ("not zone", zone); None if nothing (a car is 1 = front ... cars)."""
    if c.get("verdict") == "car" and c.get("reported_car"):
        return "at", int(c["reported_car"])
    if c.get("verdict") in ("right", "wrong"):
        right = c["verdict"] == "right"
        if c.get("car"):
            return ("at" if right else "not"), int(c["car"])
        if c.get("zone") in ZONES:
            return ("zone" if right else "not zone"), c["zone"]
    return None


def agrees(times: np.ndarray, cars: int, claim: tuple[str, object]) -> bool:
    """Whether a train placement's seconds per position agree with a check: the car (zone) it names is within
    GOOD_WITHIN_S of the best position (for "not": isn't)."""
    u = np.linspace(0, 1, N_POS)
    kind, what = claim
    a, z = ZONES[what] if "zone" in kind else ((what - 1) / cars, what / cars)
    good = float(times[(u >= a - 1e-9) & (u <= z + 1e-9)].min()) <= float(times.min()) + GOOD_WITHIN_S
    return good if kind in ("at", "zone") else not good


def _window(votes: dict[float, int], need: int) -> list[float] | None:
    """The longest run of consecutive set-backs with the most votes (at least `need`): [first, last]; None if no
    set-back has enough, or if every set-back does (the checks then say nothing about where the train stops)."""
    if not votes:
        return None
    top = max(votes.values())
    if top < need or all(v == top for v in votes.values()):
        return None
    grid = sorted(votes)
    best, run = [], []
    for b in grid:
        if votes[b] == top and (not run or abs(b - run[-1] - PLACEMENT_STEP_M) < 1e-6):
            run.append(b)
        elif votes[b] == top:
            run = [b]
        else:
            run = []
        if len(run) > len(best):
            best = list(run)
    return [best[0], best[-1]]


def estimate_stops(checks: list[dict], probes: dict) -> tuple[dict, list[str]]:
    """Where checks on the platform put the train, from the targets' times at every probed set-back
    ({(station, line, direction, target): station_hints' probe entry}): ({station: {(line, direction): stop}},
    {line: stop}) as station_hints' `stops` (stop: {"window_m", "from", "checks"}), and a report, line by line."""
    agree: list[tuple[dict, set[float]]] = []
    report: list[str] = []
    for c in checks:
        claim = check_claim(c)
        pr = probes.get((c["station"], c["line"], c["direction"], c["target"]))
        if claim is None or pr is None:
            report.append(f"skipped check {c.get('id', '?')} at {c['station']} ({c['line']} {c['direction']} "
                          f"{c['target']}): {'nothing it says about a car or zone' if claim is None else 'target not in the table'}")
            continue
        ok = {b for b, t in zip(pr["backs"], pr["times"]) if agrees(t, pr["cars"], claim)}
        agree.append((c, ok))
        if not ok:
            report.append(f"{c['station']} line {c['line']} {c['direction']}: no stop of the train explains "
                          f"'{claim[0]} {claim[1]}' for {c['target']} (the drawing may be off there: stairs, exits)")
    by_station: dict = defaultdict(dict)
    groups: dict = defaultdict(list)
    for c, ok in agree:
        groups[(c["station"], c["line"], c["direction"])].append((c, ok))
    for (station, line, did), cs in sorted(groups.items()):
        grid = probes_grid(probes, station, line, did)
        votes = {b: sum(b in ok for _, ok in cs) for b in grid}
        w = _window(votes, max(1, math.ceil(AGREE_SHARE * len(cs))))
        if w:
            by_station[station][(line, did)] = {"window_m": w, "from": "station", "checks": len(cs)}
            report.append(f"{station} line {line} {did}: {len(cs)} check(s) put the train's front {w[0]:g} to "
                          f"{w[1]:g} m back from the drawn end")
    by_line: dict = {}
    for line in sorted({c["line"] for c, _ in agree}):
        cs = [(c, ok) for c, ok in agree if c["line"] == line and ok]  # checks some set-back explains
        stations = {c["station"] for c, _ in cs}
        if len(cs) < MIN_LINE_CHECKS or len(stations) < MIN_LINE_STATIONS:
            report.append(f"line {line}: {len(cs)} usable check(s) at {len(stations)} station(s): not enough to say where "
                          f"its trains stop (needs {MIN_LINE_CHECKS} at {MIN_LINE_STATIONS} stations)")
            continue
        votes = {float(b): sum(float(b) in ok for _, ok in cs) for b in STOP_GRID_M}
        w = _window(votes, math.ceil(AGREE_SHARE * len(cs)))
        if w:
            by_line[line] = {"window_m": w, "from": "line", "checks": len(cs)}
            report.append(f"line {line}: {len(cs)} checks at {len(stations)} stations put its trains' front {w[0]:g} "
                          f"to {w[1]:g} m back from the drawn end")
        else:
            report.append(f"line {line}: {len(cs)} checks at {len(stations)} stations don't agree on where its trains stop")
    return {"stations": dict(by_station), "lines": by_line}, report


def probes_grid(probes: dict, station: str, line: str, did: str) -> list[float]:
    """The set-backs probed for a station's line and direction (the same for each of its targets)."""
    for (s, l_, d, _t), pr in probes.items():
        if (s, l_, d) == (station, line, did):
            return pr["backs"]
    return []


def compare(old: dict, new: dict) -> tuple[dict, list[str]]:
    """What differs between two tables' advice (advise, car, zone), counted per kind and per line."""
    counts: dict = defaultdict(int)
    per_line: dict = defaultdict(int)
    samples: list[str] = []
    for st, lines in new["stations"].items():
        for line, dirs in lines.items():
            for did, e in dirs.items():
                for tk, r in e["targets"].items():
                    o = old["stations"].get(st, {}).get(line, {}).get(did, {}).get("targets", {}).get(tk)
                    counts["hints"] += 1
                    if o is None:
                        counts["new"] += 1
                        continue
                    was, now = (o["advise"], o["car"] if o["advise"] else None, o["zone"]), (r["advise"], r["car"] if r["advise"] else None, r["zone"])
                    if was == now:
                        continue
                    counts["changed"] += 1
                    per_line[line] += 1
                    kind = ("advice on" if now[0] and not was[0] else "advice off" if was[0] and not now[0]
                            else "car named" if now[1] and not was[1] else "car dropped" if was[1] and not now[1]
                            else "car moved" if was[1] != now[1] else "zone moved")
                    counts[kind] += 1
                    if len(samples) < 12:
                        samples.append(f"{st} {line} {did} {tk}: {o['label'] if o['advise'] else 'no advice'} -> "
                                       f"{r['label'] if r['advise'] else 'no advice'}")
    return {"counts": dict(counts), "per_line": dict(sorted(per_line.items()))}, samples


# ---------- estimates for stations without a walking graph ----------

def crtm_layout() -> tuple[dict, dict]:
    """From CRTM's Metro layers: per network station key, its point and its named street exits, each with the
    ticket hall (vestibulo) it leads to ({"origin": (lon, lat), "exits": [{"name", "lon", "lat", "hall", "hall_ll",
    "lift"}], "halls": {hall id: (lon, lat)}}); and every platform point (andenes) by CODIGOANDENCTM."""
    from build_exit_times import features
    from madridsim.gtfs.network import internal_access, load_network, station_key
    net = load_network()
    ll = lambda f: tuple(f["geometry"]["coordinates"][:2])  # noqa: E731
    code_key, origin = {}, {}
    for f in features("estaciones"):
        p = f["properties"]
        st = net.stations.get(station_key("metro", p["DENOMINACION"])) if p.get("DENOMINACION") else None
        if st and f.get("geometry"):
            code_key[p["CODIGOESTACION"]] = st.key
            origin.setdefault(st.key, ll(f))
    halls = {f["properties"]["CODIGOVESTIBULOCTM"]: ll(f) for f in features("vestibulos") if f.get("geometry")}
    out: dict = {k: {"origin": o, "exits": [], "halls": {}} for k, o in origin.items()}
    for f in features("vestibulos"):
        k = code_key.get(f["properties"]["CODIGOESTACION"])
        if k and f.get("geometry"):
            out[k]["halls"][f["properties"]["CODIGOVESTIBULOCTM"]] = ll(f)
    for f in features("accesos"):
        p, k = f["properties"], code_key.get(f["properties"]["CODIGOESTACION"])
        if k and f.get("geometry") and p.get("DENOMINACION") and not internal_access(p["DENOMINACION"], k, p.get("NIVEL")):
            hall = p.get("CODIGOVESTIBULOCTM")
            out[k]["exits"].append({"name": p["DENOMINACION"], "lon": ll(f)[0], "lat": ll(f)[1], "hall": hall,
                                    "hall_ll": halls.get(hall), "lift": "ascensor" in p["DENOMINACION"].lower()})
    platforms = {f["properties"]["CODIGOANDENCTM"]: ll(f) for f in features("andenes") if f.get("geometry")}
    return out, platforms


def _est_zone(s: float) -> str | None:
    return "front" if s > EST_ZONE_M else "rear" if s < -EST_ZONE_M else None


def est_row(zone: str, cars: int, held: str | None, **est) -> dict:
    """A table row for an estimate: the zone only (never a car), its third of the train, and why it is held back
    (held: a HELD code, or None where it is advised)."""
    return {"position": EST_POSITION[zone], "good_range": [round(ZONES[zone][0], 2), round(ZONES[zone][1], 2)],
            "zone": zone, "car": None, "cars": cars, "label": zone, "advise": held is None, "estimated": True,
            "estimate": {**est, "held": held}}


def estimate_station(key: str, lay: dict, platform_pts: dict, itins: list[dict], net_lines: set[str],
                     names: dict[str, str]) -> tuple[dict, list[str]]:
    """Estimated zones for one station without a walking graph, from CRTM's layers alone ({line: {direction id:
    entry}} as station_hints' entries, but geometry_source "estimate" and exits only), and what was skipped.
    For each arriving train (CRTM itinerary): the platform point it stops at (tramos.CODIGOANDEN -> andenes), the
    track's heading there (heading_at), and for each named street exit how far ahead of that point (along the
    heading) the exit and its ticket hall are. Both more than EST_ZONE_M ahead: the front; both that far behind:
    the rear. Otherwise, and wherever a HELD rule applies, the row is kept but not advised (a check on the platform
    can still be filed under it, and moves it on the next rebuild: apply_estimate_checks())."""
    xy = local(lay["origin"][1], lay["origin"][0])
    n_halls = len({e["hall"] for e in lay["exits"] if e["hall"] is not None} | set(lay["halls"]))
    skipped: list[str] = []
    out: dict = {}
    for it in itins:
        line = it["line"]
        if line not in TRAINS or line not in net_lines or key not in it["stations"]:
            continue
        for i, k in enumerate(it["stations"]):
            if k != key or i == 0:  # nobody gets off where the train starts
                continue
            code = (it.get("andenes") or [None] * (i + 1))[i]
            if code not in platform_pts:
                skipped.append(f"{line} {it['id']}: no CRTM platform point")
                continue
            ref = xy(*platform_pts[code])
            h = heading_at(it, i, xy, ref)
            if h is None:
                skipped.append(f"{line} {it['id']}: no track heading")
                continue
            train = train_for(line, it["branch"])
            terminus = i == len(it["stations"]) - 1 and not it["circular"]
            interchange = len({l_ for l_ in net_lines if l_ in TRAINS}) > 1
            by_name: dict[str, list[dict]] = defaultdict(list)
            for e in lay["exits"]:
                by_name[e["name"]].append(e)
            targets = {}
            for name, exs in sorted(by_name.items()):
                rows = []
                for e in exs:
                    sa = float((xy(e["lon"], e["lat"]) - ref) @ h)
                    sv = float((xy(*e["hall_ll"]) - ref) @ h) if e["hall_ll"] else None
                    za, zv = _est_zone(sa), (_est_zone(sv) if sv is not None else None)
                    held = None
                    if sv is None:
                        held = "no_hall"
                    elif za is None or zv is None:
                        held = "near_middle"
                    elif za != zv:
                        held = "disagree"
                    elif n_halls > 1 and min(abs(sa), abs(sv)) < EST_MULTI_HALL_M:
                        held = "multi_hall_close"
                    zone = za if za and (za == zv or zv is None) else zv or za or "middle"
                    rows.append((zone, held, {"exit_m": round(sa), "hall_m": None if sv is None else round(sv),
                                              "hall": e["hall"], "halls": n_halls}))
                zone, held, est = rows[0]
                if len({(z, h_) for z, h_, _ in rows}) > 1:  # exits of the same name that don't agree
                    held = "name_clash"
                if held is None and terminus and interchange:  # either platform, and passages to other lines
                    held = "interchange_terminus"
                if held is None and not train["fills_platform"]:
                    held = "short_train"
                targets[f"exit:{name}"] = est_row(zone, train["cars"], held, **est)
            if not targets:
                continue
            nxt_key = it["stations"][i + 1] if i + 1 < len(it["stations"]) else (it["stations"][1] if it["circular"] else None)
            out.setdefault(line, {})[it["id"]] = {
                "towards": it["stations"][-1], "towards_name": names.get(it["stations"][-1], it["stations"][-1]),
                "next": nxt_key, "branch": it["branch"], "sentido": it["sentido"],
                "gtfs_direction_id": it["gtfs_direction_id"], "circular": it["circular"],
                "platforms": [str(code)], "platforms_combined": "min",
                "flags": ["terminus: the train may arrive at either platform"] if terminus else [],
                "train": train, "targets": targets, "geometry_source": "estimate", "estimated": True,
            }
    return out, skipped


def apply_estimate_checks(est: dict, checks: list[dict]) -> list[str]:
    """Checks on the platform filed under estimated rows (api/carriage_checks.py: the same records as for the
    graph's hints) decide those rows' zones: each check says the way off the platform to its exit is in a zone
    ("car" N: the zone of car N; "right": the zone shown; "wrong": not the zone shown). An exit's checks speak for
    every exit through the same ticket hall, for that station and direction (one hall, one way down to the
    platform). The zone at least AGREE_SHARE of a hall's checks put it in (and more than say it isn't there)
    becomes the rows' zone, advised even on lines 8, 11 and 12 (the check says where the way off is along the
    stopped train, whatever the train's length); where the checks only say the estimate is wrong, or don't agree,
    the rows are held back. Changes `est` in place; returns a report."""
    report = []
    groups: dict = defaultdict(list)
    for c in checks:
        e = est.get(c.get("station"), {}).get(c.get("line"), {}).get(c.get("direction"))
        if e is None or c.get("target") not in e["targets"]:
            continue
        claim = check_claim(c)
        if claim is None or claim[0] in ("not",):  # "not car N": estimates never name a car
            continue
        kind, what = claim
        zone = _zone((what - 0.5) / e["train"]["cars"]) if kind == "at" else what
        hall = e["targets"][c["target"]]["estimate"].get("hall")
        groups[(c["station"], c["line"], c["direction"], hall if hall is not None else c["target"])].append(
            (c["target"], kind != "not zone", zone))
    for (station, line, did, hall), claims in sorted(groups.items(), key=lambda kv: tuple(map(str, kv[0]))):
        e = est[station][line][did]
        pos = defaultdict(int)
        neg = defaultdict(int)
        for _t, yes, z in claims:
            (pos if yes else neg)[z] += 1
        total = sum(pos.values())
        top = max(pos, key=lambda z: pos[z]) if pos else None
        rows = [t for t, r in e["targets"].items() if (r["estimate"].get("hall") == hall) or t == hall]
        for t in rows:
            r = e["targets"][t]
            if top and pos[top] >= AGREE_SHARE * total and pos[top] > neg[top]:
                zone, held = top, None
            elif neg[r["zone"]] and neg[r["zone"]] >= pos[r["zone"]]:
                zone, held = r["zone"], "checks_wrong"
            elif pos:
                zone, held = r["zone"], "checks_disagree"
            else:  # only "not" some other zone: nothing against this row
                zone, held = r["zone"], r["estimate"]["held"]
            est_info = {k: v for k, v in r["estimate"].items() if k != "held"}
            est_info["checks"] = {"n": len(claims), "for": dict(pos), "against": dict(neg),
                                  "via": "exit" if any(t_ == t for t_, _, _ in claims) else "hall"}
            e["targets"][t] = est_row(zone, r["cars"], held, **est_info)
        report.append(f"{station} line {line} {did}, hall {hall}: {len(claims)} check(s) -> "
                      + (f"{top} for {len(rows)} exit(s)" if e['targets'][rows[0]]['advise'] else
                         f"held back ({e['targets'][rows[0]]['estimate']['held']})"))
    return report


def graph_stations() -> list[str]:
    """The stations with a walking graph (scripts/build_exit_times.py's GRAPHS whose graph file exists), which
    always use it: no estimate is made for them."""
    from build_exit_times import GRAPHS
    from madridsim.gtfs.network import load_network
    net = load_network()
    return sorted(k for k, (_slug, gf) in GRAPHS.items() if (LAB / gf).exists() and k in net.stations)


def estimates(skip, itins: list[dict], names: dict[str, str], checks: list[dict] | None = None,
              layout: tuple[dict, dict] | None = None) -> tuple[dict, dict, list[str]]:
    """Estimated rows for every Metro station not in `skip` (the stations with a walking graph): ({station: {line:
    {direction id: entry}}}, counts, report)."""
    from madridsim.gtfs.network import load_network
    net = load_network()
    lay, platform_pts = layout or crtm_layout()
    skip = set(skip)
    out, report = {}, []
    for key in sorted(lay):
        if key in skip or key not in net.stations:
            continue
        lines, skipped = estimate_station(key, lay[key], platform_pts, itins, net.stations[key].lines, names)
        report += [f"{key} {s}" for s in skipped]
        if lines:
            out[key] = lines
    if checks:
        report += apply_estimate_checks(out, checks)
    return out, estimate_counts(out), report


def estimate_counts(est: dict) -> dict:
    """Stations, station-directions and exit rows with advice, per line, and the rows held back, per reason."""
    rows = [(s, line, did, r) for s, lines in est.items() for line, dirs in lines.items() for did, e in dirs.items()
            for r in e["targets"].values()]
    adv = [x for x in rows if x[3]["advise"]]
    per_line: dict = defaultdict(lambda: {"stations": set(), "directions": set(), "rows": 0})
    for s, line, did, _r in adv:
        per_line[line]["stations"].add(s)
        per_line[line]["directions"].add((s, did))
        per_line[line]["rows"] += 1
    held: dict = defaultdict(int)
    for *_x, r in rows:
        if not r["advise"]:
            held[r["estimate"]["held"]] += 1
    return {"stations": len({x[0] for x in adv}), "directions": len({(x[0], x[1], x[2]) for x in adv}),
            "rows": len(adv), "stations_considered": len(est), "rows_considered": len(rows),
            "per_line": {k: {"stations": len(v["stations"]), "directions": len(v["directions"]), "rows": v["rows"]}
                         for k, v in sorted(per_line.items(), key=lambda kv: (len(kv[0]), kv[0]))},
            "held": dict(sorted(held.items()))}


# ---------- the build ----------

def build(checks: list[dict] | None = None, quiet: bool = False) -> tuple[dict, list[str]]:
    """The whole table, and (with checks) the report of where they put the trains."""
    from build_exit_times import GRAPHS, crtm_stations
    from madridsim.gtfs.network import load_network
    net = load_network()
    crtm = crtm_stations()
    itins = itineraries()
    names = {k: s.name for k, s in net.stations.items()}
    graphs: dict[str, tuple] = {}
    todo = []
    for key, (slug, gf) in sorted(GRAPHS.items()):
        if not (LAB / gf).exists() or key not in net.stations:
            continue
        g = json.loads((LAB / gf).read_text())
        if gf not in graphs:
            graphs[gf] = rebuild(g)
        origin = json.loads((LAB / f"{slug}.json").read_text())["origin"]
        todo.append((key, g, origin, graphs[gf]))

    def hints_for(key, g, origin, graph, **kw):
        X, kinds, adj = graph
        return station_hints(key, g, origin, crtm.get(key, {}).get("exits", []), net.stations[key].lines,
                             itins, names, X, kinds, adj, **kw)

    stops, report = {"stations": {}, "lines": {}}, []
    if checks:
        # First pass: time each checked target at every set-back of the train, at the stations with checks.
        probes: dict = {}
        for key, g, origin, graph in todo:
            if key in NO_HINTS:
                continue
            mine = {(c["line"], c["direction"], c["target"]): None for c in checks if c["station"] == key}
            if mine:
                hints_for(key, g, origin, graph, probe=mine)
                probes.update({(key, *k): v for k, v in mine.items() if v is not None})
        stops, report = estimate_stops(checks, probes)
    table, checks_out = {}, {}
    for key, g, origin, graph in todo:
        if key in NO_HINTS:
            # No rows from the graph; the station is still in `todo`, so estimates() skips it too.
            checks_out[key] = {"route_error_s_median": None, "route_error_s_max": None,
                               "skipped": [f"no hints: {NO_HINTS[key]}"]}
            if not quiet:
                print(f"{key}: no hints ({NO_HINTS[key]})", flush=True)
            continue
        here = {**stops["lines"], **stops["stations"].get(key, {})}
        lines, chk = hints_for(key, g, origin, graph, stops=here or None)
        checks_out[key] = chk
        # Where the geometry comes from (Albert's 3D model, or hand-authored on his drawing), and what's known to
        # be out of date in it.
        source = "drawing" if str(g.get("model", "")).startswith("scripts/authored") else "model"
        for d in lines.values():
            for e in d.values():
                e["geometry_source"] = source
                if key in LAYOUT_CAVEATS:
                    e["flags"] = e["flags"] + [f"layout: {LAYOUT_CAVEATS[key]}"]
        if lines:
            table[key] = lines
        if not quiet:
            n = sum(len(t["targets"]) for d in lines.values() for t in d.values())
            a = sum(r["advise"] for d in lines.values() for t in d.values() for r in t["targets"].values())
            print(f"{key}: {sum(len(d) for d in lines.values())} directions, {n} targets, {a} advised"
                  + (f"; skipped {chk['skipped']}" if chk["skipped"] else ""), flush=True)
    lines_order = {}
    for it in itins:
        lines_order.setdefault(it["line"], {})[it["id"]] = {"stations": it["stations"], "circular": it["circular"],
                                                            "gtfs_direction_id": it["gtfs_direction_id"]}
    out = {
        "about": "Where to ride in the train, built by scripts/build_carriage_hints.py from the stations' walking "
                 "graphs. stations -> line -> direction id (CRTM branch/sentido) -> targets ('exit:<CRTM exit name>', "
                 "'line:<X>', 'line:<X>/<direction id>') -> best position along the train (0 front .. 1 rear), "
                 "seconds from the best, worst and average position, and whether to advise (saving >= "
                 f"{MIN_SAVING_S:.0f} s, at every placement of the train). Metro runs on the left; the train stops with its "
                 "front at the platform's head end, which the drawings place only to within 'placement.slide_m': a car "
                 "(never on lines 8, 11, 12) or else a zone is named only where riding in it is within good_within_s "
                 "of the best at every placement ('placement.car_holds' / 'zone_holds'); savings are the least over "
                 "the placements. geometry_source: 'model' (Albert Guillaumes's 3D model) or 'drawing' (hand-authored "
                 "on his drawing).",
        "min_saving_s": MIN_SAVING_S, "good_within_s": GOOD_WITHIN_S, "placement_jitter_m": PLACEMENT_JITTER_M,
        "train_sources": {"cars_per_line": "es.wikipedia.org/wiki/Metro_de_Madrid (line table, composition); "
                                           "en.wikipedia.org/wiki/Madrid_Metro agrees",
                          "narrow_car_m": "es.wikipedia.org/wiki/Metro_de_Madrid: 14,72 m",
                          "wide_car_m": "en.wikipedia.org/wiki/Madrid_Metro: approximately 18 m"},
        "itineraries": lines_order, "stations": table, "checks": checks_out,
    }
    if checks:
        out["about"] += (" With checks on the platform (--checks), placement.stop says where they put the train "
                         "(window_m: its front's set-back from the drawn head end; from: this station's checks or the "
                         "line's), and a car may then be named on lines 8, 11 and 12 too.")
        out["stops_from_checks"] = {"checks": len(checks), "lines": stops["lines"],
                                    "stations": {k: {f"{l_} {d}": v for (l_, d), v in s.items()}
                                                 for k, s in stops["stations"].items()}}
    # Estimates for the stations without a walking graph (section 8), after everything above so that the graph's
    # part of the file is the same whether or not they are made. A station with a graph never gets one.
    est, counts, est_report = estimates({key for key, *_ in todo}, itins, names, checks)
    report += est_report if checks else []
    out["estimates_about"] = (
        "Rough advice for Metro stations without a walking graph, from CRTM's layers alone (no platform drawing): "
        "estimates -> station -> line -> direction id -> targets ('exit:<CRTM exit name>' only) -> zone ('front', "
        "'rear'; 'middle' only from checks), never a car. A street exit and its ticket hall both more than "
        f"{EST_ZONE_M:.0f} m ahead of the platform point CRTM gives for the train (andenes, via tramos.CODIGOANDEN), "
        "along the track: the front; that far behind: the rear. Held back (advise false, estimate.held says why): "
        f"exit or hall nearer the platform point than that (near_middle; {EST_MULTI_HALL_M:.0f} m where the station "
        "has more than one hall: multi_hall_close), exit and hall on different sides (disagree), no hall (no_hall), "
        "exits of one name that disagree (name_clash), a terminus at an interchange (interchange_terminus), short "
        "trains on long platforms (lines 8, 11, 12 and the branches: short_train). Checks on the platform filed "
        "under an estimate set the zone of every exit through its hall (estimate.checks), or hold them back "
        "(checks_wrong, checks_disagree). geometry_source 'estimate'. Replaced by the graph's rows once the "
        "station has a walking graph.")
    out["estimate_counts"] = counts
    out["estimates"] = est
    return out, report


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--checks", help="checks on the platform: data/carriage_checks.sqlite or a JSON export of "
                                     "GET /api/carriage/checks (default: none, the table from the drawings alone)")
    ap.add_argument("--dry-run", action="store_true", help="don't write: print what would change against --out")
    ap.add_argument("--out", default=str(OUT), help=f"the table to write (default {OUT.relative_to(ROOT)})")
    args = ap.parse_args(argv)
    out_path = Path(args.out)
    checks = load_checks(args.checks) if args.checks else []
    if args.checks:
        print(f"{len(checks)} checks on the platform from {args.checks}")
    table, report = build(checks, quiet=args.dry_run)
    for line in report:
        print("  " + line)
    t = table["stations"]
    n = sum(len(e["targets"]) for s in t.values() for d in s.values() for e in d.values())
    a = sum(r["advise"] for s in t.values() for d in s.values() for e in d.values() for r in e["targets"].values())
    if args.dry_run:
        if out_path.exists():
            diff, samples = compare(json.loads(out_path.read_text()), table)
            c = diff["counts"]
            print(f"dry run: {len(t)} stations, {n} hints, {a} advised; {c.get('changed', 0)} would change against "
                  f"{out_path.name}: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items()) if k not in ("hints", "changed"))
                  + (f"; per line {diff['per_line']}" if diff["per_line"] else ""))
            for s_ in samples:
                print("  " + s_)
        return
    out_path.write_text(json.dumps(table, ensure_ascii=False, separators=(",", ":")))
    try:
        shown = out_path.resolve().relative_to(ROOT)
    except ValueError:
        shown = out_path
    print(f"{len(t)} stations, {n} station/line/direction/target hints, {a} advised (saving >= {MIN_SAVING_S:.0f} s) "
          f"-> {shown}")
    ec = table["estimate_counts"]
    print(f"estimates (stations without a graph): {ec['stations']} stations, {ec['directions']} station-directions, "
          f"{ec['rows']} exit rows advised; held back {ec['held']}; per line "
          + ", ".join(f"{k}: {v['stations']} st / {v['rows']} rows" for k, v in ec["per_line"].items()))


if __name__ == "__main__":
    main()
