"""Ride-time spread: how far one vehicle's actual time between two stops strays from the planned time.

The Monte Carlo scales each ride by a lognormal factor around the router's planned time (routing/montecarlo.py);
its sigma is the spread of log(actual / planned). Each mode gives a different handle on "the same vehicle at two
stops":

- Metro: the boards give arrivals but no train ids, so trains are followed station to station (`follow_trains`):
  an arrival at station i is the same train as the one at i+1 that arrives closest to one scheduled hop later,
  if that is well inside half the local gap (trains don't overtake, so a nearer neighbour is the same train).
  Planned = the router's own offsets (trains.load_routes, Metro's GTFS hop times).
- Cercanías: Renfe reports each trip's delay at each stop (analysis/delays.py), so a ride's extra time is the
  delay at the alighting stop less the delay at the boarding stop. Planned = the timetable.
- EMT: the same bus id arriving at two sampled stops of its line (analysis/bus_gaps.py); planned = the GTFS
  offsets between them, as the router uses.

The spread is fitted in `Distributions.fit_rides`. Measured on 2026-10-22..27, the variance of the log ratio
falls with the ride's length roughly as a + b / seconds (on the Metro, sd 0.19 for 4-7 min rides, 0.12 for
15-25 min, 0.09 beyond), so it is fitted as a curve, not one sigma. Arrival times carry measurement error
(Metro: boards stamped by issue time; EMT: a stop polled every ~3 min; Renfe: whole-minute delays), which
inflates short rides most; the known part is removed there (montecarlo.TIMING_NOISE_S). Rides shorter than
MIN_PLANNED_S are left out, and log ratios beyond MAX_LOG_RATIO are taken as mismatches.

Followed Metro trains need every hop within HOP_MATCH_S of the schedule, so a train held for minutes drops out
of the samples: the Metro tail is if anything understated.
"""

import bisect
import csv
import math
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

from madridsim import config

MIN_PLANNED_S = 240  # shorter rides are mostly measurement error
MAX_PLANNED_S = 3600
MAX_LOG_RATIO = math.log(2.5)  # actual over 2.5x (or under 0.4x) the plan: a mismatch, not a ride
SPANS = (3, 6, 10, 16)  # Metro rides sampled over this many stations (~5, 10, 17, 27 min): every span is ~5x the work
HOP_MATCH_S = 120  # a train's next-station arrival must be within this of one scheduled hop later
EMT_MAX_RIDE_S = 3600


def _sample(mode, line, start, planned, actual, **extra) -> dict | None:
    if not (MIN_PLANNED_S <= planned <= MAX_PLANNED_S) or actual <= 0:
        return None
    r = math.log(actual / planned)
    if abs(r) > MAX_LOG_RATIO:
        return None
    return {"mode": mode, "line": line, "start": start, "planned_s": planned, "actual_s": actual, "log_ratio": r, **extra}


# ---------- Metro ----------

INTO = "into"  # metro_route_times key (INTO, i): the trains arriving at section break i along the route


def follow_trains(times: dict, hops: list[float], breaks=()) -> list[list[tuple[int, float]]]:
    """Chains of (station index, arrival time), one per train followed. `times[i]` are the sorted arrivals at
    station i of one route, `hops[i]` the scheduled seconds from station i to i+1. The arrival at i+1 nearest to
    t + hop is the same train when it is within HOP_MATCH_S of that and nearer to it than half the gap to the
    trains before and after at i (else a missed arrival could link two trains).

    At a section break (an index in `breaks`) trains change: the ones arriving along the route are
    `times[(INTO, i)]` (`metro_route_times`), and a chain ends on them; the ones leaving along it are `times[i]`
    (they arrived on the other track and turn back here), and chains start from them."""
    nxt: dict[tuple[int, int], int] = {}  # (i, k) -> k' at i+1 (in times[(INTO, i + 1)] into a break)
    for i in range(len(hops)):
        here = times.get(i, [])
        there = times.get((INTO, i + 1), []) if i + 1 in breaks else times.get(i + 1, [])
        if not here or not there:
            continue
        for k, t in enumerate(here):
            want = t + hops[i]
            j = bisect.bisect_left(there, want)
            cands = [c for c in (j - 1, j) if 0 <= c < len(there)]
            if not cands:
                continue
            c = min(cands, key=lambda c: abs(there[c] - want))
            dev = abs(there[c] - want)
            half_gap = min((t - here[k - 1]) if k > 0 else math.inf, (here[k + 1] - t) if k + 1 < len(here) else math.inf) / 2
            if dev <= HOP_MATCH_S and dev < half_gap:
                nxt[(i, k)] = c
    reached = {(i + 1, c) for (i, _), c in nxt.items() if i + 1 not in breaks}
    chains = []
    for i, k in [start for start in nxt if start not in reached]:
        chain = [(i, times[i][k])]
        while (i, k) in nxt:
            k = nxt[(i, k)]
            i += 1
            if i in breaks:
                chain.append((i, times[(INTO, i)][k]))
                break
            chain.append((i, times[i][k]))
        chains.append(chain)
    return chains


