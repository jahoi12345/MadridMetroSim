"""Which EMT stops to poll so the most bus lines, in both directions, get their gaps measured.

The router plans a bus as "every N minutes" and needs each line's gap irregularity. A line direction's gaps
can be read at any stop it serves, so choosing stops is a set-cover problem: take the stop that adds the most
line directions not yet measured, repeat. The busiest stops (the old pick) are poor at it because the same
trunk lines serve them all.

A line direction counts as measured at a stop only if the stop is not among its first or last few: buses leave a
terminus on schedule, so the gaps there are tidier than anywhere else on the line. Directions whose scheduled
gap is long (over `max_headway` minutes) are left out; they yield too few gaps to calibrate.
"""

import csv
import math
from collections import defaultdict
from dataclasses import dataclass

from madridsim import config

SKIP_ENDS = 2  # first/last stops of a pattern where a line is not counted as measured
MAX_HEADWAY_MIN = 30.0
SPREAD_CAP_M = 1500  # among equally good stops, prefer the one farther from the stops already picked, up to this
REQUEST_S = 1.1  # mean latency of an arrivals request, as logged (Oct 2026)
DAY_S = 86400


@dataclass
class Pick:
    stop_id: str
    name: str
    new: int  # line directions this stop measures that no earlier pick did
    directions: int  # cumulative line directions measured
    lines: int  # cumulative lines with at least one direction measured
    routes: int  # lines serving the stop at all


@dataclass
class Feed:
    where: dict  # (route_id, direction) -> stop ids where that line direction counts as measured
    headway: dict  # (route_id, direction) -> shortest scheduled gap, minutes
    served: dict  # stop id -> number of routes serving it, ends included
    coords: dict  # stop id -> (lat, lon)
    names: dict  # stop id -> name


def _rows(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot((a[0] - b[0]) * 111_320, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))


def load_feed(skip_ends: int = SKIP_ENDS) -> Feed:
    """Read the EMT GTFS. Only trips with a frequency row count, as in the router's model, so the stops are the
    ones the router can ride from."""
    feed = config.GTFS_DIR / "emt"
    pair_of = {t["trip_id"]: (t["route_id"], t.get("direction_id", "")) for t in _rows(feed / "trips.txt")}
    headway: dict = {}
    timetabled = set()
    for f in _rows(feed / "frequencies.txt"):
        pair = pair_of.get(f["trip_id"])
        if pair:
            timetabled.add(f["trip_id"])
            headway[pair] = min(headway.get(pair, math.inf), int(f["headway_secs"]) / 60)
    seqs = defaultdict(list)
    for st in _rows(feed / "stop_times.txt"):
        if st["trip_id"] in timetabled:
            seqs[st["trip_id"]].append((int(st["stop_sequence"]), st["stop_id"]))
    where: dict = defaultdict(set)
    serving: dict = defaultdict(set)
    for tid, seq in seqs.items():
        pair = pair_of[tid]
        stops = [s for _, s in sorted(seq)]
        where[pair].update(stops[skip_ends:len(stops) - skip_ends] or stops)
        for s in stops:
            serving[s].add(pair[0])
    coords, names = {}, {}
    for s in _rows(feed / "stops.txt"):
        coords[s["stop_id"]] = (float(s["stop_lat"]), float(s["stop_lon"]))
        names[s["stop_id"]] = s["stop_name"]
    return Feed(dict(where), headway, {s: len(r) for s, r in serving.items()}, coords, names)


def targets(feed: Feed, max_headway: float = MAX_HEADWAY_MIN) -> set:
    """The line directions worth measuring."""
    return {p for p in feed.where if feed.headway.get(p, math.inf) <= max_headway}


def pick_stops(feed: Feed, n: int | None = None, max_headway: float = MAX_HEADWAY_MIN) -> list[Pick]:
    """Greedy set cover over the target line directions, at most `n` stops (all that are needed if None).
    Ties on new line directions go to the stop farthest from those already picked, so the sample spreads out."""
    todo = targets(feed, max_headway)
    at_stop: dict = defaultdict(set)
    for pair in todo:
        for s in feed.where[pair]:
            if s in feed.coords:
                at_stop[s].add(pair)
    far = {s: SPREAD_CAP_M for s in at_stop}  # distance to the nearest pick, capped
    picks, covered, lines = [], set(), set()
    while at_stop and (n is None or len(picks) < n):
        gains = {s: len(pairs - covered) for s, pairs in at_stop.items()}
        best = max(gains.values())
        if best == 0:
            break
        s = max((s for s, g in gains.items() if g == best), key=lambda s: (far[s], feed.served.get(s, 0), s))
        new = at_stop.pop(s) - covered
        covered |= new
        lines |= {r for r, _ in new}
        picks.append(Pick(s, feed.names.get(s, ""), len(new), len(covered), len(lines), feed.served.get(s, 0)))
        for t in at_stop:
            far[t] = min(far[t], _metres(feed.coords[s], feed.coords[t]))
    return picks


def busiest(feed: Feed, n: int) -> list[str]:
    """The old pick: the n stops served by the most routes."""
    return sorted(feed.served, key=lambda s: (-feed.served[s], s))[:n]


def measured(feed: Feed, stops, max_headway: float = MAX_HEADWAY_MIN) -> tuple[int, int]:
    """(line directions, lines) among the targets that polling these stops measures."""
    chosen = set(stops)
    pairs = {p for p in targets(feed, max_headway) if feed.where[p] & chosen}
    return len(pairs), len({r for r, _ in pairs})


def stops_for_budget(per_day: float, every_min: float) -> int:
    """Stops that fit a daily request budget when each is polled once every `every_min` minutes."""
    return int(per_day * every_min / (DAY_S / 60))


def request_load(n_stops: int, every_min: float) -> dict:
    """Requests the sample makes, as planned (one per stop per interval)."""
    per_min = n_stops / every_min
    return {"per_min": per_min, "per_day": per_min * DAY_S / 60}


def cycle_s(n_stops: int, interval_s: float) -> float:
    """How long one round actually takes with EmtLogger's pacing: it sleeps 0.9 x its slot after every request,
    on top of the request itself, so a long list stretches the round past EMT_INTERVAL."""
    return max(interval_s, 0.9 * interval_s + n_stops * REQUEST_S)
