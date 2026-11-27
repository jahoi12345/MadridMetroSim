"""Transit model for one service day: stops, routes and walking transfers between stops.

Two kinds of route:
- FreqRoute: "a vehicle every N minutes" with fixed stop-to-stop offsets per time band. Metro (built
  from the calibrated CRTM routes and the GTFS headway bands) and EMT buses (GTFS frequencies.txt).
  The planner assumes the expected wait, headway / 2; the Monte Carlo model samples it.
- TripRoute: explicit timetabled trips. Metro Ligero and Cercanías.

Times are seconds since midnight of the service day (they run past 24h for after-midnight service).
"""

import csv
import heapq
import json
import math
import os
import pickle
import threading
import time
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from madridsim import config
from madridsim.gtfs.bus_lines import simplify
from madridsim.gtfs.network import EXIT_MAX_DISTANCE_M, METRO_CLOSE_S, load_exits, load_network, station_key, station_links
from madridsim.gtfs.network import _day_type as gtfs_day_type
from madridsim.routing import transfers
from madridsim.trains import LOOP_DIRECTION_LABELS, load_routes, station_points

MODEL_VERSION = 11
CACHE_DIR = config.DATA_DIR / "router"

# Line 3 is missing from the (expired) Metro GTFS, so its headways are assumed: similar to Lines 2/5.
ASSUMED_HEADWAYS = {
    "weekday": [(6 * 3600, 7 * 3600, 450), (7 * 3600, 10 * 3600, 240), (10 * 3600, 17 * 3600, 360),
                (17 * 3600, 21 * 3600, 270), (21 * 3600, 23 * 3600, 450), (23 * 3600, 25.5 * 3600, 720)],
}


@dataclass
class Stop:
    id: str
    name: str
    lat: float
    lon: float
    mode: str
    line: str | None = None
    station_key: str | None = None
    access: list[tuple[float, float, str]] = field(default_factory=list)  # (lat, lon, label): exits or the stop
    # Per access point: (open, close) in seconds of the service day, or None (always open). See exit_hours.
    hours: list[tuple[int, int] | None] = field(default_factory=list)
    # Metro: the CRTM section ("7b") whose platform this stop is, at a station where trains change and the exit
    # table times that platform on its own (model._metro); None: the line's platform.
    section: str | None = None

    def open_at(self, i: int, t: float, leaving: bool = False) -> bool:
        """Is access point i open at time t (seconds of the service day), to come in or (leaving) to get out?"""
        return hours_open(self.hours[i] if i < len(self.hours) else None, t, leaving)


def hours_open(h: tuple[int, int] | None, t: float, leaving: bool = False) -> bool:
    """Opening hours h (None: always open) at time t. An exit closing with the Metro (METRO_CLOSE_S) still
    lets the last trains' passengers out."""
    if h is None:
        return True
    if leaving and h[1] >= METRO_CLOSE_S:
        return t >= h[0]
    return h[0] <= t < h[1]


@dataclass
class TransferWalk:
    """Walking on streets from one stop to another between two rides, through one of several (exit of the
    first stop, entrance of the second) pairs. options, fastest first: (seconds, metres, exit index,
    entrance index, seconds until you reach the exit, seconds until you reach the entrance, exit hours,
    entrance hours). seconds covers platform -> exit, the street walk, and entrance -> platform."""

    options: list[tuple]

    def best(self, t: float) -> tuple | None:
        """The fastest option whose exit and entrance are open when you reach them, starting at t."""
        for o in self.options:
            if hours_open(o[6], t + o[4], leaving=True) and hours_open(o[7], t + o[5]):
                return o
        return None


@dataclass
class FreqBand:
    start: float  # departure window at the route's first stop
    end: float
    headway: float
    offsets: list[float]  # seconds from the first stop, per stop position


@dataclass
class FreqRoute:
    id: str
    mode: str
    line: str
    color: str
    text_color: str
    headsign: str
    stops: list[str]
    bands: list[FreqBand]
    shapes: list[list[tuple[float, float]]] | None = None  # per hop (stop i-1 -> i), optional
    kind: str = "freq"
    # Metro only. topo: the trains.py route this one runs along, topo_start: the index there of its first stop
    # (lines 7, 9 and 10 are one route per section there, see _metro). direction: what the platform signs and
    # displays call this direction, where that isn't the headsign. circular: "clockwise" / "anticlockwise" on
    # Lines 6 and 12.
    topo: str | None = None
    topo_start: int = 0
    direction: str | None = None
    circular: str | None = None

    def band_for(self, t0: float) -> FreqBand | None:
        """Band in service for a vehicle leaving the first stop at t0 (the first band if t0 is earlier)."""
        for b in self.bands:
            if t0 < b.end:
                return b
        return None


@dataclass
class TripRoute:
    id: str
    mode: str
    line: str
    color: str
    text_color: str
    headsign: str
    stops: list[str]
    trips: list[tuple[str, list[float], list[float]]]  # (trip_id, arrivals, departures), by first departure
    shapes: list[list[tuple[float, float]]] | None = None
    kind: str = "trip"
    _dep_index: list[list[tuple[float, int]]] | None = None

    def earliest_trip(self, pos: int, t: float) -> int | None:
        """Index of the trip leaving stop position `pos` soonest at or after t."""
        if self._dep_index is None:
            self._dep_index = [sorted((tr[2][i], k) for k, tr in enumerate(self.trips)) for i in range(len(self.stops))]
        idx = self._dep_index[pos]
        j = bisect_left(idx, (t, -1))
        return idx[j][1] if j < len(idx) else None