def metro_route_times(records: list[dict], routes: dict | None = None) -> tuple[dict, dict[str, dict]]:
    """(routes, route id -> station index -> sorted arrival times) of Metro arrivals (headways.stored_arrivals
    records), each board placed on its route (trains.load_routes unless given).

    At a section break each platform serves one section: a board labelled with a route's direction counts down to
    the trains that will leave along it, which arrive on the other direction's track and turn back. So a break
    board's arrivals are the route's departing trains at the break (index i, as before) and the arriving trains of
    the other direction's route there (`trains._arriving_at_break`), kept under (INTO, j): Puerta de Arganda
    "Paco de Lucía" shows Line 9's trunk trains arriving from San Cipriano, and leaving back towards it. Before
    2026-11-12 the hops into a break were timed on the wrong board: None or a train off (Barrio del Puerto ->
    Estadio Metropolitano 318 s against ~216 s)."""
    from madridsim.gtfs.network import gtfs_line, normalize
    from madridsim.trains import _arriving_at_break, _route_for_board, load_routes

    routes = load_routes() if routes is None else routes
    by_line: dict[str, list] = defaultdict(list)
    for r in routes.values():
        by_line[r.line].append(r)
    place: dict[tuple, list] = {}
    times: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    for rec in records:
        platform = rec["platform"] if "platform" in rec.keys() else None  # decides the direction on loop lines 6 and 12
        key = (rec["line"], rec["station_name"], rec["destination"], platform)
        if key not in place:
            route, i = _route_for_board(by_line, gtfs_line(rec["line"]), normalize(rec["station_name"]),
                                        normalize(rec["destination"]), platform)
            place[key] = []
            if route is not None and route.mode == "metro":
                place[key].append((route.id, i))
                if i in (getattr(route, "section_breaks", None) or ()):
                    other = _arriving_at_break(by_line, route, i)
                    if other is not None:
                        place[key].append((other[0].id, (INTO, other[1])))
        for rid, i in place[key]:
            times[rid][i].append(rec["arrived_at"])
    for by_i in times.values():
        for v in by_i.values():
            v.sort()
    return routes, times


def metro_rides(records: list[dict], hop_info: dict | None = None) -> list[dict]:
    """Ride samples from Metro arrivals (headways.stored_arrivals records): from every station of each followed
    train to the stations SPANS further on. Planned = the timetable's hops, or with `hop_info`
    (routing.measured.hop_times of the same records) the measured ones the planner rides on, by part of the day."""
    from madridsim.routing.measured import hop_part, measured_offsets

    routes, times = metro_route_times(records)
    out = []
    for rid, by_i in times.items():
        route = routes[rid]
        hops = [b - a for a, b in zip(route.cum_s, route.cum_s[1:])]
        info = (hop_info or {}).get(rid)
        planned = {part: measured_offsets(route.cum_s, info, part)[0] if info else route.cum_s for part in ("day", "late")}
        for chain in follow_trains(by_i, hops, getattr(route, "section_breaks", None) or ()):
            for a in range(len(chain)):
                for b in (a + span for span in SPANS if a + span < len(chain)):
                    (i, ta), (j, tb) = chain[a], chain[b]
                    cum = planned[hop_part(_service_hour(ta))] if info else route.cum_s
                    s = _sample("metro", route.line, ta, cum[j] - cum[i], tb - ta, stations=j - i,
                                run=(rid, chain[0][1]))
                    if s:
                        out.append(s)
    return out


def _service_hour(ts: float) -> int:
    from madridsim.analysis.coverage import service_slot

    return service_slot(ts)[1]


# ---------- Cercanías ----------

