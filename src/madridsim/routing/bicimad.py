"""BiciMAD bike legs for the planner (off unless the request asks: Prefs.bicimad, "Include BiciMAD").

Three kinds of option, each added to the plan's candidates and then simulated and ranked like any other:
- bike only: walk to a station with a bike, ride, dock at a station near the destination, walk;
- bike first: the same to a station near a Metro / Cercanías / Metro Ligero station, then the train (RAPTOR runs
  with the bike-reached stations as its start: `sources` built here instead of the walk's);
- bike last: train to a station near a bike station, then bike to near the destination (RAPTOR's `egress` built
  here). Bike between two rides is not offered.

Timing. Cycling at SPEED_KMH along the OSM street graph the walks use (routing/walk.py), on carriageways and
pedestrian streets; footways and paths cost PATH_FACTOR (often you may not ride them and push the bike), major
roads MAJOR_FACTOR, road tunnels, trunk roads and slip roads are never used. The graph has no one-way streets (it
is a pedestrian graph) and no traffic lights, so ride times are stretched by DETOUR. UNLOCK_S to take a bike, DOCK_S
to return it. In the simulation a bike leg is a transfer leg (kind "bike"): its time varies like an in-station
time (montecarlo.simulate), not with walking speed.

Availability. A leave-now plan (planner.wants_live) uses the live counts: the logger's bike_latest when it is at
most LIVE_MAX_AGE_S old, else the GBFS feed itself (cached FETCH_TTL_S, so plans don't hammer it). A station with no
bike (start) or no free dock (end), or not renting / returning, is skipped; LOW_COUNT or fewer is a warning on the
option. A plan for later can't know availability: every station in service is used, and the note says so.

Legs (types the planner and the clients already know, so older clients still show something sensible):
  walk                 Start -> the bike station (bike_station: its id), or the bike station -> Destination / a stop
  transfer, kind bike  station -> station: seconds (unlock + ride + dock), bike_metres, ride_s, unlock_s, dock_s,
                       path, bikes / docks (live counts, or None), availability ("live" / "unknown")
The option carries bike: {availability, at, stations} and warnings for low counts; `notes(itineraries)` is the
plan's assumption line.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from functools import lru_cache

import httpx
import numpy as np

from madridsim import config
from madridsim.i18n import tr
from madridsim.logger import bicimad as feed
from madridsim.routing import prefs as preferences
from madridsim.routing import transfers, walk
from madridsim.routing.raptor import raptor, reconstruct

log = logging.getLogger("madridsim.bicimad")

SPEED_KMH = 14.5
SPEED_MS = SPEED_KMH / 3.6
DETOUR = 1.10  # one-way streets and traffic lights the pedestrian graph doesn't have
PATH_FACTOR = 1.3
MAJOR_FACTOR = 1.15
UNLOCK_S = 60
DOCK_S = 60
DOCK_WALK_M = 500  # walk from the start to a bike station, or from one to the destination
STOP_WALK_M = 350  # walk between a bike station and a train station's entrance
MAX_END_STATIONS = 4  # bike stations tried at each end (the nearest with a bike / a free dock)
MAX_BIKE_M = 8000  # bike only: longest ride (effective metres)
FEEDER_BIKE_M = 4500  # bike first / last: longest ride to or from the train
MIN_FEEDER_M = 700  # a feeder ride shorter than this is not worth unlocking a bike for
MIN_SAVING_S = 120  # a bike-reached train station must be this much sooner than walking there
LOW_COUNT = 2
LIVE_MAX_AGE_S = 600
FETCH_TTL_S = 60
STATIONS_TTL_S = 3600
RAIL_MODES = ("metro", "cercanias", "metro_ligero")
CELL = 0.01  # station grid (~850 m x 1.1 km)
CACHE_FILE = config.DATA_DIR / "bicimad" / "stations.json"


@dataclass(frozen=True)
class Station:
    id: str
    name: str
    lat: float
    lon: float
    capacity: int | None = None


@dataclass(frozen=True)
class Count:
    bikes: int
    docks: int
    can_rent: bool = True
    can_return: bool = True


@dataclass
class Availability:
    counts: dict[str, Count]
    at: float  # when it was read
    source: str  # "logger" | "gbfs"


# ---------- stations and live counts ----------

_lock = threading.Lock()
_stations: dict = {"at": 0.0, "value": None}
_live: dict = {"at": 0.0, "value": None}


def _db():
    if not config.DB_PATH.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        return None


def _get_json(url: str) -> dict:
    with httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=15) as client:
        r = client.get(url)
        r.raise_for_status()
        return r.json()


def _load_stations() -> list[Station]:
    """The logger's bike_stations, else the feed's station_information (kept in data/bicimad/ for a day)."""
    conn = _db()
    if conn:
        try:
            rows = conn.execute("SELECT station_id, name, lat, lon, capacity FROM bike_stations").fetchall()
            if rows:
                return [Station(str(r[0]), r[1], r[2], r[3], r[4]) for r in rows]
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    try:
        if CACHE_FILE.exists() and time.time() - CACHE_FILE.stat().st_mtime < 86400:
            return [Station(**s) for s in json.loads(CACHE_FILE.read_text())]
    except (OSError, ValueError, TypeError):
        pass
    try:
        rows = feed.info_rows(_get_json(feed.INFO_URL), time.time())
    except Exception as exc:  # noqa: BLE001
        log.warning("BiciMAD station list unavailable: %r", exc)
        if CACHE_FILE.exists():  # an old copy beats none
            return [Station(**s) for s in json.loads(CACHE_FILE.read_text())]
        return []
    out = [Station(r[0], r[1], r[3], r[4], r[5]) for r in rows]
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps([s.__dict__ for s in out]))
    except OSError:
        pass
    return out


def stations() -> list[Station]:
    with _lock:
        if _stations["value"] is None or time.time() - _stations["at"] > STATIONS_TTL_S:
            got = _load_stations()
            if got or _stations["value"] is None:
                _stations.update(at=time.time(), value=got)
        return _stations["value"]


def availability(now: float | None = None) -> Availability | None:
    """Live counts: the logger's when fresh, else the feed's (cached a minute). None when neither answers."""
    now = now or time.time()
    conn = _db()
    if conn:
        try:
            rows = conn.execute("SELECT station_id, bikes, docks, can_rent, can_return, status, polled_at FROM bike_latest"
                                " WHERE polled_at >= ?", (now - LIVE_MAX_AGE_S,)).fetchall()
            if rows:
                return Availability({str(r[0]): Count(r[1] or 0, r[2] or 0, bool(r[3]) and r[5] != "NOT_IN_SERVICE",
                                                      bool(r[4]) and r[5] != "NOT_IN_SERVICE") for r in rows},
                                    max(r[6] for r in rows), "logger")
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    with _lock:
        if _live["value"] is not None and time.time() - _live["at"] < FETCH_TTL_S:
            return _live["value"]
        try:
            rows = feed.status_rows(_get_json(feed.STATUS_URL))
        except Exception as exc:  # noqa: BLE001
            log.warning("BiciMAD live counts unavailable: %r", exc)
            return None
        value = Availability({sid: Count(r[0], r[1], bool(r[4]) and r[6] != "NOT_IN_SERVICE",
                                         bool(r[5]) and r[6] != "NOT_IN_SERVICE") for sid, r in rows.items()},
                             time.time(), "gbfs")
        _live.update(at=time.time(), value=value)
        return value


def _grid(sts: list[Station]) -> dict[tuple[int, int], list[Station]]:
    g: dict = {}
    for s in sts:
        g.setdefault((int(s.lat / CELL), int(s.lon / CELL)), []).append(s)
    return g


def _near(grid, lat: float, lon: float, metres: float) -> list[tuple[float, Station]]:
    """Stations within `metres` crow-fly of a point, nearest first, with their distance."""
    r = int(metres / (CELL * 85_000)) + 1
    ci, cj = int(lat / CELL), int(lon / CELL)
    out = []
    for i in range(ci - r, ci + r + 1):
        for j in range(cj - r, cj + r + 1):
            for s in grid.get((i, j), ()):
                d = _crow(lat, lon, s.lat, s.lon)
                if d <= metres:
                    out.append((d, s))
    out.sort(key=lambda x: x[0])
    return out


def _crow(a_lat, a_lon, b_lat, b_lon) -> float:
    return math.hypot((a_lat - b_lat) * 111_320, (a_lon - b_lon) * 111_320 * math.cos(math.radians(a_lat)))


# ---------- cycling on the street graph ----------

@lru_cache(maxsize=1)
def _bike_cost() -> np.ndarray | None:
    """Per street of the walk graph: the cost of cycling it, in effective metres (inf: never)."""
    g = walk.graph()
    if g is None:
        return None
    factor = np.array([PATH_FACTOR, 1.0, 1.0, math.inf, 1.0])[g.kind]  # PATH, ROAD, ROAD_BESIDE_PATH, NO_WALK, ROAD_BETWEEN_PATHS
    factor = np.where((g.flags & walk.MAJOR) > 0, np.maximum(factor, MAJOR_FACTOR), factor)
    return g.lengths * factor


_snaps: dict[str, object] = {}


def _snap(st: Station):
    s = _snaps.get(st.id)
    if s is None:
        g = walk.graph()
        s = _snaps[st.id] = (g.snap(st.lat, st.lon) if g else None) or False
    return s or None


class Tree:
    """Cheapest cycling from one bike station to every street junction within `max_m` (effective metres)."""

    def __init__(self, st: Station, max_m: float):
        self.g, self.cost, self.src = walk.graph(), _bike_cost(), _snap(st)
        self.dist, self.prev = {}, {}
        if self.g is None or self.cost is None or self.src is None:
            return
        k = self.src.k
        f = float(self.cost[k] / self.g.lengths[k]) if self.g.lengths[k] > 0 else 1.0
        if not math.isfinite(f):
            f = PATH_FACTOR  # the station sits by a street bikes don't take: push it to the next junction
        L = float(self.g.lengths[k])
        heads = {int(self.g.src[k]): self.src.along * f, int(self.g.indices[k]): (L - self.src.along) * f}
        self.dist, self.prev = self.g.shortest(heads, cutoff=max_m, cost=self.cost)

    def _factor(self, k: int) -> float:
        f = float(self.cost[k] / self.g.lengths[k]) if self.g.lengths[k] > 0 else 1.0
        return f if math.isfinite(f) else PATH_FACTOR

    def to(self, st: Station) -> float | None:
        """Effective metres to station st, or None (out of range / off the graph)."""
        if not self.dist:
            return None
        dst = _snap(st)
        if dst is None:
            return None
        g, fb = self.g, self._factor(dst.k)
        ub, vb, L = int(g.src[dst.k]), int(g.indices[dst.k]), float(g.lengths[dst.k])
        opts = []
        if ub in self.dist:
            opts.append(self.dist[ub] + dst.along * fb)
        if vb in self.dist:
            opts.append(self.dist[vb] + (L - dst.along) * fb)
        if dst.k == self.src.k:
            opts.append(abs(self.src.along - dst.along) * fb)
        return min(opts) + self.src.perp + dst.perp if opts else None

    def path(self, a: Station, b: Station) -> tuple[float, list[tuple[float, float]]]:
        """(street metres, shape) of the ride to b."""
        dst = _snap(b)
        w = self.g.walk(self.src, dst, self.dist, self.prev, factor=self._factor(dst.k)) if dst is not None else None
        if w is None:
            return _crow(a.lat, a.lon, b.lat, b.lon) * transfers.STREET_DETOUR, [(a.lat, a.lon), (b.lat, b.lon)]
        metres, shape = w
        return (self.src.perp + metres + dst.perp,
                [(a.lat, a.lon)] + [(round(p[0], 6), round(p[1], 6)) for p in shape] + [(b.lat, b.lon)])


def ride_seconds(effective_m: float) -> float:
    return effective_m * DETOUR / SPEED_MS


_trees: dict = {}


def _tree(st: Station, max_m: float) -> Tree:
    """A cached Tree (the stations don't move): at most a few hundred kept."""
    key = (st.id, max_m)
    t = _trees.get(key)
    if t is None:
        if len(_trees) > 300:
            _trees.clear()
        t = _trees[key] = Tree(st, max_m)
    return t


# ---------- bike stations next to train stations ----------

_dock_stops_cache: dict = {}
_rail_grids: dict = {}


def _rail_grid(model):
    key = ("rail", model.service_date)
    hit = _rail_grids.get(key)
    if hit is None:
        if len(_rail_grids) > 4:
            _rail_grids.clear()
        g: dict = {}
        for s in model.stops.values():
            if s.mode in RAIL_MODES:
                for a_lat, a_lon, _ in (s.access or [(s.lat, s.lon, transfers.STOP_LABEL)]):
                    g.setdefault((int(a_lat / CELL), int(a_lon / CELL)), set()).add(s.id)
        hit = _rail_grids[key] = g
    return hit


def _rail_near(model, lat, lon, metres) -> list[str]:
    g = _rail_grid(model)
    ci, cj = int(lat / CELL), int(lon / CELL)
    ids = set()
    for i in (ci - 1, ci, ci + 1):
        for j in (cj - 1, cj, cj + 1):
            ids |= g.get((i, j), set())
    return [sid for sid in ids if any(_crow(lat, lon, a, b) <= metres for a, b, _ in
                                      (model.stops[sid].access or [(model.stops[sid].lat, model.stops[sid].lon, "")]))]


def dock_stops(model, st: Station, reverse: bool = False) -> dict[str, list]:
    """Walks between a bike station and the train stops near it (planner._walk_options' form, at the request's
    walking speed): stop -> [(seconds, metres, path, via, on_network, access index, walk seconds)], fastest first.
    reverse: from the stop to the bike station."""
    from madridsim.routing import planner

    key = (id(model), st.id, reverse)  # per model view: walking speed and avoided modes change the walks
    hit = _dock_stops_cache.get(key)
    if hit is not None and hit[0] is model:
        return hit[1]
    ids = _rail_near(model, st.lat, st.lon, STOP_WALK_M)
    walks = dict(planner._walk_options(model, st.lat, st.lon, reverse=reverse, stop_ids=ids, max_m=STOP_WALK_M)) if ids else {}
    if len(_dock_stops_cache) > 20_000:
        _dock_stops_cache.clear()
    _dock_stops_cache[key] = (model, walks)
    return walks


# ---------- the options ----------

@dataclass
class End:
    """Walking between the trip's start (or destination) and one bike station."""
    station: Station
    seconds: float
    metres: float
    path: list
    count: Count | None


def _ends(lat, lon, grid, avail: Availability | None, model, reverse: bool) -> list[End]:
    """The nearest bike stations within DOCK_WALK_M walk with a bike (start) or a free dock (reverse: end)."""
    cands = [s for _, s in _near(grid, lat, lon, DOCK_WALK_M)]
    if avail is not None:
        def usable(s):
            c = avail.counts.get(s.id)
            return c is not None and (c.can_return and c.docks > 0 if reverse else c.can_rent and c.bikes > 0)
        cands = [s for s in cands if usable(s)]
    cands = cands[:MAX_END_STATIONS * 2]
    walks = walk.walks_from(lat, lon, [(s.id, s.lat, s.lon) for s in cands], DOCK_WALK_M, reverse=reverse)
    by_id = {s.id: s for s in cands}
    out = []
    for sid, (metres, path, _) in walks.items():
        out.append(End(by_id[sid], metres / transfers.WALK_SPEED_MS * preferences.walk_factor(model), metres, path,
                       avail.counts.get(sid) if avail else None))
    out.sort(key=lambda e: e.seconds)
    return out[:MAX_END_STATIONS]


def _ok(avail: Availability | None, st: Station, take: bool) -> bool:
    """Can you take a bike (take) / return one at st, as far as the live counts say?"""
    if avail is None:
        return True
    c = avail.counts.get(st.id)
    if c is None:
        return False
    return c.can_rent and c.bikes > 0 if take else c.can_return and c.docks > 0


def _count(avail, st) -> Count | None:
    return avail.counts.get(st.id) if avail else None


def options(model, o_lat, o_lon, d_lat, d_lon, midnight, t0, depart_ts, *, access, egress_opts, waits=None,
            later=None, feeds=None, arrive_by=None, use_live=None, avail: Availability | None | bool = True) -> list[dict]:
    """Bike options for one plan (unfinished itineraries, as planner._itinerary's: the planner simulates and ranks
    them). access / egress_opts: the plan's own walks to and from stops (bike first / last options must beat them).
    avail: True reads the live counts when the plan leaves now (planner.wants_live); an Availability or None
    (unknown) to use instead."""
    from madridsim.routing import planner

    sts = stations()
    if not sts or walk.graph() is None:
        return []
    live_plan = planner.wants_live(depart_ts, time.time(), arrive_by, use_live)
    if avail is True:
        avail = availability() if live_plan else None
    elif avail is False:
        avail = None
    grid = _grid(sts)
    starts = _ends(o_lat, o_lon, grid, avail, model, reverse=False)
    finishes = _ends(d_lat, d_lon, grid, avail, model, reverse=True)
    ctx = dict(model=model, midnight=midnight, t0=t0, avail=avail, live_plan=live_plan)
    out = []
    try:
        out += _bike_only(starts, finishes, **ctx)
        out += _bike_first(starts, grid, egress_opts, access, waits, later, feeds, **ctx)
        out += _bike_last(finishes, grid, access, egress_opts, waits, later, feeds, **ctx)
    except Exception:  # noqa: BLE001 - a bike option must never break the plan
        log.exception("BiciMAD options failed")
    return out


def _walk_leg(frm, to, end: End, midnight, start, **extra):
    from madridsim.routing import planner

    return planner._walk_leg(frm, to, end.metres, end.seconds, end.path, midnight, start, bike_station=end.station.id, **extra)


def _bike_leg(a: Station, b: Station, tree: Tree, midnight, start, avail) -> dict:
    """The ride a -> b; `tree` is rooted at a, or at b (streets are undirected: the ride is that one backwards)."""
    from madridsim.routing import planner

    if tree.src is _snap(a) or tree.src is None:
        metres, path = tree.path(a, b)
        eff = tree.to(b) or metres
    else:
        metres, path = tree.path(b, a)
        path = path[::-1]
        eff = tree.to(a) or metres
    ride = ride_seconds(eff)
    total = UNLOCK_S + ride + DOCK_S
    ca, cb = _count(avail, a), _count(avail, b)
    return {"type": "transfer", "kind": "bike", "mode": "bicimad", "from": a.name, "to": b.name,
            "from_station": a.id, "to_station": b.id, "metres": 0, "bike_metres": round(metres),
            "seconds": round(total), "ride_s": round(ride), "unlock_s": UNLOCK_S, "dock_s": DOCK_S,
            "depart": planner._ts(midnight, start), "arrive": planner._ts(midnight, start + total), "path": path,
            "bikes": ca.bikes if ca else None, "docks": cb.docks if cb else None,
            "availability": "live" if avail is not None else "unknown", "source": "bicimad"}


def _warnings(legs: list[dict]) -> list[str]:
    out = []
    for l in legs:
        if l.get("kind") != "bike":
            continue
        if l.get("bikes") is not None and l["bikes"] <= LOW_COUNT:
            out.append(tr(f"Only {l['bikes']} bike{'s' if l['bikes'] != 1 else ''} at BiciMAD {l['from']} right now",
                          f"Solo {l['bikes']} bici{'s' if l['bikes'] != 1 else ''} en BiciMAD {l['from']} ahora mismo"))
        if l.get("docks") is not None and l["docks"] <= LOW_COUNT:
            out.append(tr(f"Only {l['docks']} free dock{'s' if l['docks'] != 1 else ''} at BiciMAD {l['to']} right now",
                          f"Solo {l['docks']} anclaje{'s' if l['docks'] != 1 else ''} libre{'s' if l['docks'] != 1 else ''} "
                          f"en BiciMAD {l['to']} ahora mismo"))
    return out


def _finish_option(legs: list[dict], summary: str, avail, live_plan) -> dict:
    bikes = [l for l in legs if l.get("kind") == "bike"]
    it = {"legs": legs, "summary": summary,
          "bike": {"availability": "live" if avail is not None else ("unavailable" if live_plan else "unknown"),
                   "at": avail.at if avail is not None else None, "source": avail.source if avail is not None else None,
                   "stations": [s for l in bikes for s in (l["from_station"], l["to_station"])]}}
    warn = _warnings(legs)
    if live_plan and avail is None:
        warn.append(tr("Live BiciMAD availability isn't available right now: check the app before you go",
                       "No hay datos en directo de BiciMAD ahora mismo: consulta la app antes de salir"))
    if warn:
        it["warnings"] = warn
    return it


def _bike_only(starts, finishes, *, model, midnight, t0, avail, live_plan) -> list[dict]:
    best = None
    for a in starts:
        tree = _tree(a.station, MAX_BIKE_M)
        for c in finishes:
            if c.station.id == a.station.id:
                continue
            eff = tree.to(c.station)
            if eff is None:
                continue
            total = a.seconds + UNLOCK_S + ride_seconds(eff) + DOCK_S + c.seconds
            if best is None or total < best[0]:
                best = (total, a, c, tree)
    if best is None:
        return []
    _, a, c, tree = best
    legs = [_walk_leg("Start", a.station.name, a, midnight, t0)]
    clock = t0 + a.seconds
    legs.append(_bike_leg(a.station, c.station, tree, midnight, clock, avail))
    clock += legs[-1]["seconds"]
    legs.append(_walk_leg(c.station.name, "Destination", c, midnight, clock))
    return [_finish_option(legs, "BiciMAD", avail, live_plan)]


def _journeys(model, sources, egress, waits):
    """RAPTOR's fastest journey for each number of rides (as planner._candidates' first search)."""
    from madridsim.routing import planner

    labels, by_round, ends = raptor(model, sources, egress, live=waits)
    best, out, seen = math.inf, [], set()
    for k, (arr, end) in enumerate(zip(by_round, ends), start=1):
        if end is None or arr >= best:
            continue
        best = arr
        stop, last = end
        chain = reconstruct(model, labels, k, stop, last)
        rides = tuple((lab.route, lab.board_pos, lab.alight_pos) for _, lab in chain if lab.kind == "ride")
        if not rides or rides in seen or planner._same_line_twice(model, [r for r, _, _ in rides]):
            continue
        seen.add(rides)
        out.append((chain, stop))
    return out


def _bike_first(starts, grid, egress_opts, walk_access, waits, later, feeds, *, model, midnight, t0, avail,
                live_plan) -> list[dict]:
    """Bike to a bike station near a train station, then the train. RAPTOR starts only from the train stops the
    bike reaches MIN_SAVING_S sooner than walking."""
    from madridsim.routing import planner

    if not egress_opts:
        return []
    egress_s = planner._egress(model, egress_opts)
    via: dict[str, tuple] = {}  # stop -> (time at the platform, start end, bike station, way in, tree)
    for a in starts:
        tree = _tree(a.station, FEEDER_BIKE_M)
        for d, b in _near(grid, a.station.lat, a.station.lon, FEEDER_BIKE_M / 1.05):
            if b.id == a.station.id or d < MIN_FEEDER_M or not _ok(avail, b, take=False):
                continue
            stops = dock_stops(model, b)
            if not stops:
                continue
            eff = tree.to(b)
            if eff is None:
                continue
            docked = t0 + a.seconds + UNLOCK_S + ride_seconds(eff) + DOCK_S
            for sid, opts in stops.items():
                way = planner._way_in(model, sid, opts, docked)
                if way is None:
                    continue
                at = docked + way[0]
                if sid in via and via[sid][0] <= at:
                    continue
                walked = walk_access.get(sid)
                if walked is not None and t0 + walked[0] - MIN_SAVING_S <= at:
                    continue
                via[sid] = (at, a, b, way, tree, docked)
    if not via:
        return []
    out = []
    for chain, stop in _journeys(model, {s: v[0] for s, v in via.items()}, egress_s, waits):
        way_out = planner._way_out(model, stop, egress_opts[stop], chain[-1][1].time)
        if way_out is None:
            continue
        first = chain[0][0]
        _, a, b, way, tree, docked = via[first]
        it = planner._itinerary(model, chain, {first: way}, way_out, midnight, docked, waits, later, feeds)
        it["legs"][0]["from"] = b.name
        it["legs"][0]["bike_station"] = b.id
        legs = [_walk_leg("Start", a.station.name, a, midnight, t0),
                _bike_leg(a.station, b, tree, midnight, t0 + a.seconds, avail)] + it["legs"]
        out.append(_finish_option(legs, "BiciMAD → " + it["summary"], avail, live_plan))
    return out


def _bike_last(finishes, grid, walk_access, egress_opts, waits, later, feeds, *, model, midnight, t0, avail,
               live_plan) -> list[dict]:
    """The train to a stop near a bike station, then the bike to near the destination. RAPTOR's egress is only the
    bike's, at stops where it beats walking by MIN_SAVING_S."""
    from madridsim.routing import planner

    sources = {s: t0 + v[0] for s, v in walk_access.items()}
    if not sources:
        return []
    combos: dict[str, list] = {}  # stop -> [(static seconds, opts, bike station, end, tree, bike seconds)]
    for c in finishes:
        tree = _tree(c.station, FEEDER_BIKE_M)  # undirected streets: the ride b -> c costs what c -> b does
        for d, b in _near(grid, c.station.lat, c.station.lon, FEEDER_BIKE_M / 1.05):
            if b.id == c.station.id or d < MIN_FEEDER_M or not _ok(avail, b, take=True):
                continue
            stops = dock_stops(model, b, reverse=True)
            if not stops:
                continue
            eff = tree.to(b)
            if eff is None:
                continue
            bike = UNLOCK_S + ride_seconds(eff) + DOCK_S
            for sid, opts in stops.items():
                static = opts[0][0] + bike + c.seconds
                walked = (egress_opts or {}).get(sid)
                if walked and walked[0][0] - MIN_SAVING_S <= static:
                    continue  # walking from this stop is about as quick
                combos.setdefault(sid, []).append((static, opts, b, c, tree, bike))
    egress = {}
    for sid, lst in combos.items():
        lst.sort(key=lambda x: x[0])
        del lst[3:]

        def fn(t, sid=sid, lst=lst):
            for _, opts, b, c, tree, bike in lst:
                w = planner._way_out(model, sid, opts, t)
                if w is not None:
                    return w[0] + bike + c.seconds
            return None
        egress[sid] = fn
    if not egress:
        return []
    out = []
    for chain, stop in _journeys(model, sources, egress, waits):
        t_off = chain[-1][1].time
        pick = None
        for _, opts, b, c, tree, bike in combos[stop]:
            w = planner._way_out(model, stop, opts, t_off)
            if w is not None:
                pick = (w, b, c, tree, bike)
                break
        if pick is None:
            continue
        w, b, c, tree, bike = pick
        it = planner._itinerary(model, chain, walk_access, w, midnight, t0, waits, later, feeds)
        it["legs"][-1]["to"] = b.name
        it["legs"][-1]["bike_station"] = b.id
        clock = t_off + w[0]
        bike_leg = _bike_leg(b, c.station, tree, midnight, clock, avail)  # tree: rooted at c
        legs = it["legs"] + [bike_leg, _walk_leg(c.station.name, "Destination", c, midnight, clock + bike_leg["seconds"])]
        out.append(_finish_option(legs, it["summary"] + " → BiciMAD", avail, live_plan))
    return out


def notes(itineraries: list[dict]) -> list[str]:
    """The plan's assumption line when any option bikes."""
    bikes = [it["bike"] for it in itineraries if it.get("bike")]
    if not bikes:
        return []
    live = any(b["availability"] == "live" for b in bikes)
    how = (tr("live bike and dock counts (stations with none are skipped)", "bicis y anclajes libres en directo (se omiten "
              "las estaciones sin ninguno)") if live else
           tr("bike and dock availability is only known for leave-now plans: check the BiciMAD app",
              "la disponibilidad de bicis y anclajes solo se conoce al salir ahora: consulta la app de BiciMAD"))
    return [tr(f"BiciMAD: cycling at {SPEED_KMH:g} km/h on streets (+{round((DETOUR - 1) * 100)}% for one-way streets and "
               f"lights), 1 min to unlock and 1 min to dock; {how}. The price shown includes the bike at BiciMAD's pay-per-use fare",
               f"BiciMAD: en bici a {str(SPEED_KMH).replace('.', ',')} km/h por la calle (+{round((DETOUR - 1) * 100)}% por "
               f"calles de sentido único y semáforos), 1 min para desanclar y 1 min para anclar; {how}. El precio mostrado "
               "incluye la bici con la tarifa de pago por uso de BiciMAD")]