@dataclass
class Model:
    service_date: str
    day_type: str
    stops: dict[str, Stop]
    routes: list
    routes_by_stop: dict[str, list[tuple[int, int]]]
    # stop -> [(other stop, seconds, kind, metres)]; for kind "walk" seconds is a TransferWalk (its time depends
    # on which exits are open) and metres its fastest option's
    footpaths: dict[str, list[tuple[str, float | TransferWalk, str, float]]]
    assumptions: list[str]


# ---------- GTFS helpers ----------

def _rows(path: Path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def _secs(hms: str) -> float:
    h, m, s = hms.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def active_services(feed: Path, day: date) -> set[str]:
    ymd, wd = day.strftime("%Y%m%d"), ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")[day.weekday()]
    active = set()
    if (feed / "calendar.txt").exists():
        for c in _rows(feed / "calendar.txt"):
            if c.get(wd) == "1" and c.get("start_date", "0") <= ymd <= c.get("end_date", "99999999"):
                active.add(c["service_id"])
    if (feed / "calendar_dates.txt").exists():
        for c in _rows(feed / "calendar_dates.txt"):
            if c["date"] == ymd:
                (active.add if c["exception_type"] == "1" else active.discard)(c["service_id"])
    return active


def day_type_of(day: date) -> str:
    if day.isoformat() in config.HOLIDAYS or day.weekday() == 6:
        return "sunday"
    return ("weekday", "weekday", "weekday", "weekday", "friday", "saturday")[day.weekday()]


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot((a[0] - b[0]) * 111_320, (a[1] - b[1]) * 111_320 * math.cos(math.radians(a[0])))


# ---------- ride geometry ----------
# The planner draws a ride from route.shapes (one path per hop), so buses and trains follow their streets and
# tracks instead of cutting stop to stop through parks and blocks. GTFS gives each trip a shape; the work is
# cutting it at the stops: by shape_dist_traveled where stop_times has it (EMT), otherwise by projecting the
# stops onto the shape in order (Metro Ligero). Cercanías uses CRTM's station-to-station track instead.

SHAPE_SNAP_M = 150  # a stop further than this from its cut of the shape isn't on it: that hop is drawn straight
SHAPE_SLACK_M = 20  # a stop goes to the first pass of the shape within this much of its nearest pass


def _length(pts: list[tuple[float, float]]) -> float:
    return sum(_metres(a, b) for a, b in zip(pts, pts[1:]))


def _along(pts: list[tuple[float, float]]) -> list[float]:
    """Metres along a (lat, lon) polyline at each of its points."""
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + _metres(a, b))
    return cum


def _load_shapes(feed: Path, wanted: set[str], feed_dist: bool) -> dict[str, tuple[list, list[float]]]:
    """shape_id -> (points, along-distance of each point) for the wanted shapes. feed_dist: take the
    distances from shapes.txt (they then match stop_times' shape_dist_traveled) rather than measuring them."""
    rows: dict[str, list] = defaultdict(list)
    for r in _rows(feed / "shapes.txt"):
        if r["shape_id"] in wanted:
            rows[r["shape_id"]].append((int(r["shape_pt_sequence"]), float(r["shape_pt_lat"]), float(r["shape_pt_lon"]),
                                        r.get("shape_dist_traveled", "")))
    out = {}
    for sid, rs in rows.items():
        rs.sort()
        pts = [(la, lo) for _, la, lo, _ in rs]
        out[sid] = (pts, [float(d or 0) for *_, d in rs] if feed_dist else _along(pts))
    return out


def slice_shape(pts: list, cum: list[float], d0: float, d1: float) -> list[tuple[float, float]]:
    """The part of polyline pts (cum: along-distance of each point) between along-distances d0 < d1, its two
    ends interpolated."""
    def at(d):
        i = min(max(bisect_right(cum, d), 1), len(cum) - 1)
        span = cum[i] - cum[i - 1]
        f = min(max((d - cum[i - 1]) / span, 0.0), 1.0) if span > 0 else 1.0
        (la0, lo0), (la1, lo1) = pts[i - 1], pts[i]
        return i, (la0 + f * (la1 - la0), lo0 + f * (lo1 - lo0))

    i0, p0 = at(d0)
    i1, p1 = at(d1)
    return [p0] + list(pts[i0:i1]) + [p1]


def project_stops(pts: list, cum: list[float], stop_pts: list[tuple[float, float]]) -> list[float | None]:
    """Along-distance of each stop on polyline pts, in order (None: the stop is off the shape). Each stop goes
    to the first pass of the shape near it at or after the previous stop's, so a shape that loops or runs back
    along itself can't pull a stop onto the wrong pass (or the stops out of order)."""
    k = math.cos(math.radians(pts[0][0]))
    xy = np.array([(lo * 111_320 * k, la * 111_320) for la, lo in pts])
    a, seg = xy[:-1], xy[1:] - xy[:-1]
    seg2 = np.maximum((seg ** 2).sum(1), 1e-9)
    c0, c1 = np.asarray(cum[:-1]), np.asarray(cum[1:])
    span = np.maximum(c1 - c0, 1e-9)
    out, prev = [], 0.0
    for la, lo in stop_pts:
        p = np.array([lo * 111_320 * k, la * 111_320])
        t = np.clip(np.maximum(((p - a) * seg).sum(1) / seg2, (prev - c0) / span), 0, 1)  # not behind prev
        d = np.hypot(*(a + t[:, None] * seg - p).T)
        d[c1 < prev] = np.inf
        i = int(np.argmax(d <= d.min() + SHAPE_SLACK_M))
        while i + 1 < len(d) and d[i + 1] <= d[i]:  # on to the bottom of that pass
            i += 1
        if d[i] > SHAPE_SNAP_M:  # the shape doesn't reach this stop (some cover only part of the line)
            out.append(None)
            continue
        prev = float(c0[i] + t[i] * (c1[i] - c0[i]))
        out.append(prev)
    return out


