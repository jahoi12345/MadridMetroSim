"""Route topology and train-position estimates from platform countdowns.

Metro de Madrid doesn't publish train positions, only each platform's minutes-to-next-train. This
module turns those into estimated positions:

1. Routes. CRTM track segments (one per station, from the previous station to it) are chained into
   one route per line and direction. Lines 7, 9 and 10 are two sections joined end to end (trains
   change at Estadio Metropolitano, Puerta de Arganda and Tres Olivos); they're chained into a single
   route. Circular lines (6, 12, Metro Ligero 4) are loops.
2. Time coordinate. Each station gets a cumulative scheduled time C_i along its route, from segment
   length / the line's average (commercial) speed, which already includes stops.
3. Estimates. A board at station i shows the closest train upstream of it (in `proximo`, or in
   `siguiente` while `proximo` is blank, see `_nearest_board`). If its next-train time e
   is within segment i's running time (+ slack for minute rounding), that train is on segment i, at
   time coordinate x = C_i - e. A longer e means the train is further back, where a nearer board
   already reports it, so it's ignored; so are "following" times. Near-duplicates (a train at station
   i also seen by board i+1) are merged. Where trains change (a section break), each platform serves one
   section and a board's trains arrive on the other direction's track (`_arriving_at_break`).
   Some stations have no board in the feed (Line 10 Santiago Bernabéu both ways; Cuzco and Nuevos
   Ministerios towards Hospital Infanta Sofía) or a board with no current prediction. Nothing reports
   a train there, so the next board downstream covers the whole blind stretch back to the previous
   station with a board (see `_upstream_span`). The last hop into a terminus has no board at all
   (nothing arrives "towards" the terminus); the map dead-reckons trains over it.

4. Calibration. CRTM's per-line average speed includes stops and terminus layovers, so it overstates
   station-to-station times (a 1.5-min hop modelled as 3.4 min splits one train into two). Segment
   times are therefore calibrated from the countdowns themselves: when station i-1 shows a train
   arriving now and station i shows d seconds, d is segment i's running time. `calibrate()` takes the
   median per segment over the raw archive and saves it to data/run_times.json; segments with too few
   samples use the length-based time scaled by the line's median correction.

Accuracy is limited by whole-minute countdowns: roughly +/-30-60 s.
"""

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache

from madridsim import config
from madridsim.analysis.headways import nearest_min
from madridsim.gtfs.network import gtfs_line, layer_line, load_network, normalize, station_key
from madridsim.logger.metro import board_status, predicted_at

CIRCULAR_BASES = {("metro", "6"), ("metro", "12"), ("metro_ligero", "4")}
# Loop lines label their two directions with two *adjacent* stations (Line 6 Lucero / Laguna, Line 12
# Manuela Malasaña / Loranca), which can't be told apart by distance round the loop. Verified for Line 12 from
# countdowns rising along each direction on the 2026-10-22 01:43 capture, for Line 6 from arrivals
# 2026-10-22..27 (each platform's trains reach the next station of its direction ~100-170 s later, sd ~25 s).
# Metro Ligero 4 isn't in the live feed.
LOOP_DIRECTION_LABELS = {"6": {"LUCERO": "6:6-1", "LAGUNA": "6:6-2"},
                         "12": {"MANUELA MALASANA": "12:12-1", "LORANCA": "12:12-2"}}
# The labels fail at the two label stations themselves: both platforms of Lucero show "Laguna", both of Laguna
# "Lucero" (Manuela Malasaña / Loranca likewise). The platform (`anden`) is the direction everywhere on these
# loops: platform 1 is section -1, platform 2 section -2, as in the CRTM layers (metro_tramos CODIGOANDEN ->
# metro_andenes NUMANDEN at every station of 6-1/6-2 and 12-1/12-2), and the same arrival check confirms it.
LOOP_PLATFORM_ROUTES = {line: {"1": f"{line}:{line}-1", "2": f"{line}:{line}-2"} for line in LOOP_DIRECTION_LABELS}
SEGMENT_SLACK_S = 60  # countdowns are whole minutes
# A "0" more than this past its predicted arrival: the train has probably left, and the next station's
# board reports it. (The display rule keeps showing "arriving" for up to 2 min; positions are stricter.)
AT_STATION_MAX_S = 45
# Two boards can report one train this far apart: each is off by up to a minute (whole-minute
# countdowns). Narrower, the pair survives as two trains and merges a poll later, so one flickers out.
SAME_TRAIN_S = 120