def cercanias_lines() -> dict[str, str]:
    """trip id -> line (C1, C4a, ...) from the Cercanías GTFS."""
    feed = config.GTFS_DIR / "cercanias"
    if not (feed / "trips.txt").exists():
        return {}
    with open(feed / "routes.txt", encoding="utf-8-sig", newline="") as f:
        short = {r["route_id"]: r["route_short_name"] for r in csv.DictReader(f)}
    with open(feed / "trips.txt", encoding="utf-8-sig", newline="") as f:
        return {r["trip_id"]: short.get(r["route_id"], "") for r in csv.DictReader(f)}


def cercanias_rides(stop_delays: list[dict], lines: dict[str, str] | None = None, max_ahead: int = 12) -> list[dict]:
    """Ride samples from per-stop delays (delays.stop_delays, unclipped): from each stop of a trip to each of the
    next `max_ahead` stops, actual = scheduled + delay there - delay here."""
    lines = cercanias_lines() if lines is None else lines
    from madridsim.analysis.delays import MAX_DELAY_S

    trips: dict[tuple, list[tuple[float, int]]] = defaultdict(list)
    for r in stop_delays:
        if abs(r["delay_s"]) <= MAX_DELAY_S:  # beyond: a stuck train, or a trip matched to the wrong day
            trips[(r["trip_id"], r["day"])].append((r["scheduled"], r["delay_s"]))
    out = []
    for trip, stops in trips.items():
        trip_id = trip[0]
        stops.sort()
        line = lines.get(trip_id, "")
        for a in range(len(stops)):
            for b in range(a + 1, min(len(stops), a + max_ahead + 1)):
                (sa, da), (sb, db) = stops[a], stops[b]
                s = _sample("cercanias", line, sa, sb - sa, sb - sa + db - da, run=trip)
                if s:
                    out.append(s)
    return out


# ---------- EMT ----------

def emt_offsets(stop_ids: set[str]) -> dict[tuple[str, str, str], list[tuple[str, float, float, float]]]:
    """(line, stop a, stop b) -> [(service id, window start at a, window end at a, planned a->b seconds)] for every
    frequency trip of the EMT GTFS that calls at a and then b (only stops in `stop_ids` are read). A frequency
    trip's stop times are its first departure's; its later departures keep the same offsets."""
    feed = config.GTFS_DIR / "emt"
    if not (feed / "trips.txt").exists():
        return {}

    def rows(name):
        with open(feed / name, encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)

    def secs(hms):
        h, m, s = hms.strip().split(":")
        return int(h) * 3600 + int(m) * 60 + int(s)

    short = {r["route_id"]: r["route_short_name"] for r in rows("routes.txt")}
    trip = {t["trip_id"]: (short.get(t["route_id"], t["route_id"]), t["service_id"]) for t in rows("trips.txt")}
    band = {f["trip_id"]: (secs(f["start_time"]), secs(f["end_time"])) for f in rows("frequencies.txt")}
    calls: dict[str, list[tuple[int, str, float]]] = defaultdict(list)
    first = {}  # each trip's first departure, whether or not its first stop is sampled
    for st in rows("stop_times.txt"):
        if st["stop_sequence"] == "1":
            first[st["trip_id"]] = secs(st["departure_time"])
        if st["stop_id"] in stop_ids and st["trip_id"] in band:
            calls[st["trip_id"]].append((int(st["stop_sequence"]), st["stop_id"], secs(st["departure_time"])))
    out: dict[tuple, list] = defaultdict(list)
    for tid, seq in calls.items():
        seq.sort()
        start, end = band[tid]
        shift = start - first.get(tid, start)
        line, service = trip[tid]
        for x in range(len(seq)):
            for y in range(x + 1, len(seq)):
                (_, a, ta), (_, b, tb) = seq[x], seq[y]
                out[(line, a, b)].append((service, ta + shift, ta + shift + end - start, tb - ta))
    return out


_OFFSETS: dict = {}


def cached_emt_offsets(stop_ids: set[str]) -> dict:
    """`emt_offsets`, kept per stop set and GTFS file time: reading the EMT stop times takes a few seconds."""
    path = config.GTFS_DIR / "emt" / "stop_times.txt"
    key = (frozenset(stop_ids), path.stat().st_mtime if path.exists() else None)
    if key not in _OFFSETS:
        _OFFSETS.clear()
        _OFFSETS[key] = emt_offsets(stop_ids)
    return _OFFSETS[key]