def hop_shapes(pts: list, cum: list[float], stop_pts: list[tuple[float, float]], along: list[float | None],
               projected: bool = True) -> tuple[list[list], list[int]]:
    """route.shapes from a route's shape cut at each stop's along-distance ([] for the first stop, then one path
    per hop), and the hops drawn straight. A hop runs from cut to cut on the street or track, so consecutive
    hops join there and a ride passes its stops without a jog to each pole (the planner adds the stops at a
    ride's two ends). A hop is drawn straight, stop to stop, when a stop isn't near its cut or, for projected
    along-distances, the cut is implausibly long for the hop (a wrong pass). The feed's own distances are
    trusted: a bus does loop round a block or a terminus."""
    hops, straight = [[]], []
    for i in range(1, len(stop_pts)):
        a, b = stop_pts[i - 1], stop_pts[i]
        d0, d1 = along[i - 1], along[i]
        path = None
        if d0 is not None and d1 is not None and d1 > d0 and not (
                projected and d1 - d0 > 3 * _metres(a, b) and d1 - d0 > 1000):
            cut = slice_shape(pts, cum, d0, d1)
            if _metres(a, cut[0]) <= SHAPE_SNAP_M and _metres(b, cut[-1]) <= SHAPE_SNAP_M:
                path = simplify(cut)
        if path is None:
            path = [a, b]
            straight.append(i)
        hops.append(path)
    return hops, straight


CERCANIAS_MATCH_M = 500  # a GTFS Cercanías stop this close to a CRTM station is that station
TRACK_DETOUR = 1.5  # a hop over several tramos (a train skipping stops) at most this much longer than the chord


def _cercanias_track() -> tuple[dict, dict] | None:
    """Cercanías track from CRTM's tramos layer (data/layers, scripts/build_cercanias_layer.py): one polyline
    per line, direction and station-to-station hop. Renfe's GTFS shapes.txt isn't usable: its C1 shape stops
    7 km short of Atocha, it has straight chords of up to 6 km, and trips point at other lines' shapes.
    Returns (station code -> (lat, lon), line (None: any line) -> station -> {next station: path})."""
    tramos, estaciones = (config.LAYERS_DIR / f"cercanias_{n}.geojson" for n in ("tramos", "estaciones"))
    if not (tramos.exists() and estaciones.exists()):
        return None
    stations = {f["properties"]["CODIGOESTACION"]: tuple(f["geometry"]["coordinates"][1::-1])
                for f in json.loads(estaciones.read_text())["features"] if f.get("geometry")}
    itineraries: dict[tuple, list] = defaultdict(list)
    for f in json.loads(tramos.read_text())["features"]:
        p, g = f["properties"], f.get("geometry")
        if g and g["type"] == "LineString":
            itineraries[(p["NUMEROLINEAUSUARIO"].replace("-", ""), p["CODIGOITINERARIO"])].append(
                (p["NUMEROORDEN"], p["CODIGOESTACION"], [(la, lo) for lo, la, *_ in g["coordinates"]]))
    graph: dict = defaultdict(lambda: defaultdict(dict))
    for (line, _), items in itineraries.items():
        items.sort()
        # A tramo ends at its station; the itinerary's first station has none: the one where its first tramo starts.
        prev = min(stations, key=lambda c: _metres(items[0][2][0], stations[c]))
        for _, code, path in items:
            for g in (line, None):
                graph[g][prev].setdefault(code, path)
                graph[g][code].setdefault(prev, path[::-1])
            prev = code
    return stations, graph


def track_hops(stations: dict, graph: dict, stop_pts: list[tuple[float, float]], line: str) -> tuple[list[list], list[int]]:
    """route.shapes along the track graph (see _cercanias_track), and the hops drawn straight. A hop is the tramo
    between its two stations, the line's own first, else any line's (base C4 runs on C4a/C4b track); a train
    skipping stops takes the shortest chain of tramos, if that isn't much of a detour; otherwise it's straight."""
    def station(p):
        code = min(stations, key=lambda c: _metres(p, stations[c]))
        return code if _metres(p, stations[code]) <= CERCANIAS_MATCH_M else None

    def chain(adj, a, b, limit):  # Dijkstra over tramo lengths
        best, heap = {a: 0.0}, [(0.0, a, [])]
        while heap:
            d, c, paths = heapq.heappop(heap)
            if c == b:
                return _join(paths)
            for n, path in adj.get(c, {}).items():
                nd = d + _length(path)
                if nd <= limit and nd < best.get(n, math.inf):
                    best[n] = nd
                    heapq.heappush(heap, (nd, n, paths + [path]))
        return None

    codes = [station(p) for p in stop_pts]
    hops, straight = [[]], []
    for i in range(1, len(stop_pts)):
        a, b = codes[i - 1], codes[i]
        path = None
        if a and b and a != b:
            limit = TRACK_DETOUR * _metres(stop_pts[i - 1], stop_pts[i])
            path = next((graph[g][a][b] for g in (line, None) if b in graph.get(g, {}).get(a, {})), None) or next(
                (p for g in (line, None) if (p := chain(graph.get(g, {}), a, b, limit))), None)
        if path is None:
            path = [stop_pts[i - 1], stop_pts[i]]
            straight.append(i)
        else:
            path = simplify(path)
        hops.append(path)
    return hops, straight