@dataclass
class Route:
    id: str
    line: str
    mode: str
    destination: str  # name of the final station (for loops: the section name)
    circular: bool
    stations: list[str]  # normalized keys, s_0 .. s_n (loops: s_n == s_0)
    names: list[str]
    cum_s: list[float]  # C_i
    segments: list[list[tuple[float, float]]] = field(default_factory=list)  # segment i ends at station i (i>=1)
    section_breaks: list[int] = field(default_factory=list)  # station indices where trains change
    section_names: list[str] = field(default_factory=list)  # CRTM section codes in order ("7a", "7b"), if chained

    @property
    def total_s(self) -> float:
        return self.cum_s[-1]


def _base(mode: str, user_line: str) -> str:
    return layer_line(mode, user_line)


def _section_key(user_line: str) -> str:
    return user_line.strip()


def _thin(points: list[tuple[float, float]], min_m: float = 25) -> list[tuple[float, float]]:
    if len(points) < 3:
        return points
    kept = [points[0]]
    for lat, lon in points[1:-1]:
        plat, plon = kept[-1]
        dy = (lat - plat) * 111_320
        dx = (lon - plon) * 111_320 * math.cos(math.radians(lat))
        if dx * dx + dy * dy >= min_m * min_m:
            kept.append((lat, lon))
    kept.append(points[-1])
    return kept


RUN_TIMES_PATH = config.DATA_DIR / "run_times.json"
MIN_SAMPLES = 3


# Plausibility bounds for a segment's time: a stop of STOP_S plus running at 20-90 km/h. Calibration
# from few (e.g. overnight) samples can imply 15 or 95 km/h, which shows as trains crawling or racing.
STOP_S = 20
MIN_KMH, MAX_KMH = 20, 90


@lru_cache(maxsize=1)
def load_routes() -> dict[str, Route]:
    """Routes with station-to-station times from Metro's official schedule (GTFS stop_times).

    Countdown-calibrated times (data/run_times.json) are NOT used for now: displays show whole
    minutes, and treating "1 min" as exactly 60 s made every measured hop ~30 s too short, so trains
    ran ~30% faster than Metro's own schedule. Hops with no official time (Line 3 is missing from the
    GTFS) use the length-based model scaled to match the official times elsewhere.
    """
    routes = _load_routes_uncalibrated()
    _apply_official_times(routes)
    _clamp_runs(routes)
    return routes


def _official_pair_times() -> dict[str, dict[tuple[str, str], float]]:
    """line -> (station, next station) -> median scheduled seconds, from the Metro / Metro Ligero GTFS."""
    out: dict[str, dict[tuple[str, str], list[float]]] = defaultdict(lambda: defaultdict(list))
    for mode in ("metro", "metro_ligero"):
        feed = config.GTFS_DIR / mode
        if not (feed / "stop_times.txt").exists():
            continue
        import csv

        def rows(name):
            with open(feed / name, encoding="utf-8-sig", newline="") as f:
                yield from csv.DictReader(f)

        line_of = {r["route_id"]: r["route_short_name"] for r in rows("routes.txt")}
        trip_line = {t["trip_id"]: line_of.get(t["route_id"]) for t in rows("trips.txt")}
        stop_key = {st["stop_id"]: station_key(mode, st["stop_name"]) for st in rows("stops.txt")}
        seqs: dict[str, list] = defaultdict(list)
        for st in rows("stop_times.txt"):
            h, m, sec = st["arrival_time"].split(":")
            seqs[st["trip_id"]].append((int(st["stop_sequence"]), stop_key.get(st["stop_id"]), int(h) * 3600 + int(m) * 60 + int(sec)))
        for tid, seq in seqs.items():
            seq.sort()
            line = trip_line.get(tid)
            for (_, a, ta), (_, b, tb) in zip(seq, seq[1:]):
                if line and a and b and tb > ta:
                    out[line][(a, b)].append(tb - ta)
    return {line: {k: _median(v) for k, v in pairs.items()} for line, pairs in out.items()}