# ---------- EMT service delivered vs the GTFS ----------

SERVICE_MAX_ESTIMATE_S = 600  # a bus last listed this close to the stop (or closer) passed it
SERVICE_MIN_POLLS = 12  # an hour of a stop counts when it was polled this often (every ~190 s: ~19) ...
SERVICE_MAX_POLL_GAP_S = 420  # ... never more than this apart (from the hour's start to its end)


def emt_schedule(stop_ids: set[str]) -> dict[tuple[str, str], list[tuple[str, float, float, float]]]:
    """(line, stop) -> [(service id, window start at the stop, window end at the stop, headway s)] for every frequency
    trip of the EMT GTFS that calls at the stop (only `stop_ids`): the buses the GTFS says pass it."""
    feed = config.GTFS_DIR / "emt"
    if not (feed / "trips.txt").exists():
        return {}

    def rows(name):
        with open(feed / name, encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)

    def secs(hms):
        h, m, s = hms.strip().split(":")
        return int(h) * 3600 + int(m) * 60 + int(s)

    short = {r["route_id"]: r["route_short_name"] for r in rows("routes.txt")}
    trip = {t["trip_id"]: (short.get(t["route_id"], t["route_id"]), t["service_id"]) for t in rows("trips.txt")}
    freq = {f["trip_id"]: (secs(f["start_time"]), secs(f["end_time"]), float(f["headway_secs"])) for f in rows("frequencies.txt")}
    first, at = {}, defaultdict(list)
    for st in rows("stop_times.txt"):
        if st["stop_sequence"] == "1":
            first[st["trip_id"]] = secs(st["departure_time"])
        if st["stop_id"] in stop_ids and st["trip_id"] in freq:
            at[st["trip_id"]].append((st["stop_id"], secs(st["departure_time"])))
    out: dict[tuple, list] = defaultdict(list)
    for tid, calls in at.items():
        start, end, headway = freq[tid]
        if headway <= 0:
            continue
        line, service = trip[tid]
        for stop, t in calls:
            shift = t - first.get(tid, t)  # the window at this stop: the trip's first-stop window, shifted
            out[(line, stop)].append((service, start + shift, end + shift, headway))
    return out


_SCHEDULE: dict = {}


def cached_emt_schedule(stop_ids: set[str]) -> dict:
    path = config.GTFS_DIR / "emt" / "stop_times.txt"
    key = (frozenset(stop_ids), path.stat().st_mtime if path.exists() else None)
    if key not in _SCHEDULE:
        _SCHEDULE.clear()
        _SCHEDULE[key] = emt_schedule(stop_ids)
    return _SCHEDULE[key]