def _join(paths: list[list]) -> list:
    """Polylines end to end into one, dropping each shared joint."""
    out = list(paths[0])
    for p in paths[1:]:
        out += p[1:]
    return out


# ---------- builders ----------

def _station_exits() -> tuple[dict[str, list], dict[str, list]]:
    """Per station key: its exits as Stop.access entries, and their hours (Stop.hours)."""
    exits: dict[str, list] = defaultdict(list)
    hours: dict[str, list] = defaultdict(list)
    for e in load_exits()[0]:
        exits[e["station_key"]].append((e["lat"], e["lon"], e["name"]))
        hours[e["station_key"]].append(e["hours"])
    return exits, hours


def metro_topology(route) -> tuple[str, int] | None:
    """(trains.py route id, index there of the route's first stop) of a Metro route (FreqRoute.topo), None for
    other modes. Routes built without `topo` (tests) are named after their topology route: "metro:<id>"."""
    if getattr(route, "topo", None):
        return route.topo, route.topo_start
    return (route.id.removeprefix("metro:"), 0) if route.id.startswith("metro:") else None


def _service_bands(by_day: dict, day_type: str) -> list[tuple[float, float, int]]:
    """A day type's GTFS bands (the weekday's if it has none) on the service-day clock: GTFS writes after-midnight
    bands as 00:00-02:00; the service day runs on to 26:00."""
    bands = (by_day or {}).get(day_type) or (by_day or {}).get("weekday") or []
    return [(a + 86400, b + 86400, hw) if a < 4 * 3600 else (a, b, hw) for a, b, hw in bands]