def _apply_official_times(routes: dict[str, "Route"]) -> None:
    official = _official_pair_times()
    ratios = []
    per_route = {}
    for rid, r in routes.items():
        pairs = official.get(r.line, {})
        runs = []
        for i, (a, b) in enumerate(zip(r.cum_s, r.cum_s[1:])):
            t = pairs.get((r.stations[i], r.stations[i + 1]))
            if t is None:
                t = pairs.get((r.stations[i + 1], r.stations[i]))  # other direction, same track
            runs.append(t)
            if t:
                ratios.append(t / (b - a))
        per_route[rid] = runs
    scale = _median(ratios) if ratios else 1.0
    for rid, r in routes.items():
        model = [b - a for a, b in zip(r.cum_s, r.cum_s[1:])]
        runs = [t if t else m * scale for t, m in zip(per_route[rid], model)]
        r.cum_s = [0.0]
        for run in runs:
            r.cum_s.append(r.cum_s[-1] + run)


def _seg_metres(seg: list[tuple[float, float]]) -> float:
    return sum(math.hypot((b[0] - a[0]) * 111_320, (b[1] - a[1]) * 111_320 * math.cos(math.radians(a[0])))
               for a, b in zip(seg, seg[1:]))


def _clamp_runs(routes: dict[str, "Route"]) -> None:
    for r in routes.values():
        runs = []
        for i, (a, b) in enumerate(zip(r.cum_s, r.cum_s[1:])):
            metres = _seg_metres(r.segments[i]) if i < len(r.segments) and r.segments[i] else 0
            run = b - a
            if metres:
                run = min(max(run, STOP_S + metres / (MAX_KMH / 3.6)), STOP_S + metres / (MIN_KMH / 3.6))
            runs.append(run)
        r.cum_s = [0.0]
        for run in runs:
            r.cum_s.append(r.cum_s[-1] + run)


def _apply_run_times(routes: dict[str, "Route"], cal: dict) -> None:
    # Routes with no samples (e.g. Metro Ligero 4, absent from the live feed) get the network-wide median scale.
    default = {"scale": _median([c["scale"] for c in cal.values()]) if cal else 1.0, "runs": {}}
    for rid, r in routes.items():
        c = cal.get(rid) or default
        model = [b - a for a, b in zip(r.cum_s, r.cum_s[1:])]
        runs = [c["runs"].get(str(i + 1), m * c["scale"]) for i, m in enumerate(model)]
        r.cum_s = [0.0]
        for run in runs:
            r.cum_s.append(r.cum_s[-1] + run)


def calibrate(snapshots: list[tuple[float, list[dict]]]) -> dict:
    """snapshots: (polled_at, parsed boards). Returns {route: {"scale": s, "runs": {i: seconds}, "n": {...}}}."""
    routes = _load_routes_uncalibrated()
    by_line: dict[str, list[Route]] = defaultdict(list)
    for r in routes.values():
        by_line[r.line].append(r)
    samples: dict[tuple[str, int], list[float]] = defaultdict(list)
    for now, boards in snapshots:
        eta: dict[tuple[str, int], float] = {}  # (route, station) -> nearest train leaving along the route
        arriving: dict[tuple[str, int], float] = {}  # at section breaks: the train arriving along the route
        for b in map(_nearest_board, boards):
            if board_status(b.get("issued_at"), b["next_min"], b["following_min"], now)["status"] not in ("arriving", "countdown"):
                continue
            r, i = _route_for_board(by_line, gtfs_line(b["line"]), normalize(b["station_name"]), normalize(b["destination"]),
                                    b.get("platform"))
            if r is not None:
                e = max(0.0, predicted_at(b.get("issued_at") or now, b["next_min"]) - now)
                eta[(r.id, i)] = e
                other = _arriving_at_break(by_line, r, i)
                if other is not None:
                    arriving[(other[0].id, other[1])] = e
        for (rid, i), e_prev in eta.items():
            # Into a section break, the train arriving along the route is on the other label's board.
            e_next = arriving.get((rid, i + 1)) if i + 1 in routes[rid].section_breaks else eta.get((rid, i + 1))
            if e_next is not None and e_prev <= 30 and 30 <= e_next - e_prev <= 600:
                samples[(rid, i + 1)].append(e_next - e_prev)
    out = {}
    for rid, r in routes.items():
        model = {i + 1: b - a for i, (a, b) in enumerate(zip(r.cum_s, r.cum_s[1:]))}
        runs = {i: _median(v) for (rr, i), v in samples.items() if rr == rid and len(v) >= MIN_SAMPLES}
        ratios = [runs[i] / model[i] for i in runs if model.get(i)]
        if not ratios:
            continue
        out[rid] = {"scale": round(_median(ratios), 3), "runs": {str(i): round(v, 1) for i, v in runs.items()},
                    "n": {str(i): len(v) for (rr, i), v in samples.items() if rr == rid}}
    return out