def emt_service(visits, stop_polls: dict[str, list[float]], schedule: dict, since: float, until: float) -> list[dict]:
    """How many buses of each line passed each logged stop, hour by hour, against how many the GTFS frequencies
    send: [{"line", "stop_id", "start" (the hour's start), "observed", "scheduled"}], one per (stop, line, service
    hour) the stop was polled all through (SERVICE_MIN_POLLS, no gap over SERVICE_MAX_POLL_GAP_S) and the GTFS
    runs the line past it. A bus counts (bus_gaps.Visit) when it was last listed within SERVICE_MAX_ESTIMATE_S of
    the stop: buses are listed many minutes ahead and stops polled every ~3 min, so one isn't missed, unlike an
    arrival timed to the stop (which needs its last estimate within one polling round: backtest.EMT_POLL_ROUNDS).

    On 2026-11-04 the 37 stops saw 84% of the scheduled buses (77-83% at the weekday peaks), 89% on Saturday
    2026-11-07, 94% on Sunday 2026-11-08 (docs/timing_calibration_2026-11.md)."""
    seen: dict[tuple, set] = defaultdict(set)
    for v in visits:
        if v.last_estimate <= SERVICE_MAX_ESTIMATE_S:
            t = v.last_seen + v.last_estimate
            if since <= t < until:
                seen[(v.stop_id, v.line, int(t // 3600))].add(v.bus_id)
    out = []
    lines_at: dict[str, list[str]] = defaultdict(list)
    for line, stop in schedule:
        lines_at[stop].append(line)
    rates: dict[tuple, np.ndarray] = {}  # (line, stop, service day) -> buses per second, minute by minute
    for stop, times in stop_polls.items():
        times = sorted(times)
        for hour in range(int(since // 3600), int(until // 3600)):
            lo, hi = hour * 3600.0, hour * 3600.0 + 3600
            i, j = bisect.bisect_left(times, lo), bisect.bisect_left(times, hi)
            inside = times[i:j]
            if len(inside) < SERVICE_MIN_POLLS or max(np.diff([lo, *inside, hi])) > SERVICE_MAX_POLL_GAP_S:
                continue
            tod, day = _seconds_of_service_day(lo + 1800)
            tod -= 1800
            for line in lines_at.get(stop, ()):
                key = (line, stop, day)
                if key not in rates:
                    rates[key] = _scheduled_rate(schedule[(line, stop)], _services(day))
                m = int(tod // 60)
                expected = float(rates[key][max(0, m):max(0, m + 60)].sum()) * 60
                if expected > 0:
                    out.append({"line": line, "stop_id": stop, "start": lo, "observed": len(seen.get((stop, line, hour), ())),
                                "scheduled": expected})
    return out


SERVICE_DAY_MINUTES = 30 * 60  # the GTFS clock runs past 24:00


def _scheduled_rate(windows: list[tuple[str, float, float, float]], active: set[str]) -> np.ndarray:
    """Buses per second the GTFS sends past a stop, minute by minute of the service day: one per headway of the most
    frequent window in force. The EMT GTFS repeats one frequency window under many trip ids (a pattern's variants,
    ~30 at a busy stop), so the windows are not added up; this is the rate the router plans with (one band, its
    headway)."""
    rate = np.zeros(SERVICE_DAY_MINUTES)
    for service, start, end, headway in windows:
        if service in active:
            a, b = int(start // 60), min(SERVICE_DAY_MINUTES, int(end // 60) + 1)
            if b > a:
                rate[a:b] = np.maximum(rate[a:b], 1.0 / headway)
    return rate


def _seconds_of_service_day(ts: float):
    """(seconds since midnight of the service day, service day): the GTFS clock, after-midnight hours past 24:00."""
    dt = datetime.fromtimestamp(ts)
    day = (dt - timedelta(days=1)).date() if dt.hour < 4 else dt.date()
    return ts - datetime.combine(day, datetime.min.time()).timestamp(), day


def _services(day):
    from madridsim.routing.model import active_services

    if day not in _SERVICES:
        _SERVICES[day] = active_services(config.GTFS_DIR / "emt", day)
    return _SERVICES[day]


_SERVICES: dict = {}


def planned_between(options: list[tuple[str, float, float, float]], ts: float) -> float | None:
    """Planned seconds a->b for a bus at a at `ts`, as the router would plan it: the median over that day's
    trips whose window at a holds the time, else over that day's trips, else over all."""
    if not options:
        return None
    tod, day = _seconds_of_service_day(ts)
    today = [o for o in options if o[0] in _services(day)]
    inside = [p for _, lo, hi, p in today if lo <= tod <= hi]
    return float(np.median(inside or [p for *_, p in today] or [p for *_, p in options]))


def emt_rides(arrivals: list[dict], offsets: dict | None = None) -> list[dict]:
    """Ride samples from EMT arrivals (bus_gaps.stored_arrivals): a bus seen arriving at stop a and then at stop b
    of its line, b after a on one of the line's GTFS patterns. A bus's sightings form one run until it is back at
    a stop of the run or EMT_MAX_RIDE_S has passed; samples carry the run, as they share its vehicle."""
    if offsets is None:
        offsets = emt_offsets({a["stop_id"] for a in arrivals})
    by_bus: dict[tuple, list[tuple[float, str]]] = defaultdict(list)
    for a in arrivals:
        by_bus[(a["line"], a["bus_id"])].append((a["arrived_at"], a["stop_id"]))
    out = []
    for (line, bus), seen in by_bus.items():
        seen.sort()
        runs, run = [], []
        for t, stop in seen:
            if run and (stop in {s for _, s in run} or t - run[0][0] > EMT_MAX_RIDE_S):
                runs.append(run)
                run = []
            run.append((t, stop))
        runs.append(run)
        for run in runs:
            for x in range(len(run)):
                for y in range(x + 1, len(run)):
                    (ta, a), (tb, b) = run[x], run[y]
                    planned = planned_between(offsets.get((line, a, b), []), ta)
                    s = _sample("emt", line, ta, planned, tb - ta, run=(line, bus, run[0][0])) if planned else None
                    if s:
                        out.append(s)
    return out