def _metro_pattern_headways() -> dict[tuple[str, str, str], dict[str, list[tuple[int, int, int]]]]:
    """Metro GTFS headway bands per trip pattern: (line, first station key, last station key) -> day type ->
    [(start, end, headway)]. network.scheduled_headways pools a line's patterns, which on Lines 7, 9 and 10
    mixes the trunk's bands with the branch's (Line 9 midday: 5.5 min Paco de Lucía - Puerta de Arganda,
    10.5 min on to Arganda del Rey)."""
    feed = config.GTFS_DIR / "metro"
    if not (feed / "frequencies.txt").exists():
        return {}
    line_of = {r["route_id"]: r["route_short_name"] for r in _rows(feed / "routes.txt")}
    calendar = {c["service_id"]: c for c in _rows(feed / "calendar.txt")}
    trips = {t["trip_id"]: t for t in _rows(feed / "trips.txt") if t["service_id"] in calendar}
    names = {s["stop_id"]: s["stop_name"] for s in _rows(feed / "stops.txt")}
    ends: dict[str, list[tuple[int, str]]] = {}  # trip -> [(sequence, stop) of its first stop, of its last]
    for st in _rows(feed / "stop_times.txt"):
        if st["trip_id"] not in trips:
            continue
        here = (int(st["stop_sequence"]), st["stop_id"])
        e = ends.setdefault(st["trip_id"], [here, here])
        e[0], e[1] = min(e[0], here), max(e[1], here)
    out: dict[tuple, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for f in _rows(feed / "frequencies.txt"):
        t, e = trips.get(f["trip_id"]), ends.get(f["trip_id"])
        if t is None or e is None or e[0][1] not in names or e[1][1] not in names:
            continue
        key = (line_of.get(t["route_id"]), station_key("metro", names[e[0][1]]), station_key("metro", names[e[1][1]]))
        out[key][gtfs_day_type(calendar[t["service_id"]])].add((_secs(f["start_time"]), _secs(f["end_time"]), int(f["headway_secs"])))
    return {k: {d: sorted(v) for d, v in days.items()} for k, days in out.items()}


def _loop_sense(pts: list[tuple[float, float]]) -> str:
    """Which way round a closed run of (lat, lon) points goes, as seen on a north-up map (shoelace area)."""
    area = sum(a[1] * b[0] - b[1] * a[0] for a, b in zip(pts, pts[1:] + pts[:1]))
    return "anticlockwise" if area > 0 else "clockwise"


def _metro(stops: dict, routes: list, day_type: str, assumptions: list) -> None:
    """One FreqRoute per Metro line and direction, from the trains.py topology, except:
    - Lines 7, 9 and 10, which trains.py chains end to end, get one route per section: trains change at Estadio
      Metropolitano, Puerta de Arganda and Tres Olivos, so no ride runs through, each section has its own
      timetable (`_metro_pattern_headways`), and its headsign is where its trains go (Line 9's trunk trains:
      Puerta de Arganda). `direction` keeps the line's end, which is what the platform signs and
      displays say along the whole line ("Arganda del Rey" at Vicálvaro, "Paco de Lucía" at Rivas Futura).
    - The loops (6, 12) have no end: the headsign is the platform, "Andén 1" / "Andén 2" (Metro's name for the
      two directions; CRTM section 6-1 is platform 1 at every station, trains.LOOP_PLATFORM_ROUTES), `direction`
      the label the displays show for it (Lucero / Laguna, Manuela Malasaña / Loranca), `circular` which way
      round it goes."""
    net = load_network()
    points = station_points()
    exits, hours = _station_exits()
    by_pattern = _metro_pattern_headways()
    loop_label = {rid: key for labels in LOOP_DIRECTION_LABELS.values() for key, rid in labels.items()}
    for r in load_routes().values():
        if r.mode != "metro":
            continue  # Metro Ligero comes from its own (current, timetabled) GTFS
        line = net.lines.get(r.line)
        color, text_color = (line.color, line.text_color) if line else ("#888888", "#ffffff")
        bands = _service_bands(net.scheduled_headways.get(r.line), day_type)
        if not bands:
            bands = ASSUMED_HEADWAYS["weekday"]
            note = f"Line {r.line}: no published headways, assumed ~4-7 min daytime"
            if note not in assumptions:
                assumptions.append(note)
        ids, offsets, shapes = [], list(r.cum_s), list(r.segments)
        for key in r.stations:
            sid = f"M:{key}|{r.line}"
            ids.append(sid)
            if sid not in stops:
                lat, lon = points.get(key, {}).get(r.line) or (net.stations[key].lat, net.stations[key].lon)
                st = net.stations.get(key)
                stops[sid] = Stop(sid, st.name if st else key.title(), lat, lon, "metro", r.line, key,
                                  exits.get(key) or [(lat, lon, "station")], hours.get(key) or [None])
        if r.circular:
            sense = _loop_sense([(stops[s].lat, stops[s].lon) for s in ids[:-1]])
            label = loop_label.get(r.id)
            # Two laps, so a journey can stay on board across the loop's start/end.
            ids = ids + ids[1:]
            offsets = offsets + [r.total_s + o for o in offsets[1:]]
            shapes = shapes + shapes
            routes.append(FreqRoute(
                f"metro:{r.id}", "metro", r.line, color, text_color, f"Andén {r.id.rsplit('-', 1)[-1]}", ids,
                [FreqBand(a, b, hw, offsets) for a, b, hw in sorted(bands)], [[]] + shapes,
                topo=r.id, direction=net.stations[label].name if label in net.stations else None, circular=sense,
            ))
            continue
        cuts = [0, *r.section_breaks, len(ids) - 1]
        lengths = [b - a for a, b in zip(cuts, cuts[1:])]
        for n, (a, b) in enumerate(zip(cuts, cuts[1:])):
            own = _service_bands(by_pattern.get((r.line, r.stations[a], r.stations[b])), day_type) if len(cuts) > 2 else []
            headsign = r.names[b]
            sec_ids = ids[a:b + 1]
            code = r.section_names[n] if len(r.section_names) == len(lengths) else None
            if code and lengths[n] < max(lengths):
                # A branch's own platform at the station where trains change, where the exit table times it apart
                # (7b at Estadio Metropolitano is ~27 s further in than 7a): a stop of its own. The trunk keeps
                # the line's stop, so nothing changes where the table has no `sections`.
                for k in (0, len(sec_ids) - 1):
                    key = r.stations[a + k]
                    if transfers.has_section(key, r.line, code):
                        base = stops[sec_ids[k]]
                        sid = f"M:{key}|{code}"
                        stops.setdefault(sid, replace(base, id=sid, access=list(base.access), hours=list(base.hours),
                                                      section=code))
                        sec_ids[k] = sid
            routes.append(FreqRoute(
                f"metro:{r.id}" if len(cuts) == 2 else f"metro:{r.id}@{a}", "metro", r.line, color, text_color,
                headsign, sec_ids,
                [FreqBand(s, e, hw, [o - offsets[a] for o in offsets[a:b + 1]]) for s, e, hw in sorted(own or bands)],
                [[]] + shapes[a:b], topo=r.id, topo_start=a, direction=r.destination if headsign != r.destination else None,
            ))


def _emt(stops: dict, routes: list, day: date) -> None:
    feed = config.GTFS_DIR / "emt"
    if not (feed / "trips.txt").exists():
        return
    services = active_services(feed, day)
    route_info = {r["route_id"]: r for r in _rows(feed / "routes.txt")}
    trips = {t["trip_id"]: t for t in _rows(feed / "trips.txt") if t["service_id"] in services}
    if not trips:
        return
    freq = {}
    for f in _rows(feed / "frequencies.txt"):
        if f["trip_id"] in trips:
            freq[f["trip_id"]] = (_secs(f["start_time"]), _secs(f["end_time"]), int(f["headway_secs"]))
    seqs: dict[str, list[tuple[int, str, float, float]]] = defaultdict(list)
    for st in _rows(feed / "stop_times.txt"):
        if st["trip_id"] in freq:
            seqs[st["trip_id"]].append((int(st["stop_sequence"]), st["stop_id"], _secs(st["departure_time"]),
                                        float(st.get("shape_dist_traveled") or "nan")))
    stop_rows = {s["stop_id"]: s for s in _rows(feed / "stops.txt")}
    patterns: dict[tuple, list[FreqBand]] = defaultdict(list)
    geometry: dict[tuple, tuple[str, list[float]]] = {}  # pattern -> (shape_id, each stop's shape_dist_traveled)
    for tid, seq in seqs.items():
        seq.sort()
        t = trips[tid]
        key = (t["route_id"], t.get("direction_id", ""), t.get("trip_headsign", ""), tuple(s for _, s, *_ in seq))
        start, end, hw = freq[tid]
        patterns[key].append(FreqBand(start, end, hw, [d - seq[0][2] for _, _, d, _ in seq]))
        geometry.setdefault(key, (t.get("shape_id", ""), [x for *_, x in seq]))
    shapes = _load_shapes(feed, {sh for sh, _ in geometry.values()}, feed_dist=True)
    for key, bands in patterns.items():
        rid, direction, headsign, stop_ids = key
        info = route_info.get(rid, {})
        ids = []
        for sid in stop_ids:
            gid = f"E:{sid}"
            ids.append(gid)
            if gid not in stops and sid in stop_rows:
                s = stop_rows[sid]
                lat, lon = float(s["stop_lat"]), float(s["stop_lon"])
                stops[gid] = Stop(gid, s["stop_name"], lat, lon, "emt", info.get("route_short_name"), access=[(lat, lon, "stop")])
        shape_id, along = geometry[key]
        hops = None
        if shape_id in shapes and all(g in stops for g in ids) and not any(math.isnan(x) for x in along):
            hops, _ = hop_shapes(*shapes[shape_id], [(stops[g].lat, stops[g].lon) for g in ids], along, projected=False)
        routes.append(FreqRoute(
            f"emt:{rid}:{direction}:{len(routes)}", "emt", info.get("route_short_name", rid),
            "#" + (info.get("route_color") or "0178BC"), "#" + (info.get("route_text_color") or "FFFFFF"),
            headsign, ids, sorted(bands, key=lambda b: b.start), hops,
        ))


def _timetabled(stops: dict, routes: list, footpaths: dict, day: date, feed_name: str, mode: str, prefix: str) -> None:
    feed = config.GTFS_DIR / feed_name
    if not (feed / "trips.txt").exists():
        return
    services = active_services(feed, day)
    route_info = {r["route_id"]: r for r in _rows(feed / "routes.txt")}
    trips = {t["trip_id"]: t for t in _rows(feed / "trips.txt") if t["service_id"] in services}
    seqs: dict[str, list] = defaultdict(list)
    for st in _rows(feed / "stop_times.txt"):
        if st["trip_id"] in trips:
            seqs[st["trip_id"]].append((int(st["stop_sequence"]), st["stop_id"], _secs(st["arrival_time"]), _secs(st["departure_time"])))
    stop_rows = {s["stop_id"]: s for s in _rows(feed / "stops.txt")}
    patterns: dict[tuple, list] = defaultdict(list)
    for tid, seq in seqs.items():
        seq.sort()
        t = trips[tid]
        patterns[(t["route_id"], tuple(s for _, s, _, _ in seq))].append(
            (tid, [a for _, _, a, _ in seq], [d for _, _, _, d in seq], t.get("trip_headsign", "")))
    # Metro Ligero: stop_times has no shape_dist_traveled (and shapes.txt's distances aren't metres), so stops
    # are projected onto the trip's shape. Cercanías: Renfe's shapes.txt is unusable, CRTM's track instead.
    track = _cercanias_track() if mode == "cercanias" else None
    shapes = {} if mode == "cercanias" else _load_shapes(feed, {t.get("shape_id", "") for t in trips.values()}, feed_dist=False)
    for (rid, stop_ids), tlist in patterns.items():
        info = route_info.get(rid, {})
        ids = []
        for sid in stop_ids:
            gid = f"{prefix}:{sid}"
            ids.append(gid)
            if gid not in stops and sid in stop_rows:
                s = stop_rows[sid]
                lat, lon = float(s["stop_lat"]), float(s["stop_lon"])
                stops[gid] = Stop(gid, s["stop_name"].strip().title() if s["stop_name"].isupper() else s["stop_name"].strip(),
                                  lat, lon, mode, info.get("route_short_name"), access=[(lat, lon, "stop")])
        tlist.sort(key=lambda x: x[2][0])
        last_name = stops[ids[-1]].name if ids[-1] in stops else ""
        hops = None
        if all(g in stops for g in ids):
            stop_pts = [(stops[g].lat, stops[g].lon) for g in ids]
            shape = shapes.get(trips[tlist[0][0]].get("shape_id", ""))
            if track:
                hops, _ = track_hops(*track, stop_pts, info.get("route_short_name", ""))
            elif shape and len(shape[0]) > 1:
                hops, _ = hop_shapes(*shape, stop_pts, project_stops(*shape, stop_pts))
        headsign = tlist[0][3] or last_name
        if mode == "metro_ligero" and headsign:
            # The feed's headsigns are capitals without accents ("PINAR DE CHAMARTIN"); the station's name as
            # the Metro lines and the displays write it ("Pinar de Chamartín").
            st = load_network().stations.get(station_key(mode, headsign))
            headsign = st.name if st else headsign
        routes.append(TripRoute(
            f"{prefix}:{rid}:{len(routes)}", mode, info.get("route_short_name", rid),
            "#" + (info.get("route_color") or "888888"), "#" + (info.get("route_text_color") or "FFFFFF"),
            headsign, ids, [(tid, arr, dep) for tid, arr, dep, _ in tlist], hops,
        ))
    if (feed / "transfers.txt").exists():
        for t in _rows(feed / "transfers.txt"):
            a, b = f"{prefix}:{t['from_stop_id']}", f"{prefix}:{t['to_stop_id']}"
            if a != b and a in stops and b in stops and t.get("min_transfer_time"):
                footpaths[a].append((b, float(t["min_transfer_time"]), "transfer", 0.0))


CERCANIAS_STATION_M = 400  # a Cercanias stop this close to a station whose walking graph draws it is in it


def _rail_stations(stops: dict) -> None:
    """Metro Ligero and Cercanias stops (one GTFS point each) join their network station: they take its exits,
    with each exit's in-station time, and change lines inside it (_footpaths).
    - Metro Ligero: the station of the same name, through its CRTM exits. A stop whose platforms are all on
      the street (or that has no exits listed, as most surface stops) keeps its own point as a way in too.
    - Cercanias: only at stations whose walking graph draws its platforms, through the exits the graph leads
      to them, plus its own point (flat time): Renfe's own entrances are in no layer. Elsewhere it stays a
      lone point, and changes to the Metro walk on the street as before."""
    net = load_network()
    exits, hours = _station_exits()
    drawn = [net.stations[k] for k in transfers.stations_with_line("C") if k in net.stations]
    for s in stops.values():
        if s.mode == "metro_ligero":
            st = net.stations.get(station_key("metro_ligero", s.name))
            if not st or _metres((s.lat, s.lon), (st.lat, st.lon)) > EXIT_MAX_DISTANCE_M:
                continue
            ways = list(zip(exits.get(st.key, ()), hours.get(st.key, ())))
            keep_own = not ways or transfers.surface_stop(s.mode, st.key, s.line)
        elif s.mode == "cercanias":
            st = min(drawn, key=lambda x: _metres((s.lat, s.lon), (x.lat, x.lon)), default=None)
            if not st or _metres((s.lat, s.lon), (st.lat, st.lon)) > CERCANIAS_STATION_M:
                continue
            ways = [(e, h) for e, h in zip(exits.get(st.key, ()), hours.get(st.key, ()))
                    if transfers.exit_row(s.mode, st.key, s.line, e)]
            keep_own = True
        else:
            continue
        own = [((s.lat, s.lon, transfers.STOP_LABEL), None)] if keep_own else []
        s.station_key = st.key
        s.access = [a for a, _ in own + ways]
        s.hours = [h for _, h in own + ways]


TRANSFER_OPTIONS = 6  # exit/entrance pairs kept per pair of stops (enough to find one open at night)
STREET_CACHE_VERSION = 1


def _place(s: Stop) -> str:
    return s.station_key or s.id  # a station's stops share its exits


def _street_walks(stops: dict) -> dict[tuple, float | None]:
    """Street walking metres between access points of different stations no more than MAX_TRANSFER_WALK_M
    apart as the crow flies: {(p, q): metres or None (no street walk in range)}, p < q (walking is
    two-way). The same for every service day, so cached on disk until the walking network changes."""
    from madridsim.routing import walk

    places: dict[tuple, set] = defaultdict(set)
    for s in stops.values():
        for lat, lon, _ in s.access:
            places[(lat, lon)].add(_place(s))
    path = CACHE_DIR / f"street_walks_v{STREET_CACHE_VERSION}.pkl"
    key = (walk.NPZ.stat().st_mtime if walk.NPZ.exists() else 0, transfers.MAX_TRANSFER_WALK_M)
    cache: dict = {}
    if path.exists():
        try:
            saved, cache = pickle.loads(path.read_bytes())
            cache = cache if saved == key else {}
        except Exception:  # noqa: BLE001 - stale or corrupt cache: recompute
            cache = {}
    cell = 0.004  # ~350-450 m grid
    grid: dict[tuple[int, int], list[tuple]] = defaultdict(list)
    for p in places:
        grid[(int(p[0] / cell), int(p[1] / cell))].append(p)
    todo: dict[tuple, list[tuple]] = defaultdict(list)
    for (ci, cj), items in grid.items():
        near = [q for di in (-1, 0, 1) for dj in (-1, 0, 1) for q in grid.get((ci + di, cj + dj), [])]
        for p in items:
            for q in near:
                if p < q and (p, q) not in cache and not places[p] & places[q] \
                        and _metres(p, q) <= transfers.MAX_TRANSFER_WALK_M:
                    todo[p].append(q)
    for p, qs in todo.items():
        got = walk.walks_from(p[0], p[1], [(n, q[0], q[1]) for n, q in enumerate(qs)], transfers.MAX_TRANSFER_WALK_M)
        for n, q in enumerate(qs):
            cache[(p, q)] = got[n][0] if n in got else None
    if todo:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pickle.dumps((key, cache), protocol=pickle.HIGHEST_PROTOCOL))
    return cache