def _median(v: list[float]) -> float:
    v = sorted(v)
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _load_routes_uncalibrated() -> dict[str, Route]:
    routes: dict[str, Route] = {}
    # One geometry per pair of neighbouring stations, shared by both directions, the drawn map lines
    # and the station dots, so trains always sit exactly on the line drawn on the map.
    canon: dict[tuple[str, frozenset], tuple[str, list]] = {}
    for mode in ("metro", "metro_ligero"):
        path = config.LAYERS_DIR / f"{mode}_tramos.geojson"
        if not path.exists():
            continue
        # (section, sentido) -> ordered segment features
        sections: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for f in json.loads(path.read_text())["features"]:
            p = f["properties"]
            sections[(_section_key(str(p["NUMEROLINEAUSUARIO"])), str(p["SENTIDO"]))].append(f)
        for feats in sections.values():
            feats.sort(key=lambda f: f["properties"]["NUMEROORDEN"])

        by_base: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for sec, sentido in sections:
            by_base[_base(mode, sec)].append((sec, sentido))

        for base, keys in by_base.items():
            circular = (mode, base.removeprefix("ML")) in CIRCULAR_BASES
            last = lambda k: station_key(mode, sections[k][-1]["properties"]["DENOMINACION"])  # noqa: E731
            if circular:
                # Each section is one direction of the loop (e.g. 6-1 and 6-2); it starts where it ends.
                chains = [([k], last(k)) for k in sorted(keys)]
            else:
                chains = []
                for sentido in sorted({s for _, s in keys}):
                    secs = [k for k in keys if k[1] == sentido]
                    other = {k[0]: k for k in keys if k[1] != sentido}
                    # A section's origin is the final station of the same section's other direction.
                    origin = {k: last(other[k[0]]) for k in secs if k[0] in other}
                    finals = {last(k) for k in secs}
                    firsts = [k for k in secs if origin.get(k) not in finals]
                    if not firsts:
                        continue
                    chain, cur = [firsts[0]], firsts[0]
                    while True:
                        nxt = next((k for k in secs if k not in chain and origin.get(k) == last(cur)), None)
                        if not nxt:
                            break
                        chain.append(nxt)
                        cur = nxt
                    chains.append((chain, origin[firsts[0]]))
            for chain, origin_key in chains:
                route = _build_route(mode, base, chain, sections, origin_key, circular, canon)
                if route:
                    routes[route.id] = route
    return routes


def _display_name(key: str) -> str:
    st = load_network().stations.get(key)
    return st.name if st else key.title()


def _build_route(mode, base, chain, sections, origin_key, circular, canon) -> Route | None:
    stations, names, cum, segs, breaks = [origin_key], [_display_name(origin_key)], [0.0], [], []
    for n, key in enumerate(chain):
        if n > 0:
            breaks.append(len(stations) - 1)
        for f in sections[key]:
            p = f["properties"]
            length = p.get("LONGITUDTRAMOANTERIOR") or p.get("Shape__Length") or 0
            speed_ms = (p.get("VELOCIDADTRAMOANTERIOR") or 25) / 3.6  # per section: 9B runs at 54 km/h, 9A at 27
            prev, cur = stations[-1], station_key(mode, p["DENOMINACION"])
            stations.append(cur)
            names.append(_display_name(cur))
            cum.append(cum[-1] + length / speed_ms)
            coords = (f.get("geometry") or {}).get("coordinates") or []
            pts = _thin([(lat, lon) for lon, lat, *_ in coords])
            key = (base, frozenset((prev, cur)))
            if key in canon:
                first_from, shared = canon[key]
                pts = shared if first_from == prev else shared[::-1]
            elif pts:
                canon[key] = (prev, pts)
            segs.append(pts)
    if len(stations) < 2:
        return None
    final = names[-1] if not circular else chain[0][0]
    rid = f"{base}:{normalize(final).replace(' ', '_')}" if not circular else f"{base}:{chain[0][0]}"
    return Route(rid, base, mode, final if not circular else f"Loop {chain[0][0]}", circular,
                 stations, names, cum, segs, breaks, [k[0] for k in chain] if len(chain) > 1 else [])