def transfer_walk(a: Stop, b: Stop, metres_between) -> TransferWalk | None:
    """Walking from stop a to stop b through each (exit of a, entrance of b) pair that metres_between(p, q)
    gives a street distance for (None: no walk)."""
    options = []
    ins = None
    for i, p in enumerate(a.access):
        out_s = None
        for j, q in enumerate(b.access):
            metres = metres_between((p[0], p[1]), (q[0], q[1]))
            if metres is None:
                continue
            if out_s is None:
                out_s = transfers.entry_seconds(a.mode, a.station_key, a.line, p, a.section)  # platform -> this exit
            if ins is None:
                ins = [transfers.entry_seconds(b.mode, b.station_key, b.line, x, b.section) for x in b.access]  # entrance -> platform
            street_s = metres / transfers.WALK_SPEED_MS
            options.append((out_s + street_s + ins[j], metres, i, j, out_s, out_s + street_s,
                            a.hours[i] if i < len(a.hours) else None, b.hours[j] if j < len(b.hours) else None))
    options.sort(key=lambda o: o[0])
    return TransferWalk(options[:TRANSFER_OPTIONS]) if options else None


def _footpaths(stops: dict, footpaths: dict) -> None:
    """Walking links between nearby stops on the street network, plus Metro line changes inside a station.
    A walk between stops leaves through one of the first stop's exits and enters through one of the
    second's: street distance between them, plus each station's own platform-to-street time."""
    walks = _street_walks(stops)
    at: dict[tuple, list[Stop]] = defaultdict(list)
    for s in stops.values():
        for lat, lon, _ in s.access:
            at[(lat, lon)].append(s)
    pairs: set[tuple[str, str]] = set()
    for (p, q), metres in walks.items():
        if metres is not None:
            for a in at.get(p, ()):
                for b in at.get(q, ()):
                    pairs.add((a.id, b.id))
                    pairs.add((b.id, a.id))
    between = lambda p, q: walks.get((p, q) if p < q else (q, p))  # noqa: E731
    for a_id, b_id in pairs:
        if _place(stops[a_id]) == _place(stops[b_id]):
            continue  # same station (a cached walk from before its stops were joined): an interchange below
        tw = transfer_walk(stops[a_id], stops[b_id], between)
        if tw:
            footpaths[a_id].append((b_id, tw, "walk", tw.options[0][1]))
    # Line changes inside a station: Metro lines, and Metro Ligero / Cercanias stops that joined the station
    # (_rail_stations).
    by_station: dict[str, list[Stop]] = defaultdict(list)
    for s in stops.values():
        if s.station_key and s.mode in ("metro", "metro_ligero", "cercanias"):
            by_station[s.station_key].append(s)

    def change(x: Stop, y: Stop) -> None:
        if (x.mode, x.line) == (y.mode, y.line) and x.section != y.section and x.station_key == y.station_key:
            # Trains change here (Line 7 at Estadio Metropolitano): from one section's platform to the other's.
            footpaths[x.id].append((y.id, transfers.section_change_seconds(x.station_key, x.line, x.section, y.section),
                                    "interchange", _metres((x.lat, x.lon), (y.lat, y.lon))))
        elif (x.mode, transfers.table_line(x.mode, x.line)) != (y.mode, transfers.table_line(y.mode, y.line)):
            footpaths[x.id].append((y.id, transfers.interchange_seconds(x.station_key, x.mode, x.line, y.mode, y.line),
                                    "interchange", _metres((x.lat, x.lon), (y.lat, y.lon))))

    for ss in by_station.values():
        for a in ss:
            for b in ss:
                if a.id != b.id:
                    change(a, b)
    # Stations joined underground (Noviciado - Plaza de España, Embajadores - Acacias) change lines like
    # one station, without going up to the street.
    for ka, kb in station_links():
        for a in by_station.get(ka, ()):
            for b in by_station.get(kb, ()):
                change(a, b)
                change(b, a)