def _nearest_board(b: dict) -> dict:
    """The board with its nearest train in `next_min`.

    Displays leave `proximo` blank on about 40% of boards at any poll and show the nearest train in
    `siguiente` (see `nearest_min`). Reading `proximo` alone discarded those boards, a different 40%
    each poll, so trains blinked in and out of the estimates."""
    n = nearest_min(b["next_min"], b.get("following_min"))
    return b if n == b["next_min"] else {**b, "next_min": n, "following_min": None}


def _route_for_board(routes_by_line: dict[str, list[Route]], line: str, station: str, destination: str,
                     platform: str | None = None):
    """Pick the route (direction) a board belongs to and the station's index on it. On the labelled loops the
    board's `platform` decides (see LOOP_PLATFORM_ROUTES); without it, the destination label does."""
    labelled = LOOP_PLATFORM_ROUTES.get(line, {}).get(str(platform).strip()) if platform is not None else None
    labelled = labelled or LOOP_DIRECTION_LABELS.get(line, {}).get(destination)
    if labelled:
        r = next((r for r in routes_by_line.get(line, []) if r.id == labelled), None)
        return (r, r.stations.index(station)) if r and station in r.stations else (None, None)
    best = None
    for r in routes_by_line.get(line, []):
        if station not in r.stations:
            continue
        i = r.stations.index(station)
        if r.circular:
            if destination not in r.stations:
                continue
            n = len(r.stations) - 1
            d = (r.stations.index(destination) - i) % n
            if best is None or d < best[2]:
                best = (r, i, d)
        elif destination in r.stations[i + 1:]:
            return r, i
    return (best[0], best[1]) if best else (None, None)


def _arriving_at_break(routes_by_line: dict[str, list[Route]], r: Route, i: int) -> tuple[Route, int] | None:
    """Where the trains of a board at a section break (station i of r, a break) come from: the other direction's
    route, at the same station, which they reach from r's next station.

    At a break each platform serves one section, and its trains arrive on it and leave from it again. The board
    labelled with r's direction ("Arganda del Rey" at Puerta de Arganda) counts down to the trains that will LEAVE
    along r (the 9B trains, which arrive from Rivas Urbanizaciones on the other direction's track); the trains
    reaching the station along r (Line 9's trunk trains from San Cipriano) show on the other label ("Paco de
    Lucía"), the platform they turn back from. Measured on 2026-10-22..26 arrivals: Rivas Urbanizaciones towards
    Paco de Lucía -> Puerta de Arganda "Arganda del Rey" a median 364 s later (384 scheduled), San Cipriano
    towards Arganda del Rey -> "Paco de Lucía" 140 s; likewise at Estadio Metropolitano and Tres Olivos."""
    if r.circular or i not in r.section_breaks or i + 1 >= len(r.stations):
        return None
    station, came_from = r.stations[i], r.stations[i + 1]
    for o in routes_by_line.get(r.line, []):
        if o is r or o.circular or station not in o.stations:
            continue
        j = o.stations.index(station)
        if j in o.section_breaks and j > 0 and o.stations[j - 1] == came_from:
            return o, j
    return None


def _upstream_span(r: Route, i: int, boarded: set[int]) -> float:
    """Running time back from station i to the nearest station upstream that has a board in this
    snapshot (or the origin, or a section break where trains start): board i's nearest train can be
    anywhere in that stretch, because no board in between reports it."""
    n = len(r.stations) - 1
    span, k = 0.0, i
    while True:
        span += r.cum_s[k] - r.cum_s[k - 1]
        k -= 1
        if k == 0:
            if not r.circular:
                return span
            k = n  # loops: the origin is also station n
        if k in boarded or k in r.section_breaks or k == i:
            return span


def estimate_trains(boards: list[dict], now: float) -> list[dict]:
    """boards: parsed teleindicadores rows (line, station_name, destination, next/following_min, issued_at)."""
    routes = load_routes()
    by_line: dict[str, list[Route]] = defaultdict(list)
    for r in routes.values():
        by_line[r.line].append(r)

    readings: list[tuple[Route, int, float]] = []  # (route, station i, seconds to the nearest train)
    boarded: dict[str, set[int]] = defaultdict(set)  # route -> stations whose board has a prediction
    for b in map(_nearest_board, boards):
        if board_status(b.get("issued_at"), b["next_min"], b["following_min"], now)["status"] not in ("arriving", "countdown"):
            continue
        r, i = _route_for_board(by_line, gtfs_line(b["line"]), normalize(b["station_name"]), normalize(b["destination"]),
                                b.get("platform"))
        if r is None or i is None or (i == 0 and not r.circular):
            continue  # origin-terminus boards count down to a departure, not an arrival
        if i in r.section_breaks:
            # Trains change here: the board's trains approach on the other direction's track (_arriving_at_break).
            other = _arriving_at_break(by_line, r, i)
            if other is None:
                continue
            r, i = other
        if i == 0:
            i = len(r.stations) - 1  # loops: the origin is also the end of the last segment
        boarded[r.id].add(i)
        eta = predicted_at(b.get("issued_at") or now, b["next_min"]) - now
        if eta >= -AT_STATION_MAX_S:
            readings.append((r, i, max(0.0, eta)))

    candidates: dict[str, list[tuple[float, float, int]]] = defaultdict(list)  # route -> (eta, x, station i)
    for r, i, eta in readings:
        span = _upstream_span(r, i, boarded[r.id])
        if eta > span + SEGMENT_SLACK_S:
            continue  # train is further back; a nearer board reports it
        x = r.cum_s[i] - min(eta, span)
        candidates[r.id].append((eta, x % r.total_s if r.circular else x, i))

    trains = []
    for rid, cands in candidates.items():
        r = routes[rid]
        accepted: list[tuple[float, float, int]] = []
        for eta, x, i in sorted(cands):
            def dist(a: float) -> float:
                d = abs(a - x)
                return min(d, r.total_s - d) if r.circular else d
            if all(dist(ax) > SAME_TRAIN_S for _, ax, _ in accepted):
                accepted.append((eta, x, i))
        for eta, x, i in accepted:
            trains.append({"route": rid, "line": r.line, "x": round(x, 1), "next_station": i, "eta_s": round(eta)})
    return trains


def line_paths() -> dict[str, list[list[tuple[float, float]]]]:
    """Map drawing: each line's unique station-to-station segments (the shared geometry)."""
    out: dict[str, list] = defaultdict(list)
    seen = set()
    for r in load_routes().values():
        for i, seg in enumerate(r.segments, start=1):
            key = (r.line, frozenset((r.stations[i - 1], r.stations[i])))
            if seg and key not in seen:
                seen.add(key)
                out[r.line].append(seg)
    return out


def station_points() -> dict[str, dict[str, tuple[float, float]]]:
    """station key -> line -> where that line's track passes through the station (segment endpoints)."""
    acc: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
    for r in load_routes().values():
        for i, seg in enumerate(r.segments, start=1):
            if seg:
                acc[(r.stations[i - 1], r.line)].append(seg[0])
                acc[(r.stations[i], r.line)].append(seg[-1])
    out: dict[str, dict[str, tuple[float, float]]] = defaultdict(dict)
    for (station, line), pts in acc.items():
        out[station][line] = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    return out


def routes_json() -> list[dict]:
    return [
        {"id": r.id, "line": r.line, "mode": r.mode, "destination": r.destination, "circular": r.circular,
         "stations": r.stations, "names": r.names, "cum_s": [round(c, 1) for c in r.cum_s],
         "segments": r.segments, "section_breaks": r.section_breaks}
        for r in load_routes().values()
    ]