def build_model(day: date) -> Model:
    stops: dict[str, Stop] = {}
    routes: list = []
    footpaths: dict[str, list] = defaultdict(list)
    assumptions: list[str] = []
    dt = day_type_of(day)
    _metro(stops, routes, dt, assumptions)
    _emt(stops, routes, day)
    _timetabled(stops, routes, footpaths, day, "metro_ligero", "metro_ligero", "L")
    _timetabled(stops, routes, footpaths, day, "cercanias", "cercanias", "C")
    _rail_stations(stops)
    _footpaths(stops, footpaths)
    routes_by_stop: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for ri, r in enumerate(routes):
        for pos, sid in enumerate(r.stops):
            routes_by_stop[sid].append((ri, pos))
    assumptions.append("Metro times use the gap between trains published for each line, with an expected wait of half that gap")
    return Model(day.isoformat(), dt, stops, routes, dict(routes_by_stop), dict(footpaths), assumptions)


def _sources_mtime() -> float:
    from madridsim.gtfs import network
    from madridsim.routing import walk

    # The model bakes in: the network data, the routing code and its tables (in-station and line-change
    # times in exit_times.json; transfers.py), exits and their hours (network.py), and street
    # distances between stops (the walking network). A change to any of them rebuilds it.
    paths = [config.LAYERS_DIR, config.GTFS_DIR, Path(__file__).parent, Path(network.__file__), walk.NPZ]
    newest = 0.0
    for p in paths:
        for f in (p.rglob("*") if p.is_dir() else [p]):
            if f.is_file():
                newest = max(newest, f.stat().st_mtime)
    from madridsim.trains import RUN_TIMES_PATH
    if RUN_TIMES_PATH.exists():
        newest = max(newest, RUN_TIMES_PATH.stat().st_mtime)
    return newest


_models: dict[str, Model] = {}
_models_lock = threading.Lock()
_day_locks: dict[str, threading.Lock] = {}  # service date -> held while that day's model is loaded or built


def get_model(day: date) -> Model:
    """Model for a service day, from memory or the on-disk cache (rebuilt when inputs change). Concurrent
    callers for a day not in memory wait for one load or build instead of each building it."""
    key = day.isoformat()
    model = _models.get(key)
    if model is not None:
        return model
    with _models_lock:
        day_lock = _day_locks.setdefault(key, threading.Lock())
    with day_lock:
        model = _models.get(key)
        if model is not None:
            return model
        model = _load_or_build(day, key)
        with _models_lock:
            for old in list(_models):
                if old < (day - timedelta(days=2)).isoformat():
                    del _models[old]
            _models[key] = model
            _day_locks.pop(key, None)
    return model


def _load_or_build(day: date, key: str) -> Model:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"model_v{MODEL_VERSION}_{key}.pkl"
    if path.exists() and path.stat().st_mtime >= _sources_mtime():
        try:
            return pickle.loads(path.read_bytes())
        except Exception:  # noqa: BLE001 - stale or corrupt cache: rebuild
            pass
    t = time.time()
    model = build_model(day)
    # written whole then renamed: another process (or a crash) never reads a half-written pickle
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(pickle.dumps(model, protocol=pickle.HIGHEST_PROTOCOL))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"router model for {key} built in {time.time() - t:.1f}s: {len(model.stops)} stops, {len(model.routes)} routes")
    return model
